"""The human-review overlay: load decisions and apply them on top of pristine,
machine-generated nodes at read time. Re-runs never touch the overlay; it
re-attaches by content identity (see identity.py)."""
from __future__ import annotations

import json
import types
import typing
from pathlib import Path
from typing import Any

from living_evidence.tools.review.identity import study_content_key
from living_evidence.tools.schema.models import Claim, ClaimRelevance, Study


class Overlay:
    def __init__(self, studies: dict[str, dict], claims: dict[str, dict],
                 claim_families: dict[str, dict] | None = None,
                 estimands: dict[str, dict] | None = None):
        self._studies = studies
        self._claims = claims
        self._claim_families = claim_families or {}
        self._estimands = estimands or {}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Overlay":
        return cls(dict(data.get("studies") or {}), dict(data.get("claims") or {}),
                   dict(data.get("claim_families") or {}),
                   dict(data.get("estimands") or {}))

    @classmethod
    def load(cls, path: str | Path) -> "Overlay":
        p = Path(path)
        if not p.exists():
            return cls({}, {})
        return cls.from_dict(json.loads(p.read_text(encoding="utf-8")))

    def study(self, key: str | None) -> dict | None:
        return self._studies.get(key) if key else None

    def claim(self, key: str | None) -> dict | None:
        return self._claims.get(key) if key else None

    def claim_decision(self, claim: Claim) -> dict | None:
        """Estimate-only review; broader approvals never cascade to children."""
        keys = claim.review_keys or {}
        return (self._claims.get(keys.get("estimate", ""))
                or self.claim(claim.content_key))

    def estimand_decision(self, claim: Claim) -> dict | None:
        return self._estimands.get((claim.review_keys or {}).get("estimand", ""))

    def family_decision(self, claim: Claim) -> dict | None:
        return self._claim_families.get((claim.review_keys or {}).get("family", ""))

    def stale_claim_keys(self, present: set[str]) -> set[str]:
        return set(self._claims) - set(present)

    def rollup(self, present_claim_keys: set[str]) -> dict[str, int]:
        out = {"approved": 0, "rejected": 0, "flagged": 0, "corrected": 0, "stale": 0}
        verdict_field = {"approve": "approved", "reject": "rejected", "flag": "flagged"}
        for d in self._claims.values():
            key = verdict_field.get(d.get("verdict"))
            if key:
                out[key] += 1
            if d.get("field_corrections"):
                out["corrected"] += 1
        out["stale"] = len(self.stale_claim_keys(present_claim_keys))
        return out


def _set_path(obj, dotted: str, value) -> None:
    """Set a one-level-nested attribute, e.g. 'finding.value' -> obj.finding.value."""
    head, _, tail = dotted.partition(".")
    if tail:
        setattr(getattr(obj, head), tail, value)
    else:
        setattr(obj, head, value)


def _get_path(obj, dotted: str):
    """Get a one-level-nested attribute, e.g. 'outcome.label' -> obj.outcome.label, returning None if any segment missing."""
    head, _, tail = dotted.partition(".")
    cur = getattr(obj, head, None)
    if tail:
        cur = getattr(cur, tail, None) if cur is not None else None
    return cur


def _strip_optional(ann):
    """Return sole non-None member of Optional/Union annotation, else ann."""
    origin = typing.get_origin(ann)
    if origin in (typing.Union, types.UnionType):
        non_none = [arg for arg in typing.get_args(ann) if arg is not type(None)]
        if len(non_none) == 1:
            return non_none[0]
    return ann


def _field_is_text(model_cls, dotted: str) -> bool:
    """True iff pydantic annotation at `dotted` (one level deep) is str, str | None or list[str].
    False for float/float | None, any path that does not resolve to a field
    (unknown/typo -> note-only, never crash)."""
    head, _, tail = dotted.partition(".")
    f = getattr(model_cls, "model_fields", {}).get(head)
    if f is None:
        return False
    ann = f.annotation
    if tail:
        sub = _strip_optional(ann)
        subfields = getattr(sub, "model_fields", None)
        if not subfields:
            return False
        f2 = subfields.get(tail)
        if f2 is None:
            return False
        ann = f2.annotation
    return _strip_optional(ann) in (str, list[str])


