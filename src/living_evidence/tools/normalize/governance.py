"""Frozen-vocabulary identity, proposal pools, deltas, and integrity checks."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any

from living_evidence.tools.audit import utc_now
from living_evidence.tools.claims.curation import active_claim_paths
from living_evidence.tools.normalize.vocab import (
    MANIFEST_FILE, Vocab, VocabEntry, normalize_alias,
)

DIMENSIONS = (
    "populations", "interventions", "comparators", "outcomes",
    "data_sources", "confounders",
)


def _hash(value: Any) -> str:
    raw = json.dumps(value, sort_keys=True, ensure_ascii=False, default=str,
                     separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _atomic_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(value, indent=2, ensure_ascii=False, default=str) + "\n",
                   encoding="utf-8")
    tmp.replace(path)


def load_proposal_records(store: str | Path, *,
                          exclude_pool: str | Path | None = None
                          ) -> dict[str, dict[str, Any]]:
    """Replay every compacted pool and crash-safe journal in run order.

    ProposalPool writes changed records to ``.jsonl`` before claim files are
    updated and compacts them into ``.json`` at successful run completion.
    Interrupted historical runs can therefore leave authoritative journal-only
    records that remain necessary to resolve persisted claim references.
    """
    root = Path(store) / "_audit" / "proposal-pools"
    excluded = (Path(exclude_pool).with_suffix("").resolve(strict=False)
                if exclude_pool is not None else None)
    logical: dict[Path, dict[str, Path]] = {}
    for path in (*root.glob("*.json"), *root.glob("*.jsonl")):
        base = path.with_suffix("").resolve(strict=False)
        if excluded is not None and base == excluded:
            continue
        logical.setdefault(base, {})[path.suffix] = path

    def order(item: tuple[Path, dict[str, Path]]) -> tuple[int, str]:
        base, members = item
        mtimes = []
        for path in members.values():
            try:
                mtimes.append(path.stat().st_mtime_ns)
            except OSError:
                pass
        return (max(mtimes, default=0), base.name)

    known: dict[str, dict[str, Any]] = {}
    for base, members in sorted(logical.items(), key=order):
        records: dict[str, dict[str, Any]] = {}
        snapshot = members.get(".json")
        if snapshot is not None:
            try:
                value = json.loads(snapshot.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                value = {}
            if isinstance(value, dict):
                records.update(value.get("records") or {})

        journal = members.get(".jsonl")
        if journal is not None:
            try:
                lines = journal.read_text(encoding="utf-8").splitlines()
            except OSError:
                lines = []
            for line in lines:
                try:
                    update = json.loads(line)
                except json.JSONDecodeError:
                    continue
                proposal_id = update.get("proposal_id")
                record = update.get("record")
                if (update.get("schema_version") == 1
                        and update.get("pool_id") == base.name
                        and isinstance(proposal_id, str)
                        and isinstance(record, dict)):
                    records[proposal_id] = record
        known.update(records)
    return known


def vocabulary_identity(vocab_root: str | Path, dimensions=DIMENSIONS) -> dict[str, Any]:
    """Return the named release and canonical content fingerprint."""
    root = Path(vocab_root)
    rows: dict[str, list[dict[str, Any]]] = {}
    for dim in dimensions:
        vocab = Vocab.load(dim, root=root, read_only=True)
        rows[dim] = sorted(
            (entry.model_dump() for entry in vocab.entries.values()),
            key=lambda item: item["code"],
        )
    fingerprint = _hash(rows)
    manifest = None
    path = root / MANIFEST_FILE
    if path.exists():
        try:
            candidate = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(candidate, dict):
                manifest = candidate
        except (OSError, json.JSONDecodeError):
            pass
    version = (manifest or {}).get("version")
    if not isinstance(version, str) or (manifest or {}).get("fingerprint") != fingerprint:
        version = f"snapshot-{fingerprint[:12]}"
    return {
        "schema_version": 1,
        "version": version,
        "fingerprint": fingerprint,
        "dimensions": list(dimensions),
        "manifest_path": str(path) if manifest else None,
        "release_dir": (manifest or {}).get("release_dir"),
    }


def _entry_content(entry: VocabEntry) -> dict[str, Any]:
    value = entry.model_dump()
    value["status"] = "provisional"
    value["synonyms"] = sorted(set(value.get("synonyms") or []), key=normalize_alias)
    return value


def _entry_equivalent(left: VocabEntry, right: VocabEntry) -> bool:
    return (left.code == right.code
            and normalize_alias(left.label) == normalize_alias(right.label)
            and {normalize_alias(x) for x in left.synonyms}
            == {normalize_alias(x) for x in right.synonyms})


def _safe_provisional_reuse(left: VocabEntry, right: VocabEntry) -> bool:
    """Conservatively recognize two run-local proposals as the same concept.

    A model-generated slug alone is not enough: it can erase meaningful
    qualifiers such as different follow-up windows or exposure strata.  Reuse
    therefore requires the same slug plus either the same preferred label or
    an explicit cross-reference in one proposal's synonym list.
    """
    if left.code != right.code:
        return False
    left_label = normalize_alias(left.label)
    right_label = normalize_alias(right.label)
    if left_label == right_label:
        return True
    left_aliases = {normalize_alias(value) for value in left.synonyms}
    right_aliases = {normalize_alias(value) for value in right.synonyms}
    return right_label in left_aliases or left_label in right_aliases


def _isolated_code(proposal_id: str, original_code: str) -> str:
    """Stable run-local code that cannot collapse two quarantined concepts."""
    return f"{original_code}--q-{proposal_id.removeprefix('p_')[:10]}"


def proposal_codes(record: dict[str, Any] | None) -> set[str]:
    """Codes that retain valid lineage to one proposal record.

    Current runs persist the isolated code for a quarantined proposal.  Older
    interrupted runs can retain the proposal's original entry code in a claim
    while the append-only journal already records the later quarantine state.
    Both representations point to the same proposal and remain review-gated.
    """
    if not record:
        return set()
    codes = {
        (record.get("entry") or {}).get("code"),
        record.get("resolved_code"),
    }
    return {str(code) for code in codes if isinstance(code, str) and code}


class ProposalPool:
    """Append-only run-scoped proposal inventory with deterministic identities."""

    def __init__(self, path: str | Path, *, pool_id: str,
                 base_vocabulary: dict[str, Any], vocabs: dict[str, Vocab]):
        self.path = Path(path)
        self.pool_id = pool_id
        self.base_vocabulary = dict(base_vocabulary)
        self.vocabs = vocabs
        self.data = self._load()
        self._dirty: set[str] = set()
        self._journal_handle = None

    def _load(self) -> dict[str, Any]:
        journal = self.path.with_suffix(".jsonl")
        if self.path.exists():
            try:
                value = json.loads(self.path.read_text(encoding="utf-8"))
                if (isinstance(value, dict) and value.get("pool_id") == self.pool_id
                        and value.get("base_vocabulary", {}).get("fingerprint")
                        == self.base_vocabulary.get("fingerprint")):
                    value.setdefault("records", {})
                    data = value
                else:
                    data = None
            except (OSError, json.JSONDecodeError):
                data = None
        else:
            data = None
        if data is None:
            data = {
                "schema_version": 1, "pool_id": self.pool_id,
                "created_at": utc_now(), "updated_at": utc_now(),
                "base_vocabulary": self.base_vocabulary, "records": {},
            }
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
                proposal_id, record = update.get("proposal_id"), update.get("record")
                if (update.get("schema_version") == 1
                        and update.get("pool_id") == self.pool_id
                        and isinstance(proposal_id, str) and isinstance(record, dict)):
                    data["records"][proposal_id] = record
        return data

    @property
    def records(self) -> dict[str, dict[str, Any]]:
        return self.data["records"]

    def save(self) -> None:
        """Append changed proposal records; successful runs compact at the end."""
        self.data["updated_at"] = utc_now()
        if not self._dirty:
            return
        journal = self.path.with_suffix(".jsonl")
        journal.parent.mkdir(parents=True, exist_ok=True)
        if self._journal_handle is None:
            self._journal_handle = journal.open("a", encoding="utf-8", newline="\n")
        for proposal_id in sorted(self._dirty):
            self._journal_handle.write(json.dumps({
                "schema_version": 1, "pool_id": self.pool_id,
                "proposal_id": proposal_id,
                "record": self.records[proposal_id],
            }, sort_keys=True, ensure_ascii=False, default=str) + "\n")
        self._journal_handle.flush()
        self._dirty.clear()

    def compact(self) -> None:
        self.save()
        if self._journal_handle is not None:
            self._journal_handle.close()
            self._journal_handle = None
        _atomic_json(self.path, self.data)
        journal = self.path.with_suffix(".jsonl")
        if journal.exists():
            journal.unlink()

    def __del__(self):
        if getattr(self, "_journal_handle", None) is not None:
            self._journal_handle.close()

    def resolves(self, proposal_id: str | None, code: str | None = None) -> bool:
        row = self.records.get(proposal_id or "")
        if not row:
            return False
        if row.get("status") not in {"review_pending", "published", "quarantined"}:
            return False
        codes = proposal_codes(row)
        return bool(codes and (code is None or code in codes))

    def match_run_local(self, label: str, *, dimension: str,
                        occurrence: dict[str, Any]) -> dict[str, Any] | None:
        """Match an unambiguous provisional alias within this logical run.

        The shared vocabulary remains frozen.  A hit reuses the proposal ID and
        records another occurrence so review and publication retain complete
        provenance.  Ambiguous aliases fall through to the configured
        normalizer for an independent decision.
        """
        normalized = normalize_alias(label)
        if not normalized:
            return None
        matches: list[dict[str, Any]] = []
        for row in self.records.values():
            if (row.get("dimension") != dimension
                    or row.get("status") != "review_pending"):
                continue
            entry = row.get("entry") or {}
            aliases = {
                normalize_alias(entry.get("label")),
                *(normalize_alias(value) for value in (entry.get("synonyms") or [])),
                *(normalize_alias(value) for value in (row.get("source_labels") or [])),
            }
            aliases.discard("")
            if normalized in aliases:
                matches.append(row)
        if len(matches) > 1:
            return {
                "status": "ambiguous",
                "proposal_ids": sorted(row["proposal_id"] for row in matches),
            }
        if not matches:
            return None
        row = matches[0]
        self._append_occurrence(row, occurrence)
        if label not in row["source_labels"]:
            row["source_labels"].append(label)
            row["normalized_source_labels"].append(normalized)
            row["updated_at"] = utc_now()
            self._dirty.add(row["proposal_id"])
        self.save()
        return {
            "status": "hit",
            "code": row.get("entry", {}).get("code"),
            "disposition": "run_local_provisional_match",
            "proposal_id": row["proposal_id"],
            "failure": None,
        }

    @staticmethod
    def _occurrence_key(occurrence: dict[str, Any]) -> str:
        return _hash({k: occurrence.get(k) for k in (
            "claim_identity", "claim_id", "field_path", "work_key")})

    def _append_occurrence(self, row: dict[str, Any], occurrence: dict[str, Any]) -> None:
        occurrence = {**occurrence, "occurrence_key": self._occurrence_key(occurrence)}
        have = {x.get("occurrence_key") for x in row.setdefault("occurrences", [])}
        if occurrence["occurrence_key"] not in have:
            row["occurrences"].append(occurrence)
        row["occurrence_count"] = len(row["occurrences"])
        row["updated_at"] = utc_now()
        if row.get("proposal_id"):
            self._dirty.add(row["proposal_id"])

    def _new_record(self, proposal_id: str, *, status: str, dimension: str,
                    source_label: str, entry: VocabEntry,
                    decision_identity: dict[str, Any], occurrence: dict[str, Any],
                    reason: str | None = None,
                    resolved_code: str | None = None,
                    conflicts: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        row = {
            "proposal_id": proposal_id, "status": status,
            "dimension": dimension, "source_labels": [source_label],
            "normalized_source_labels": [normalize_alias(source_label)],
            "entry": _entry_content(entry), "entry_hash": _hash(_entry_content(entry)),
            "decision_identity": decision_identity,
            "reason": reason, "resolved_code": resolved_code,
            "conflicts": conflicts or [], "created_at": utc_now(),
            "updated_at": utc_now(), "occurrences": [], "occurrence_count": 0,
        }
        self._append_occurrence(row, occurrence)
        self.records[proposal_id] = row
        self._dirty.add(proposal_id)
        return row

    def _quarantine(self, *, dimension: str, source_label: str,
                    entry: VocabEntry, decision_identity: dict[str, Any],
                    occurrence: dict[str, Any], reason: str,
                    conflicts: list[dict[str, Any]]) -> dict[str, Any]:
        proposal_id = "p_" + _hash({
            "dimension": dimension, "entry": _entry_content(entry),
            "base": self.base_vocabulary.get("fingerprint"), "reason": reason,
        })[:24]
        row = self.records.get(proposal_id)
        if row is None:
            row = self._new_record(
                proposal_id, status="quarantined", dimension=dimension,
                source_label=source_label, entry=entry,
                decision_identity=decision_identity, occurrence=occurrence,
                reason=reason, conflicts=conflicts,
            )
        else:
            self._append_occurrence(row, occurrence)
        resolved_code = row.get("resolved_code") or _isolated_code(
            proposal_id, row.get("entry", {}).get("code") or entry.code)
        row["resolved_code"] = resolved_code
        row["updated_at"] = utc_now()
        self._dirty.add(proposal_id)
        self.save()
        return {
            "code": resolved_code, "disposition": "proposal_quarantined",
            "proposal_id": proposal_id,
            "failure": {"failure_type": reason, "retryable": False,
                        "conflicts": conflicts},
        }

    def admit(self, proposed: dict[str, Any], *, dimension: str, source_label: str,
              decision_identity: dict[str, Any], occurrence: dict[str, Any]) -> dict[str, Any]:
        if dimension not in DIMENSIONS:
            return self._invalid(dimension, source_label, proposed, decision_identity,
                                 occurrence, "invalid_dimension")
        try:
            entry = VocabEntry(**{**proposed, "status": "provisional"})
        except (TypeError, ValueError) as exc:
            return self._invalid(
                dimension, source_label, proposed, decision_identity, occurrence,
                "invalid_proposal", error=f"{type(exc).__name__}: {exc}"[:500])
        if not entry.code.strip() or not entry.label.strip():
            return self._invalid(dimension, source_label, proposed, decision_identity,
                                 occurrence, "invalid_proposal")

        conflicts: list[dict[str, Any]] = []
        local = self.vocabs[dimension]
        existing_code = local.entries.get(entry.code)
        alias_hits = local.alias_matches(entry.label)
        if existing_code is not None and not _entry_equivalent(existing_code, entry):
            conflicts.append({"kind": "published_code_collision", "dimension": dimension,
                              "code": existing_code.code})
        if len(alias_hits) > 1:
            conflicts.append({"kind": "ambiguous_published_alias", "dimension": dimension,
                              "codes": sorted(x.code for x in alias_hits)})
        if existing_code is not None and _entry_equivalent(existing_code, entry):
            return self._record_exact_reuse(entry, dimension, source_label,
                                            decision_identity, occurrence, existing_code.code)
        if len(alias_hits) == 1 and not conflicts:
            return self._record_exact_reuse(entry, dimension, source_label,
                                            decision_identity, occurrence, alias_hits[0].code)

        # A dimension is an occurrence role, not a global semantic domain.
        # Cross-role reuse (e.g. semaglutide as intervention and comparator) is
        # therefore not a collision. The semantic registry later decides whether
        # the bindings share one Concept or merely similar wording.

        entry_hash = _hash(_entry_content(entry))
        normalized_source = normalize_alias(source_label)
        for row in self.records.values():
            if row.get("dimension") != dimension:
                continue
            if row.get("status") == "quarantined":
                continue
            if row.get("entry_hash") == entry_hash:
                self._append_occurrence(row, occurrence)
                if source_label not in row["source_labels"]:
                    row["source_labels"].append(source_label)
                    row["normalized_source_labels"].append(normalized_source)
                self.save()
                return {"code": entry.code, "disposition": "proposed",
                        "proposal_id": row["proposal_id"], "failure": None}
            other_entry = row.get("entry", {})
            try:
                other_model = VocabEntry(**other_entry)
            except (TypeError, ValueError):
                other_model = None
            if other_model is not None and _safe_provisional_reuse(other_model, entry):
                self._append_occurrence(row, occurrence)
                if source_label not in row["source_labels"]:
                    row["source_labels"].append(source_label)
                    row["normalized_source_labels"].append(normalized_source)
                row.setdefault("equivalent_entry_hashes", [])
                if entry_hash not in row["equivalent_entry_hashes"]:
                    row["equivalent_entry_hashes"].append(entry_hash)
                self.save()
                return {"code": other_model.code, "disposition": "proposed",
                        "proposal_id": row["proposal_id"], "failure": None}
            if other_entry.get("code") == entry.code:
                conflicts.append({"kind": "pool_code_collision",
                                  "proposal_id": row["proposal_id"], "code": entry.code})
            if normalize_alias(other_entry.get("label")) == normalize_alias(entry.label):
                conflicts.append({"kind": "pool_alias_collision",
                                  "proposal_id": row["proposal_id"],
                                  "code": other_entry.get("code")})
            if normalized_source in row.get("normalized_source_labels", []):
                conflicts.append({"kind": "source_decision_conflict",
                                  "proposal_id": row["proposal_id"]})
        if conflicts:
            for conflict in conflicts:
                prior = self.records.get(conflict.get("proposal_id", ""))
                if prior is not None:
                    prior["status"] = "quarantined"
                    prior["reason"] = "proposal_collision"
                    prior["resolved_code"] = prior.get("resolved_code") or _isolated_code(
                        prior["proposal_id"], prior.get("entry", {}).get("code") or "proposal")
                    prior.setdefault("conflicts", []).append({
                        "kind": "conflicts_with_later_proposal",
                        "entry_hash": entry_hash,
                    })
                    prior["updated_at"] = utc_now()
                    self._dirty.add(prior["proposal_id"])
            return self._quarantine(
                dimension=dimension, source_label=source_label, entry=entry,
                decision_identity=decision_identity, occurrence=occurrence,
                reason="proposal_collision", conflicts=conflicts,
            )

        proposal_id = "p_" + _hash({
            "dimension": dimension, "entry": _entry_content(entry),
            "base": self.base_vocabulary.get("fingerprint"),
            "policy": decision_identity.get("decision_policy_version"),
        })[:24]
        row = self.records.get(proposal_id)
        if row is None:
            self._new_record(
                proposal_id, status="review_pending", dimension=dimension,
                source_label=source_label, entry=entry,
                decision_identity=decision_identity, occurrence=occurrence,
            )
        else:
            self._append_occurrence(row, occurrence)
        self.save()
        return {"code": entry.code, "disposition": "proposed",
                "proposal_id": proposal_id, "failure": None}

    def _record_exact_reuse(self, entry: VocabEntry, dimension: str,
                            source_label: str, decision_identity: dict[str, Any],
                            occurrence: dict[str, Any], resolved_code: str) -> dict[str, Any]:
        proposal_id = "p_" + _hash({
            "dimension": dimension, "entry": _entry_content(entry),
            "base": self.base_vocabulary.get("fingerprint"),
            "resolved_code": resolved_code,
        })[:24]
        row = self.records.get(proposal_id)
        if row is None:
            self._new_record(
                proposal_id, status="exact_reused", dimension=dimension,
                source_label=source_label, entry=entry,
                decision_identity=decision_identity, occurrence=occurrence,
                reason="deterministic_alias_or_identical_code",
                resolved_code=resolved_code,
            )
        else:
            self._append_occurrence(row, occurrence)
        self.save()
        return {"code": resolved_code, "disposition": "normalizer_matched",
                "proposal_id": None, "failure": None}

    def _invalid(self, dimension: str, source_label: str, proposed: Any,
                 decision_identity: dict[str, Any], occurrence: dict[str, Any],
                 reason: str, error: str | None = None) -> dict[str, Any]:
        bounded = proposed if isinstance(proposed, dict) else {"raw_type": type(proposed).__name__}
        proposal_id = "p_" + _hash({
            "dimension": dimension, "source_label": normalize_alias(source_label),
            "proposed": bounded, "base": self.base_vocabulary.get("fingerprint"),
            "reason": reason,
        })[:24]
        row = self.records.get(proposal_id)
        if row is None:
            row = {
                "proposal_id": proposal_id, "status": "quarantined",
                "dimension": dimension, "source_labels": [source_label],
                "normalized_source_labels": [normalize_alias(source_label)],
                "entry": bounded, "entry_hash": _hash(bounded),
                "decision_identity": decision_identity, "reason": reason,
                "resolved_code": None,
                "conflicts": [{"kind": reason, "error": error}],
                "created_at": utc_now(), "updated_at": utc_now(),
                "occurrences": [], "occurrence_count": 0,
            }
            self.records[proposal_id] = row
            self._dirty.add(proposal_id)
        self._append_occurrence(row, occurrence)
        self.save()
        return {"code": None, "disposition": "invalid", "proposal_id": proposal_id,
                "failure": {"failure_type": reason, "retryable": False,
                            "error": error}}

    def summary(self) -> dict[str, Any]:
        by_status: dict[str, int] = {}
        occurrences_by_status: dict[str, int] = {}
        by_dimension: dict[str, dict[str, int]] = {}
        occurrences = 0
        for row in self.records.values():
            status = row.get("status", "unknown")
            dim = row.get("dimension", "unknown")
            by_status[status] = by_status.get(status, 0) + 1
            row_occurrences = int(row.get("occurrence_count", 0))
            occurrences_by_status[status] = (
                occurrences_by_status.get(status, 0) + row_occurrences)
            by_dimension.setdefault(dim, {})[status] = (
                by_dimension.setdefault(dim, {}).get(status, 0) + 1)
            occurrences += row_occurrences
        return {"pool_id": self.pool_id, "records": len(self.records),
                "occurrences": occurrences, "by_status": by_status,
                "occurrences_by_status": occurrences_by_status,
                "accounting_passed": sum(occurrences_by_status.values()) == occurrences,
                "by_dimension": by_dimension}

    def write_delta(self, path: str | Path) -> dict[str, Any]:
        proposals = [
            {"proposal_id": row["proposal_id"], "dimension": row["dimension"],
             "entry": row["entry"], "occurrence_count": row["occurrence_count"],
             "source_labels": row["source_labels"],
             "decision_identity": row["decision_identity"]}
            for row in self.records.values() if row.get("status") == "review_pending"
        ]
        proposals.sort(key=lambda row: (row["dimension"], row["proposal_id"]))
        delta = {
            "schema_version": 1,
            "delta_id": "vd_" + _hash({"pool": self.pool_id, "proposals": proposals})[:24],
            "created_at": utc_now(), "pool_id": self.pool_id,
            "pool_path": str(self.path), "base_vocabulary": self.base_vocabulary,
            "proposals": proposals,
        }
        _atomic_json(Path(path), delta)
        return delta


def proposal_integrity(store: str | Path, vocab_root: str | Path,
                       pool: ProposalPool | None = None) -> dict[str, Any]:
    """Verify that every Claim proposal reference resolves and agrees on code."""
    store = Path(store)
    vocabs = {dim: Vocab.load(dim, root=Path(vocab_root), read_only=True)
              for dim in DIMENSIONS}
    known = load_proposal_records(
        store, exclude_pool=pool.path if pool is not None else None)
    if pool is not None:
        # The active/resumed run is authoritative when stable proposal ids also
        # occur in older run pools with a different review state.
        known.update(pool.records)
    failures = []
    checked = 0
    facet_dims = {"population": "populations", "intervention": "interventions",
                  "comparator": "comparators", "outcome": "outcomes"}
    for path in active_claim_paths(store):
        try:
            claim = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        for field_path, proposal_id in (claim.get("proposal_refs") or {}).items():
            checked += 1
            if field_path in facet_dims:
                code = (claim.get(field_path) or {}).get("code")
                dim = facet_dims[field_path]
            else:
                code = (claim.get("codes") or {}).get(field_path)
                dim = "data_sources" if field_path == "rwe.data_source_name" else "confounders"
            if code in vocabs[dim].entries:
                continue
            row = known.get(proposal_id)
            if (not row or row.get("status") not in {
                    "review_pending", "published", "quarantined"}
                    or row.get("dimension") != dim
                    or code not in proposal_codes(row)):
                failures.append({"claim_id": claim.get("claim_id"),
                                 "field_path": field_path,
                                 "proposal_id": proposal_id, "code": code,
                                 "reason": "orphan_or_mismatched_proposal_reference"})
    return {"passed": not failures, "checked_references": checked,
            "orphan_references": len(failures), "failures": failures}


def remove_quarantined_claim_references(store: str | Path,
                                        pool: ProposalPool) -> int:
    """Isolate codes whose proposal became quarantined later in the same run.

    Claims keep a stable proposal reference and a unique run-local code, so the
    later two-reviewer semantic adjudication can recover every occurrence.
    Quarantined codes are never published and remain synthesis-blocking.
    """
    store = Path(store)
    impacted = 0
    # Scan claim references rather than relying on proposal occurrences.  A
    # resumed field may legitimately reuse a proposal without appending another
    # occurrence; if that proposal is quarantined later in the pass, the claim
    # still has to receive the isolated code.
    for path in active_claim_paths(store):
        try:
            claim = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        refs = dict(claim.get("proposal_refs") or {})
        changed = False
        quarantined_ids: set[str] = set()
        for field, proposal_id in refs.items():
            row = pool.records.get(proposal_id)
            if not row or row.get("status") != "quarantined":
                continue
            isolated = row.get("resolved_code") or _isolated_code(
                proposal_id, row.get("entry", {}).get("code") or "proposal")
            row["resolved_code"] = isolated
            if field in {"population", "intervention", "comparator", "outcome"}:
                facet = dict(claim.get(field) or {})
                if facet.get("code") != isolated:
                    facet["code"] = isolated
                    claim[field] = facet
                    changed = True
            else:
                codes = dict(claim.get("codes") or {})
                if codes.get(field) != isolated:
                    codes[field] = isolated
                    claim["codes"] = codes
                    changed = True
            quarantined_ids.add(proposal_id)
        if not quarantined_ids:
            continue
        reasons = set(claim.get("review_reasons") or [])
        for proposal_id in quarantined_ids:
            reasons.add(
                f"normalize: proposal {proposal_id} quarantined for semantic review")
        claim["review_reasons"] = sorted(reasons)
        claim["needs_review"] = True
        claim["code_status"] = "provisional"
        claim["proposal_refs"] = refs
        if changed:
            _atomic_json(path, claim)
        impacted += 1
    return impacted
