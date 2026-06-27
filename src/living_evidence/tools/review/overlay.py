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
from living_evidence.tools.schema.models import Claim, Study


class Overlay:
    def __init__(self, studies: dict[str, dict], claims: dict[str, dict]):
        self._studies = studies
        self._claims = claims

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Overlay":
        return cls(dict(data.get("studies") or {}), dict(data.get("claims") or {}))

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
    """True iff pydantic annotation at `dotted` (one level deep) is str or str | None.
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
    return _strip_optional(ann) is str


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
    d = ov.claim(claim.content_key)
    if not d:
        return claim, None
    updated = claim.model_copy(deep=True)
    reasons = list(updated.review_reasons)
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
            _set_path(updated, path, corr["text"])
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
        needs = False
    return updated.model_copy(update={"needs_review": needs, "review_reasons": reasons}), verdict
