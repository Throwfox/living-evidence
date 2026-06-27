"""NORMALIZE runner: assign canonical codes to the 4 PICO facets of each claim.

For each claim facet (population/intervention/comparator/outcome): a cheap
synonym pre-filter (Vocab.match) resolves obvious hits without an LLM call;
otherwise the normalizer proposes a code (and may propose a new provisional vocab
entry, appended + saved). Fail-OPEN: a NormalizerUnreachable leaves the facet
uncoded and flags the claim. Codes write to Facet.code; the claim grain is
unchanged. code_status is 'validated' iff every coded facet's vocab entry is
validated, else 'provisional'.
"""
from __future__ import annotations

from pathlib import Path
from typing import Callable

from living_evidence.tools.normalize.normalizer import FieldNormalizer, NormalizerUnreachable
from living_evidence.tools.normalize.validate import validate_controlled_fields
from living_evidence.tools.normalize.vocab import Vocab, VocabEntry
from living_evidence.tools.progress import _noop
from living_evidence.tools.review.project import project_corrections
from living_evidence.tools.schema.mdio import read_node, write_node

_FACET_DIMENSION = {"population": "populations", "intervention": "interventions",
                    "comparator": "comparators", "outcome": "outcomes"}
# Tier-2 free-text method lists mapped into the claim-level `codes` map.
_LIST_DIMENSION = ("data_sources", "confounders")


def _resolve_code(label: str, dim: str, vocab: Vocab, normalizer: FieldNormalizer):
    """Map a free-text label to a canonical code: cheap synonym pre-filter, else
    the LLM normalizer (proposing+saving a provisional entry when it returns one).
    Returns (code|None, kind) with kind in matched|proposed|unmapped|unreachable."""
    hit = vocab.match(label)
    if hit:
        return hit.code, "matched"
    try:
        verdict = normalizer.normalize(label, dim, vocab)
    except NormalizerUnreachable:
        return None, "unreachable"
    code = verdict.get("code")
    pn = verdict.get("proposed_new")
    if code is None and isinstance(pn, dict) and pn.get("code"):
        entry = VocabEntry(**{**pn, "status": "provisional"})
        vocab.add_provisional(entry); vocab.save()
        return entry.code, "proposed"
    if code is None:
        return None, "unmapped"
    return code, "matched"


def run_normalize(store_dir, normalizer: FieldNormalizer, vocab_root: Path | None = None, *,
                  on_progress: Callable = _noop) -> dict:
    store = Path(store_dir)
    project_corrections(store)     # apply human text-relabels onto pristine, clear stale codes
    claims_dir = store / "claims"
    vocabs = {dim: Vocab.load(dim, root=vocab_root) for dim in _FACET_DIMENSION.values()}
    list_vocabs = {dim: Vocab.load(dim, root=vocab_root) for dim in _LIST_DIMENSION}

    claims_coded = fields_coded = proposed_new = unmapped = needs_review = 0
    codes_assigned = controlled_flagged = 0

    claim_files = sorted(claims_dir.glob("c_*.json"))
    _n = len(claim_files)
    _bucket = max(1, _n // 20)
    for _k, cf in enumerate(claim_files, 1):
        if _k % _bucket == 0 or _k == _n:
            on_progress({"phase": "normalize", "i": _k, "n": _n})
        claim = read_node(cf)
        coded_any = False
        all_validated = True
        # Normalize owns only its own (`normalize:`-prefixed) reasons. Drop any
        # from a prior run and recompute fresh, so a re-run that now codes cleanly
        # un-flags the claim; extract/verify reasons are preserved.
        reasons = [r for r in claim.review_reasons if not r.startswith("normalize:")]
        update_facets = {}

        for facet_name, dim in _FACET_DIMENSION.items():
            facet = getattr(claim, facet_name)
            if facet is None or not facet.label:
                continue
            vocab = vocabs[dim]
            code, kind = _resolve_code(facet.label, dim, vocab, normalizer)
            if kind == "proposed":
                proposed_new += 1
            if kind == "unreachable":
                chosen = vocab.entries.get(facet.code) if facet.code else None
                if chosen is not None:        # prior code still resolves — fail-open, keep it
                    if chosen.status != "validated":
                        all_validated = False
                    coded_any = True
                    continue
                if facet.code:                # had a code, but it's gone from vocab — drop it
                    update_facets[facet_name] = facet.model_copy(update={"code": None})
                reasons.append(f"normalize: {facet_name} uncoded (normalizer unreachable)")
                continue
            if code is None:                              # unmapped
                unmapped += 1
                reasons.append(f"normalize: {facet_name} label unmapped — {facet.label!r}")
                continue
            chosen = vocab.entries.get(code)
            if chosen is None or chosen.status != "validated":
                all_validated = False
            update_facets[facet_name] = facet.model_copy(update={"code": code})
            coded_any = True
            fields_coded += 1

        # Tier-2 (2a) validate-only controlled fields (effect/comparator_type/level).
        vreasons = validate_controlled_fields(claim)
        if vreasons:
            controlled_flagged += 1
            reasons += vreasons

        # Tier-2 (2b) list coding: confounders + data_source_name -> claim.codes.
        codes = dict(claim.codes)
        if claim.rwe is not None:
            if claim.rwe.data_source_name:
                code, kind = _resolve_code(claim.rwe.data_source_name, "data_sources",
                                           list_vocabs["data_sources"], normalizer)
                if kind == "proposed":
                    proposed_new += 1
                if code:
                    codes["rwe.data_source_name"] = code; codes_assigned += 1
                elif kind == "unreachable":
                    reasons.append("normalize: data_source uncoded (normalizer unreachable)")
                else:
                    reasons.append(f"normalize: data_source unmapped — {claim.rwe.data_source_name!r}")
            for conf in claim.rwe.confounders:
                if not conf:
                    continue
                code, kind = _resolve_code(conf, "confounders",
                                           list_vocabs["confounders"], normalizer)
                if kind == "proposed":
                    proposed_new += 1
                if code:
                    codes[f"rwe.confounders/{conf}"] = code; codes_assigned += 1
                elif kind == "unreachable":
                    reasons.append("normalize: confounder uncoded (normalizer unreachable)")
                else:
                    reasons.append(f"normalize: confounder unmapped — {conf!r}")

        if coded_any:
            claims_coded += 1
        upd = dict(update_facets)
        upd["code_status"] = "validated" if (coded_any and all_validated) else "provisional"
        if codes != claim.codes:
            upd["codes"] = codes
        # Reconcile flags every run (idempotent): a claim whose only flags were
        # stale normalize reasons gets un-flagged once those clear.
        final_reasons = sorted(set(reasons))
        upd["needs_review"] = bool(final_reasons)
        upd["review_reasons"] = final_reasons
        if final_reasons:
            needs_review += 1
        claim = claim.model_copy(update=upd)
        write_node(claim, cf)

    result = {"claims_coded": claims_coded, "fields_coded": fields_coded,
              "proposed_new": proposed_new, "unmapped": unmapped,
              "codes_assigned": codes_assigned, "controlled_flagged": controlled_flagged,
              "needs_review": needs_review}
    # Duck-typed: a BioPortal-first normalizer exposes grounding counters; surface
    # them without widening the FieldNormalizer Protocol. Omitted for LLM-only runs.
    grounded = getattr(normalizer, "grounded", None)
    if grounded is not None:
        result["bioportal_grounded"] = grounded
    backfilled = getattr(normalizer, "backfilled", None)
    if backfilled is not None:
        result["crosswalk_backfilled"] = backfilled
    return result
