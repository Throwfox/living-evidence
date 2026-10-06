"""Version-aware semantic decision cache and normalization call metrics."""
from __future__ import annotations

import hashlib
import json
import math
import os
import time
from pathlib import Path
from typing import Any

from living_evidence.tools.audit import utc_now
from living_evidence.tools.normalize.resilience import normalizer_identity
from living_evidence.tools.normalize.vocab import Vocab, normalize_alias

CACHE_FILE = "normalization-semantic-cache.json"
CACHE_JOURNAL_FILE = "normalization-semantic-cache.jsonl"
CACHE_SCHEMA_VERSION = 1
DECISION_POLICY_VERSION = "normalization-decision-v2"
RECONCILIATION_POLICY_VERSION = "dual-reconciliation-v2"


def _hash(value: Any) -> str:
    raw = json.dumps(value, sort_keys=True, ensure_ascii=False, default=str,
                     separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _clone(value: Any) -> Any:
    return json.loads(json.dumps(value, ensure_ascii=False, default=str))


def _atomic_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(value, indent=2, ensure_ascii=False, default=str) + "\n",
                   encoding="utf-8")
    tmp.replace(path)
    journal = path.parent / CACHE_JOURNAL_FILE
    if path.name == CACHE_FILE and journal.exists():
        journal.unlink()


def _load_cache(path: Path) -> dict[str, Any]:
    if path.exists():
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
            if (isinstance(value, dict)
                    and value.get("schema_version") == CACHE_SCHEMA_VERSION
                    and isinstance(value.get("entries"), dict)):
                cache = value
            else:
                cache = {"schema_version": CACHE_SCHEMA_VERSION, "entries": {}}
        except (OSError, json.JSONDecodeError):
            cache = {"schema_version": CACHE_SCHEMA_VERSION, "entries": {}}
    else:
        cache = {"schema_version": CACHE_SCHEMA_VERSION, "entries": {}}
    journal = path.parent / CACHE_JOURNAL_FILE
    if journal.exists():
        try:
            lines = journal.read_text(encoding="utf-8").splitlines()
        except OSError:
            lines = []
        for line in lines:
            try:
                update = json.loads(line)
            except json.JSONDecodeError:
                continue
            key, entry = update.get("cache_key"), update.get("entry")
            if (update.get("schema_version") == CACHE_SCHEMA_VERSION
                    and isinstance(key, str) and isinstance(entry, dict)):
                cache["entries"][key] = entry
    return cache


def _append_cache_entry(path: Path, key: str, entry: dict[str, Any]) -> None:
    journal = path.parent / CACHE_JOURNAL_FILE
    journal.parent.mkdir(parents=True, exist_ok=True)
    update = {"schema_version": CACHE_SCHEMA_VERSION,
              "cache_key": key, "entry": entry}
    with journal.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(
            update, sort_keys=True, ensure_ascii=False, default=str,
        ) + "\n")


def compact_semantic_cache(store: str | Path) -> None:
    """Merge the append-only decision journal into one atomic cache snapshot."""
    path = Path(store) / "_audit" / CACHE_FILE
    _atomic_json(path, _load_cache(path))


def _vocab_chars(vocab: Vocab) -> int:
    total = 0
    for entry in vocab.entries.values():
        total += len(entry.code) + len(entry.label) + len(entry.definition or "")
        total += sum(len(value) for value in entry.synonyms)
    return total


