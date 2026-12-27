"""Project text-facet relabels from the review overlay onto pristine claim nodes.

Synthesis (normalize/canonicalize/mismatch) reads pristine c_*.json, not the
read-time overlay. This offline, deterministic, idempotent step writes a
reviewer's corrected text onto the pristine facet/finding field and clears the
affected canonical code so the next normalize re-codes from the corrected label.
It is called at the front of run_normalize. The durable record (including `was`
lineage) stays in the overlay; this only re-derives pristine."""
from __future__ import annotations

from pathlib import Path

from living_evidence.tools.claims.curation import active_claim_paths

from living_evidence.tools.review.overlay import (
    Overlay, _field_is_text, _get_path, _set_path, apply_to_claim, text_value)
from living_evidence.tools.review.reviews_io import reviews_path
from living_evidence.tools.schema.mdio import read_node, write_node
from living_evidence.tools.schema.models import Claim


def project_corrections(store_dir) -> dict:
    store = Path(store_dir)
    slug = store.name
    ov = Overlay.load(reviews_path(store, slug))
    claims_projected = fields_relabeled = codes_cleared = 0

    for cf in active_claim_paths(store):
        try:
            claim = read_node(cf)
        except (OSError, ValueError):
            continue
        d = ov.claim_decision(claim)
        if not d:
            continue
        changed = False
        applied, _ = apply_to_claim(claim, ov)
        if applied.relevance != claim.relevance:
            claim.relevance = applied.relevance
            claim.review_reasons = applied.review_reasons
            claim.needs_review = applied.needs_review
            changed = True
        for path, corr in (d.get("field_corrections") or {}).items():
            if path == "finding.value" and claim.finding is not None and "value" in corr:
                wanted = (corr["value"], corr.get("ci", claim.finding.ci))
                if (claim.finding.value, claim.finding.ci) != wanted:
                    claim.finding.value, claim.finding.ci = wanted
                    fields_relabeled += 1
                    changed = True
                continue
            if "text" not in corr or not _field_is_text(Claim, path):
                continue
            if _get_path(claim, path) != (wanted := text_value(claim, path, corr["text"])):
                _set_path(claim, path, wanted)
                fields_relabeled += 1
                changed = True
            if path.endswith(".label"):
                facet = getattr(claim, path.split(".", 1)[0], None)
                if facet is not None and getattr(facet, "code", None) is not None:
                    facet.code = None
                    claim.code_status = None
                    codes_cleared += 1
                    changed = True
        if changed:
            try:
                write_node(claim, cf)
            except (OSError, ValueError):
                continue
            claims_projected += 1

    return {"claims_projected": claims_projected,
            "fields_relabeled": fields_relabeled,
            "codes_cleared": codes_cleared}


def apply_corrections(store_dir) -> dict:
    """The recorded corrections, written to the findings the later steps read, with the
    ids and indexes derived from them. Terms and classes made for the old wording then count
    as out of date, so the steps after Extract redo only what changed."""
    from living_evidence.tools.claims.hierarchy import attach_hierarchy
    from living_evidence.tools.pipeline.extract_run import _sync_claim_hierarchy
    store = Path(store_dir)
    result = project_corrections(store)
    if result["claims_projected"]:
        for path in active_claim_paths(store):
            claim = read_node(path)
            updated = attach_hierarchy(claim)
            if updated != claim:
                write_node(updated, path)
        _sync_claim_hierarchy(store)
    return result