def text_value(obj, dotted: str, text: str):
    """The corrected text as the field holds it: a list of names is written "a; b"."""
    return ([part.strip() for part in text.split(";") if part.strip()]
            if isinstance(_get_path(obj, dotted), list) else text)


def apply_to_study(study: Study, ov: Overlay) -> tuple[Study, str | None]:
    d = ov.study(study_content_key(study.identifiers))
    if not d:
        return study, None
    verdict = d.get("verdict")
    reasons = list(study.review_reasons)
    needs = study.needs_review
    if verdict in ("reject", "flag"):
        reasons.append(f"human: {verdict} — {d.get('note', '')}".strip())
        needs = True
    return study.model_copy(update={"needs_review": needs, "review_reasons": reasons}), verdict


def apply_to_claim(claim: Claim, ov: Overlay) -> tuple[Claim, str | None]:
    d = ov.claim_decision(claim)
    if not d:
        return claim, None
    updated = claim.model_copy(deep=True)
    reasons = list(updated.review_reasons)
    relevance_disposition = d.get("relevance_disposition")
    if relevance_disposition in ("protocol_specific", "out_of_scope", "uncertain"):
        updated.relevance = ClaimRelevance(
            disposition=relevance_disposition,
            reason=d.get("relevance_reason") or d.get("note") or "human adjudication",
            judged_against=updated.relevance.judged_against,
            method="human", prompt_version="human-review-v1",
            input_reference=updated.relevance.input_reference,
            decided_at=d.get("adjudicated_at"),
            human_adjudicated=True,
            decision_trace=[{"source": "review_overlay", "content_key": claim.content_key}],
        )
        reasons = [r for r in reasons if not r.startswith("claim relevance:")]
        if relevance_disposition == "uncertain":
            reasons.append("claim relevance: uncertain after human adjudication")
    for path, corr in (d.get("field_corrections") or {}).items():
        applied = False
        if "value" in corr:
            _set_path(updated, path, corr["value"]); applied = True
        if "ci" in corr and "." in path:
            _set_path(updated, path.rsplit(".", 1)[0] + ".ci", corr["ci"]); applied = True
        if applied:
            reasons.append(f"human-corrected {path} — {corr.get('note', '')}".strip())
            continue
        if "text" in corr and _field_is_text(Claim, path):
            _set_path(updated, path, text_value(updated, path, corr["text"]))
            if path.endswith(".label"):
                facet = getattr(updated, path.split(".", 1)[0], None)
                if facet is not None and getattr(facet, "code", None) is not None:
                    facet.code = None
            was = corr.get("was", "")
            note = corr.get("note", "")
            reason = f"human-corrected {path}: {was!r} → {corr['text']!r}"
            if note:
                reason += f" — {note}"
            reasons.append(reason)
            continue
        if corr.get("note"):
            reasons.append(f"human note on {path} — {corr['note']}".strip())
    verdict = d.get("verdict")
    needs = updated.needs_review
    if verdict == "flag":
        reasons.append(f"human: flag — {d.get('note', '')}".strip())
        needs = True
    elif verdict == "reject":
        # Excluded by a human — mark it visibly on read (a synthesis consumer
        # filters on the verdict; readers see the marker). Not "needs review".
        reasons.append(f"human: rejected (excluded) — {d.get('note', '')}".strip())
        needs = False
    elif verdict == "approve":
        # Approval of extraction correctness is not an implicit scope decision.
        needs = updated.relevance.disposition == "uncertain"
        if needs and not any(r.startswith("claim relevance:") for r in reasons):
            reasons.append("claim relevance: uncertain (human scope decision still required)")
    updated = updated.model_copy(update={"needs_review": needs, "review_reasons": reasons})
    from living_evidence.tools.claims.hierarchy import attach_hierarchy
    return attach_hierarchy(updated), verdict
