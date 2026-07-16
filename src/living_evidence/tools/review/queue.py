"""Build the ordered review queue from a store's flagged claims: a `correctness`
tier (extraction_check mismatch/unsupported, one-at-a-time) then `groups`
(remaining flagged claims clustered by study, batch-reviewable). Pure read; the
skill walks the result and records verdicts via reviews_io.record_verdict.
Reuses generate.py's bundle helpers so the in-session bundle matches the HTML."""
from __future__ import annotations

import json
from pathlib import Path

from living_evidence.tools.claims.role import include_claim
from living_evidence.tools.review.generate import _claim_payload, _links
from living_evidence.tools.review.reviews_io import reviews_path
from living_evidence.tools.schema.mdio import read_node

_CORRECTNESS = ("mismatch", "unsupported")
_CORR_ORDER = {"mismatch": 0, "unsupported": 1}


def _bundle(claim, study) -> dict:
    b = _claim_payload(claim)
    b["review_reasons"] = list(claim.review_reasons)
    ec = claim.extraction_check
    b["extraction_check"] = ({"status": ec.status, "note": ec.note} if ec else None)
    b["study_id"] = claim.study_id
    b["study_title"] = study.title if study else None
    b["links"] = _links(study.identifiers) if study else []
    return b


def build_queue(store_dir: str | Path, slug: str,
                roles: set[str] | None = None) -> dict:
    """`roles` (from `--outcomes`) focuses the queue on claims of the given
    derived roles (None = all); subgroup/sensitivity sub-results are dropped from
    both the tiers and the `flagged` count when out of scope."""
    store = Path(store_dir)
    studies = {}
    for sf in sorted((store / "studies").glob("s_*.json")):
        s = read_node(sf)
        studies[s.study_id] = s

    recorded: set[str] = set()
    rp = reviews_path(store_dir, slug)
    if rp.exists():
        data = json.loads(rp.read_text(encoding="utf-8"))
        recorded = set((data.get("claims") or {}).keys())

    flagged = skipped = 0
    correctness = []
    rest = []
    for cf in sorted((store / "claims").glob("c_*.json")):
        c = read_node(cf)
        if not include_claim(c, roles):
            continue
        if not c.needs_review:
            continue
        flagged += 1
        if c.content_key in recorded:
            skipped += 1
            continue
        ec = c.extraction_check
        status = ec.status if ec else None
        if status in _CORRECTNESS:
            correctness.append(c)
        else:
            rest.append(c)

    correctness.sort(key=lambda c: (_CORR_ORDER.get(c.extraction_check.status, 9),
                                    c.content_key or ""))
    correctness_items = [_bundle(c, studies.get(c.study_id)) for c in correctness]

    by_study: dict[str, list] = {}
    for c in rest:
        by_study.setdefault(c.study_id, []).append(c)
    groups = []
    misc = []
    for sid, claims in by_study.items():
        if len(claims) == 1:
            misc.append(claims[0])
            continue
        shared = set(claims[0].review_reasons)
        for c in claims[1:]:
            shared &= set(c.review_reasons)
        study = studies.get(sid)
        groups.append({
            "group_key": f"study:{sid}",
            "study_title": study.title if study else None,
            "shared_reasons": sorted(shared),
            "items": [_bundle(c, study) for c in claims],
        })
    groups.sort(key=lambda g: -len(g["items"]))
    if misc:
        groups.append({
            "group_key": "misc", "study_title": None, "shared_reasons": [],
            "items": [_bundle(c, studies.get(c.study_id)) for c in misc],
        })

    remaining = len(correctness_items) + sum(len(g["items"]) for g in groups)
    return {
        "slug": slug,
        "counts": {"flagged": flagged, "recorded": skipped, "remaining": remaining},
        "tiers": [
            {"tier": "correctness", "label": "Extraction-check failures",
             "items": correctness_items},
            {"tier": "groups", "label": "Flag clusters", "groups": groups},
        ],
    }
