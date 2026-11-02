"""Retry, circuit-breaker, resumability, and completion-gate helpers.

This module deliberately operates at the field-call boundary.  It does not
cache semantic decisions across configurations: a ledger result is reusable
only when the claim content, field label, vocabulary snapshot, and run
configuration fingerprints are identical.
"""
from __future__ import annotations

import copy
import hashlib
import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from living_evidence.tools.audit import utc_now, write_artifact
from living_evidence.tools.claims.curation import active_claim_paths
from living_evidence.tools.normalize.normalizer import NormalizerUnreachable

COMPLETION_FILE = "normalization-completion.json"
LEDGER_FILE = "normalization-work-ledger.json"
LEDGER_JOURNAL_FILE = "normalization-work-ledger.jsonl"
INCOMPLETE_DISPOSITIONS = {
    "unreachable", "circuit_open", "invalid", "persistence_failure", "pending",
    "interrupted", "prior_code_retained_during_outage",
    "proposal_integrity_failure",
}
SUCCESS_DISPOSITIONS = {
    "vocab_matched", "normalizer_matched", "proposed", "explicit_unmapped",
    "missing", "not_applicable", "proposal_quarantined",
    "run_local_provisional_match",
}


class NormalizationGateError(RuntimeError):
    """Raised when formal synthesis is attempted without a passing gate."""