class SemanticCacheNormalizer:
    """Cache stable verdicts across runs and proposals only within one run."""

    def __init__(self, inner: Any, *, store: Path, run_id: str,
                 vocabulary: dict[str, Any], role: str, level: str,
                 cache_data: dict[str, Any], cache_path: Path):
        self.inner = inner
        self.store = store
        self.run_id = run_id
        self.vocabulary = dict(vocabulary)
        self.role = role
        self.level = level
        self.cache_data = cache_data
        self.cache_path = cache_path
        self.semantic_identity = normalizer_identity(inner, role)
        self.run_entries: dict[str, dict[str, Any]] = {}
        self.written_this_run: set[str] = set()
        self.metrics: list[dict[str, Any]] = []

    def __getattr__(self, name: str) -> Any:
        return getattr(self.inner, name)

    def _identity(self, label: str, dimension: str) -> dict[str, Any]:
        return {
            "normalized_label": normalize_alias(label), "dimension": dimension,
            "vocabulary_version": self.vocabulary["version"],
            "vocabulary_fingerprint": self.vocabulary["fingerprint"],
            "normalizer": self.semantic_identity, "role": self.role,
            "cache_level": self.level,
            "decision_policy_version": DECISION_POLICY_VERSION,
            "reconciliation_policy_version": (
                RECONCILIATION_POLICY_VERSION
                if self.level == "final_reconciliation" else None),
            "cache_schema_version": CACHE_SCHEMA_VERSION,
        }

    def normalize(self, label: str, dimension: str, vocab: Vocab) -> dict[str, Any]:
        identity = self._identity(label, dimension)
        key = _hash(identity)
        started = time.perf_counter()
        prompt_chars = len(label) + _vocab_chars(vocab) + 200
        persistent = self.cache_data["entries"].get(key)
        if persistent is not None:
            verdict = _clone(persistent["verdict"])
            disposition = "run_hit" if key in self.written_this_run else "persistent_hit"
            self._metric(identity, key, disposition, started, prompt_chars,
                         verdict, avoided_call=True, vocabulary_entries=len(vocab.entries),
                         component_hashes=persistent.get("component_decision_hashes"))
            return verdict
        if key in self.run_entries:
            verdict = _clone(self.run_entries[key])
            self._metric(identity, key, "run_hit", started, prompt_chars,
                         verdict, avoided_call=True, vocabulary_entries=len(vocab.entries))
            return verdict

        verdict = self.inner.normalize(label, dimension, vocab)
        if isinstance(verdict, dict):
            code = verdict.get("code")
            proposal = verdict.get("proposed_new")
            cacheable = verdict.get("_cacheable", True) is not False
            if cacheable and isinstance(code, str) and code in vocab.entries:
                self._persist(key, identity, verdict)
            elif cacheable and code is None and proposal is None:
                self._persist(key, identity, verdict)
            elif cacheable and code is None and isinstance(proposal, dict):
                # Proposals never cross completed-run boundaries.
                self.run_entries[key] = _clone(verdict)
        self._metric(identity, key, "miss", started, prompt_chars, verdict,
                     avoided_call=False, vocabulary_entries=len(vocab.entries),
                     component_hashes=self._component_decision_hashes())
        return verdict

    def _component_decision_hashes(self) -> list[str] | None:
        values = getattr(self.inner, "_last_component_verdicts", None)
        if not values:
            return None
        return [_hash(value) for value in values]

    def _persist(self, key: str, identity: dict[str, Any], verdict: dict[str, Any]) -> None:
        entry = {
            "cache_key": key, "identity": identity, "verdict": _clone(verdict),
            "verdict_hash": _hash(verdict), "created_at": utc_now(),
            "component_decision_hashes": self._component_decision_hashes(),
        }
        self.cache_data["entries"][key] = entry
        self.written_this_run.add(key)
        _append_cache_entry(self.cache_path, key, entry)

    def _metric(self, identity: dict[str, Any], key: str, disposition: str,
                started: float, prompt_chars: int, verdict: Any, *,
                avoided_call: bool, vocabulary_entries: int,
                component_hashes: list[str] | None = None) -> None:
        latency_ms = (time.perf_counter() - started) * 1000
        self.metrics.append({
            "at": utc_now(), "cache_key": key, "cache_level": self.level,
            "role": self.role, "backend": self.semantic_identity.get("backend"),
            "model": self.semantic_identity.get("model"),
            "prompt_version": self.semantic_identity.get("prompt_version"),
            "dimension": identity["dimension"], "cache_disposition": disposition,
            "avoided_call": avoided_call, "latency_ms": round(latency_ms, 3),
            "vocabulary_entries": vocabulary_entries,
            "prompt_characters_estimated": prompt_chars,
            "prompt_tokens_estimated": math.ceil(prompt_chars / 4),
            "response_characters": len(json.dumps(verdict, ensure_ascii=False, default=str)),
            "response_tokens_reported": None,
            "component_decision_hashes": component_hashes,
        })


def attach_semantic_cache(normalizer: Any, *, store: str | Path, run_id: str,
                          vocabulary: dict[str, Any], role: str = "single",
                          _shared: tuple[dict[str, Any], Path] | None = None) -> Any:
    """Recursively attach component caches, then a final reconciliation cache."""
    store = Path(store)
    if _shared is None:
        cache_path = store / "_audit" / CACHE_FILE
        cache_data = _load_cache(cache_path)
        _shared = (cache_data, cache_path)
    else:
        cache_data, cache_path = _shared
    if isinstance(normalizer, SemanticCacheNormalizer):
        return normalizer

    is_dual = all(hasattr(normalizer, attr) for attr in ("_a", "_b", "_tb"))
    if is_dual:
        normalizer._a = attach_semantic_cache(
            normalizer._a, store=store, run_id=run_id, vocabulary=vocabulary,
            role="reviewer_a", _shared=_shared)
        normalizer._b = attach_semantic_cache(
            normalizer._b, store=store, run_id=run_id, vocabulary=vocabulary,
            role="reviewer_b", _shared=_shared)
        if normalizer._tb is not None:
            normalizer._tb = attach_semantic_cache(
                normalizer._tb, store=store, run_id=run_id, vocabulary=vocabulary,
                role="tiebreaker", _shared=_shared)
    if hasattr(normalizer, "_fallback"):
        normalizer._fallback = attach_semantic_cache(
            normalizer._fallback, store=store, run_id=run_id, vocabulary=vocabulary,
            role=role, _shared=_shared)
    return SemanticCacheNormalizer(
        normalizer, store=store, run_id=run_id, vocabulary=vocabulary,
        role=role, level="final_reconciliation" if is_dual else "component",
        cache_data=cache_data, cache_path=cache_path,
    )


def semantic_cache_metrics(normalizer: Any) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    seen: set[int] = set()

    def visit(value: Any) -> None:
        if value is None or id(value) in seen:
            return
        seen.add(id(value))
        if isinstance(value, SemanticCacheNormalizer):
            found.extend(value.metrics)
            visit(value.inner)
            return
        for attr in ("_a", "_b", "_tb", "_fallback", "inner"):
            visit(getattr(value, attr, None))

    visit(normalizer)
    return found
