"""Citation gate: pluggable, fail-closed, ingestion-aware verdict mapping."""
from __future__ import annotations

import json
import re
import subprocess
from collections.abc import Mapping
from typing import Any, Protocol

from living_evidence.tools.schema.models import LifecycleStatus, Study, Verification

_ACCEPT = {"verified", "preprint", "metadata_mismatch", "retracted"}
# Identifier preference order for gating. The first identifier whose canonical
# metadata matches the record wins.
_ID_KINDS = ("pmid", "doi", "nct")
# Two titles are the same paper when their token-overlap coefficient
# (|A∩B| / min(|A|,|B|)) clears this bar. Overlap (not Jaccard) so a truncated
# record title still matches its fuller canonical form.
_TITLE_MATCH_THRESHOLD = 0.6
_MIN_TITLE_TOKENS = 3
_TOKEN_RE = re.compile(r"[a-z0-9]+")


class GateUnreachable(RuntimeError):
    """Raised when the citation gate cannot be reached (fail-closed trigger)."""


class CitationGate(Protocol):
    def verify(self, identifier: str) -> dict[str, Any]:
        """Return a verdict dict with at least {'status': ...}. Raise GateUnreachable if down."""
        ...


class FakeGate:
    """Test gate backed by a fixed {identifier: verdict} map."""

    def __init__(self, verdicts: Mapping[str, dict[str, Any]]):
        self._verdicts = dict(verdicts)

    def verify(self, identifier: str) -> dict[str, Any]:
        return self._verdicts.get(identifier, {"status": "missing"})


class SubprocessGate:
    """Shells out to a configured citation_verify command emitting JSON on stdout."""

    def __init__(self, cmd: list[str]):
        self._cmd = cmd

    def verify(self, identifier: str) -> dict[str, Any]:
        try:
            proc = subprocess.run(
                [*self._cmd, identifier], capture_output=True, text=True, timeout=60,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise GateUnreachable(str(exc)) from exc
        if proc.returncode != 0 or not proc.stdout.strip():
            raise GateUnreachable(f"gate exited {proc.returncode}: {proc.stderr[:200]}")
        try:
            return json.loads(proc.stdout)
        except json.JSONDecodeError as exc:
            # Malformed gate output must fail closed, not crash the pipeline.
            raise GateUnreachable(f"gate returned malformed JSON: {exc}") from exc


def _candidate_identifiers(study: Study) -> list[str]:
    return [
        f"{kind}:{study.identifiers[kind]}"
        for kind in _ID_KINDS
        if study.identifiers.get(kind)
    ]


def _title_tokens(title: str) -> set[str]:
    return set(_TOKEN_RE.findall(title.lower()))


def _metadata_consistent(study: Study, verdict: Mapping[str, Any]) -> bool | None:
    """Does the canonical metadata in *verdict* describe THIS record?

    Returns True/False when there is enough data to judge (title overlap, else
    year), or None when there is not — in which case the caller must NOT
    override the verdict (preserves behavior for metadata-poor records).
    """
    canonical_title = verdict.get("title")
    if study.title and canonical_title:
        a = _title_tokens(study.title)
        b = _title_tokens(canonical_title)
        smaller = min(len(a), len(b))
        if smaller >= _MIN_TITLE_TOKENS:
            overlap = len(a & b) / smaller
            return overlap >= _TITLE_MATCH_THRESHOLD
    canonical_year = verdict.get("year")
    if study.year is not None and isinstance(canonical_year, int):
        return abs(study.year - canonical_year) <= 1
    return None


def _heal_identifiers(study: Study, verdict: Mapping[str, Any]) -> dict[str, str]:
    """Adopt the matched canonical record's PMID/DOI so a stale/wrong stored
    identifier (the bug this gate guards against) self-corrects for EXTRACT."""
    ids = dict(study.identifiers)
    for kind in ("pmid", "doi"):
        if (val := verdict.get(kind)):
            ids[kind] = str(val)
    return ids


def gate_study(study: Study, gate: CitationGate) -> tuple[Study, bool]:
    """Gate the study's identifiers. Verify each candidate and accept the first
    whose canonical metadata matches the record. Return (updated_study, accept).

    Fail-closed: a real-but-wrong identifier (verifies, but its canonical title
    does not match the record) is rejected to the queue, not accepted.
    """
    candidates = _candidate_identifiers(study)
    if not candidates:
        v = Verification(status="unverified", note="no identifier to gate")
        return study.model_copy(update={"verification": v}), False

    unreachable_note: str | None = None
    mismatch: tuple[str, str] | None = None  # (identifier, canonical_title)
    last_nonaccept: Verification | None = None

    for identifier in candidates:
        try:
            verdict = gate.verify(identifier)
        except GateUnreachable as exc:
            unreachable_note = str(exc)
            continue

        status = verdict.get("status", "missing")
        if status not in _ACCEPT:
            last_nonaccept = Verification(
                status=status, checked_id=identifier, note=verdict.get("note")
            )
            continue

        # Accept-eligible status — confirm the canonical record is actually THIS
        # paper before trusting it (guards against a mis-assigned identifier).
        if _metadata_consistent(study, verdict) is False:
            mismatch = (identifier, str(verdict.get("title") or ""))
            continue

        note = "retracted" if status == "retracted" else verdict.get("note")
        v = Verification(status=status, checked_id=identifier, note=note)
        return study.model_copy(
            update={
                "identifiers": _heal_identifiers(study, verdict),
                "verification": v,
                "lifecycle_status": LifecycleStatus.gated,
            }
        ), True

    # No candidate produced a consistent accept -> fail closed (queue).
    if mismatch is not None:
        ident, ctitle = mismatch
        note = (
            f"identifier-metadata mismatch: {ident} resolves to '{ctitle[:120]}', "
            f"which does not match the record title '{(study.title or '')[:120]}' "
            f"- likely a wrong or stale identifier"
        )
        v = Verification(status="metadata_mismatch", checked_id=ident, note=note)
        return study.model_copy(update={"verification": v}), False
    if last_nonaccept is not None:
        return study.model_copy(update={"verification": last_nonaccept}), False
    v = Verification(
        status="unverified",
        checked_id=candidates[0],
        note=f"gate unreachable: {unreachable_note}",
    )
    return study.model_copy(update={"verification": v}), False