def _sha(value: Any) -> str:
    raw = json.dumps(value, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def normalizer_identity(normalizer: Any, role: str = "single") -> dict[str, Any]:
    """Return non-secret backend/model identity suitable for audit/config hashes."""
    if hasattr(normalizer, "semantic_identity"):
        return dict(normalizer.semantic_identity)
    if isinstance(normalizer, ResilientFieldNormalizer):
        return dict(normalizer.identity)
    if all(hasattr(normalizer, attr) for attr in ("_a", "_b", "_tb")):
        return {
            "backend": type(normalizer).__name__, "role": role,
            "prompt_version": getattr(normalizer, "prompt_version", "dual-normalizer-v1"),
            "reconciliation_policy_version": getattr(
                normalizer, "reconciliation_policy_version", "dual-reconciliation-v1"),
            "components": [
                normalizer_identity(normalizer._a, "reviewer_a"),
                normalizer_identity(normalizer._b, "reviewer_b"),
                normalizer_identity(normalizer._tb, "tiebreaker") if normalizer._tb else None,
            ],
        }
    if hasattr(normalizer, "_fallback"):
        service = getattr(normalizer, "_client", None)
        return {
            "backend": type(normalizer).__name__, "role": role,
            "prompt_version": getattr(normalizer, "prompt_version", "bioportal-first-v1"),
            "ontologies": list(getattr(normalizer, "_ontologies", ())),
            "service": type(service).__name__,
            # Never hash or log the key.  The boolean is enough to prevent a
            # no-service fallback result from masquerading as a live lookup.
            "service_configured": getattr(service, "configured", None),
            "fallback": normalizer_identity(normalizer._fallback, role),
        }
    return {
        "backend": type(normalizer).__name__,
        "model": getattr(normalizer, "_model", None),
        "role": role,
        "prompt_version": getattr(normalizer, "prompt_version", "normalizer-v1"),
        "implementation_identity": getattr(normalizer, "cache_identity", None),
    }


def classify_failure(exc: NormalizerUnreachable) -> tuple[str, bool]:
    failure_type = getattr(exc, "failure_type", None) or "backend_unreachable"
    retryable = bool(getattr(exc, "retryable", True))
    message = str(exc).casefold()
    if any(token in message for token in ("unauthorized", "authentication", "api key",
                                           "invalid key", "401", "403", "configuration")):
        return "authentication_or_configuration", False
    if "unparseable" in message or "did not return" in message:
        return "invalid_response", True
    if "rate limit" in message or "429" in message:
        return "rate_limit", True
    if any(token in message for token in ("service unavailable", "500", "502", "503", "504")):
        return "service_error", True
    if "timeout" in message or "timed out" in message:
        return "timeout", True
    return failure_type, retryable


@dataclass
class CircuitBreaker:
    key: str
    failure_threshold: int = 5
    cooldown_seconds: float = 60.0
    clock: Callable[[], float] = time.monotonic
    state: str = "closed"
    consecutive_failures: int = 0
    opened_at: float | None = None
    transitions: list[dict[str, Any]] = field(default_factory=list)

    def _transition(self, state: str, reason: str) -> None:
        old = self.state
        self.state = state
        self.transitions.append({
            "at": utc_now(), "key": self.key, "from": old, "to": state,
            "reason": reason,
        })

    def before_call(self) -> None:
        if self.state != "open":
            return
        assert self.opened_at is not None
        if self.clock() - self.opened_at >= self.cooldown_seconds:
            self._transition("half_open", "cooldown_elapsed")
            return
        raise NormalizerUnreachable(
            f"circuit open for {self.key}", failure_type="circuit_open",
            retryable=True, attempts=0,
        )

    def success(self) -> None:
        if self.state == "half_open":
            self._transition("closed", "probe_succeeded")
        self.consecutive_failures = 0
        self.opened_at = None

    def failure(self, *, immediate: bool = False) -> None:
        self.consecutive_failures += 1
        if immediate or self.state == "half_open" or self.consecutive_failures >= self.failure_threshold:
            if self.state != "open":
                self._transition("open", "non_retryable" if immediate else "failure_threshold")
            self.opened_at = self.clock()


class ResilientFieldNormalizer:
    """Bounded retry + circuit breaker around one concrete reviewer/backend."""

    def __init__(self, inner: Any, *, role: str, max_attempts: int = 2,
                 failure_threshold: int = 5, cooldown_seconds: float = 60.0,
                 backoff_seconds: float = 0.1, max_backoff_seconds: float = 1.0,
                 sleeper: Callable[[float], None] = time.sleep,
                 events: list[dict[str, Any]] | None = None):
        self.inner = inner
        self.identity = normalizer_identity(inner, role)
        self.max_attempts = max(1, int(max_attempts))
        key = ":".join(str(self.identity.get(k) or "unknown")
                       for k in ("backend", "model", "role"))
        self.breaker = CircuitBreaker(key, max(1, int(failure_threshold)),
                                      max(0.0, float(cooldown_seconds)))
        self.events = events if events is not None else []
        self.backoff_seconds = max(0.0, float(backoff_seconds))
        self.max_backoff_seconds = max(0.0, float(max_backoff_seconds))
        self.sleeper = sleeper

    def normalize(self, label, dimension, vocab):
        try:
            self.breaker.before_call()
        except NormalizerUnreachable as exc:
            raise NormalizerUnreachable(
                str(exc), failure_type="circuit_open", retryable=True,
                backend=self.identity["backend"], model=self.identity["model"],
                role=self.identity["role"],
                prompt_version=self.identity["prompt_version"], attempts=0,
            ) from exc
        last: NormalizerUnreachable | None = None
        for attempt in range(1, self.max_attempts + 1):
            try:
                out = self.inner.normalize(label, dimension, vocab)
                self.breaker.success()
                self.events.append({
                    "at": utc_now(), **self.identity, "dimension": dimension,
                    "attempt": attempt, "disposition": "success",
                })
                return out
            except NormalizerUnreachable as exc:
                failure_type, retryable = classify_failure(exc)
                last = NormalizerUnreachable(
                    str(exc), failure_type=failure_type, retryable=retryable,
                    backend=self.identity["backend"], model=self.identity["model"],
                    role=self.identity["role"],
                    prompt_version=self.identity["prompt_version"], attempts=attempt,
                )
                self.events.append({
                    "at": utc_now(), **self.identity, "dimension": dimension,
                    "attempt": attempt, "disposition": "failure",
                    "failure_type": failure_type, "retryable": retryable,
                    "error": f"{type(exc).__name__}: {exc}"[:500],
                })
                if not retryable:
                    self.breaker.failure(immediate=True)
                    raise last from exc
                if attempt >= self.max_attempts:
                    self.breaker.failure()
                    raise last from exc
                delay = min(self.max_backoff_seconds,
                            self.backoff_seconds * (2 ** (attempt - 1)))
                if delay:
                    self.sleeper(delay)
        assert last is not None
        raise last


def make_resilient(normalizer: Any, *, max_attempts: int = 2,
                   failure_threshold: int = 5, cooldown_seconds: float = 60.0,
                   backoff_seconds: float = 0.1, max_backoff_seconds: float = 1.0,
                   events: list[dict[str, Any]] | None = None, role: str = "single") -> Any:
    """Wrap concrete calls, preserving independent dual-reviewer breakers."""
    events = events if events is not None else []
    if isinstance(normalizer, ResilientFieldNormalizer):
        return normalizer
    if all(hasattr(normalizer, attr) for attr in ("_a", "_b", "_tb")):
        normalizer = copy.copy(normalizer)
        normalizer._a = make_resilient(normalizer._a, max_attempts=max_attempts,
                                       failure_threshold=failure_threshold,
                                       cooldown_seconds=cooldown_seconds,
                                       backoff_seconds=backoff_seconds,
                                       max_backoff_seconds=max_backoff_seconds, events=events,
                                       role="reviewer_a")
        normalizer._b = make_resilient(normalizer._b, max_attempts=max_attempts,
                                       failure_threshold=failure_threshold,
                                       cooldown_seconds=cooldown_seconds,
                                       backoff_seconds=backoff_seconds,
                                       max_backoff_seconds=max_backoff_seconds, events=events,
                                       role="reviewer_b")
        if normalizer._tb is not None:
            normalizer._tb = make_resilient(normalizer._tb, max_attempts=max_attempts,
                                             failure_threshold=failure_threshold,
                                             cooldown_seconds=cooldown_seconds,
                                             backoff_seconds=backoff_seconds,
                                             max_backoff_seconds=max_backoff_seconds, events=events,
                                             role="tiebreaker")
        return normalizer
    if hasattr(normalizer, "_fallback"):
        normalizer = copy.copy(normalizer)
        normalizer._fallback = make_resilient(
            normalizer._fallback, max_attempts=max_attempts,
            failure_threshold=failure_threshold, cooldown_seconds=cooldown_seconds,
            backoff_seconds=backoff_seconds, max_backoff_seconds=max_backoff_seconds,
            events=events, role=role,
        )
        return normalizer
    return ResilientFieldNormalizer(
        normalizer, role=role, max_attempts=max_attempts,
        failure_threshold=failure_threshold, cooldown_seconds=cooldown_seconds,
        backoff_seconds=backoff_seconds, max_backoff_seconds=max_backoff_seconds,
        events=events,
    )


def breaker_snapshots(normalizer: Any) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    if isinstance(normalizer, ResilientFieldNormalizer):
        b = normalizer.breaker
        found.append({
            **normalizer.identity, "state": b.state,
            "consecutive_failures": b.consecutive_failures,
            "transitions": list(b.transitions),
        })
    for attr in ("_a", "_b", "_tb", "_fallback", "inner"):
        child = getattr(normalizer, attr, None)
        if child is not None:
            found.extend(breaker_snapshots(child))
    return found


def load_work_ledger(store: Path) -> dict[str, Any]:
    path = store / "_audit" / LEDGER_FILE
    if not path.exists():
        raw = {"schema_version": 1, "entries": {}}
    else:
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            raw = {"schema_version": 1, "entries": {}}
        if raw.get("schema_version") != 1 or not isinstance(raw.get("entries"), dict):
            raw = {"schema_version": 1, "entries": {}}

    # Completed field decisions are appended to a small journal during a run.
    # Replaying it avoids rewriting a multi-megabyte snapshot after every
    # field while retaining process-interruption recovery.  A torn final line
    # can only represent the last uncommitted update and is safely retried.
    journal = store / "_audit" / LEDGER_JOURNAL_FILE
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
            if update.get("schema_version") != 1:
                continue
            key = update.get("work_key")
            entry = update.get("entry")
            if isinstance(key, str) and isinstance(entry, dict):
                raw["entries"][key] = entry
    return raw


def save_work_ledger(store: Path, ledger: dict[str, Any]) -> None:
    """Atomically compact the ledger snapshot and retire its update journal."""
    path = store / "_audit" / LEDGER_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    write_artifact(tmp, ledger)
    tmp.replace(path)
    journal = path.parent / LEDGER_JOURNAL_FILE
    if journal.exists():
        journal.unlink()


def append_work_ledger_entry(store: Path, work_key: str,
                             entry: dict[str, Any]) -> None:
    """Durably append one field decision without rewriting the full ledger."""
    with WorkLedgerJournal(store) as journal:
        journal.append(work_key, entry)


class WorkLedgerJournal:
    """One flushed append stream for a Normalize run.

    Keeping the handle open removes thousands of filesystem open/close cycles;
    flushing each complete JSON line retains the same interruption recovery as
    the former open-write-close implementation.
    """

    def __init__(self, store: Path):
        self.path = store / "_audit" / LEDGER_JOURNAL_FILE
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._handle = None

    def append(self, work_key: str, entry: dict[str, Any]) -> None:
        if self._handle is None:
            self._handle = self.path.open("a", encoding="utf-8", newline="\n")
        self._handle.write(json.dumps({
            "schema_version": 1, "work_key": work_key, "entry": entry,
        }, sort_keys=True, ensure_ascii=False, default=str) + "\n")
        self._handle.flush()

    def close(self) -> None:
        if self._handle is not None:
            self._handle.close()
            self._handle = None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def __del__(self):
        self.close()


def field_work_key(*, claim_identity: str, field_path: str, dimension: str,
                   label: str | None, config_fingerprint: str,
                   vocabulary_fingerprint: str) -> str:
    return _sha({
        "claim_identity": claim_identity, "field_path": field_path,
        "dimension": dimension, "normalized_label": (label or "").strip().casefold(),
        "config_fingerprint": config_fingerprint,
        "vocabulary_fingerprint": vocabulary_fingerprint,
    })


def claims_fingerprint(store: Path) -> str:
    rows = []
    for path in active_claim_paths(store):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            rows.append({"path": path.name, "invalid": True})
            continue
        rows.append({
            "path": path.name,
            "claim_id": data.get("claim_id"), "content_key": data.get("content_key"),
            "relevance": data.get("relevance"),
            "facets": {name: data.get(name) for name in
                       ("population", "intervention", "comparator", "outcome")},
            "codes": data.get("codes", {}),
        })
    return _sha(rows)


def load_completion(store: str | Path) -> dict[str, Any] | None:
    path = Path(store) / COMPLETION_FILE
    if not path.exists():
        return None
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return value if isinstance(value, dict) else None


def split_completion_gate_reasons(reasons: list[str] | tuple[str, ...] | None
                                  ) -> tuple[list[str], list[str]]:
    """Separate synthesis blockers from optional vocabulary governance work.

    Historical completion artifacts described unresolved vocabulary proposals
    as semantic-adjudication blockers.  Provisional codes remain usable for the
    current synthesis, while expert review improves later vocabulary releases.
    """
    blocking: list[str] = []
    advisory: list[str] = []
    for reason in reasons or ():
        text = str(reason)
        if "proposal adjudication" in text.casefold():
            advisory.append(text)
        else:
            blocking.append(text)
    return blocking, advisory


def require_normalization_completion(store: str | Path, *, allow_incomplete: bool = False,
                                     override_reason: str | None = None) -> dict[str, Any]:
    root = Path(store)
    report = load_completion(root)
    reasons: list[str] = []
    if report is None:
        reasons.append("normalization completion artifact is missing; rerun Normalize")
    else:
        if report.get("claims_fingerprint") != claims_fingerprint(root):
            reasons.append("claims changed after Normalize; rerun Normalize")
        if not report.get("completion_gate", {}).get("passed", False):
            blocking, _ = split_completion_gate_reasons(
                report.get("completion_gate", {}).get("reasons", []))
            reasons.extend(blocking or ([] if report.get("completion_gate", {}).get(
                "reasons") else ["normalization completion gate did not pass"]))
    if not reasons:
        return report or {}
    if not allow_incomplete:
        raise NormalizationGateError("; ".join(dict.fromkeys(reasons)))
    if not (override_reason or "").strip():
        raise NormalizationGateError("an explicit override reason is required")
    override = {
        "at": utc_now(), "reason": override_reason.strip(), "reasons_overridden": reasons,
        "watermark": "INCOMPLETE NORMALIZATION — EXCLUSIONS APPLY",
        "completion_run_id": report.get("run_id") if report else None,
    }
    override_path = root / "_audit" / "normalization-overrides.json"
    history = []
    if override_path.exists():
        try:
            history = json.loads(override_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            history = []
    history.append(override)
    write_artifact(override_path, history)
    return {**(report or {}), "override": override}
