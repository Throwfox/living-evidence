"""The saved results of Standardize terms and Classify estimates, arranged for a person
to read. Reads the project only; what each model answered is looked up separately
(agent/saved_answers.py)."""
from __future__ import annotations

from collections import Counter
from pathlib import Path
from typing import Any

from living_evidence.tools.claims.curation import active_claim_paths
from living_evidence.tools.review.terms import read_term_decisions, with_term_decisions
from living_evidence.tools.schema.mdio import read_node
from living_evidence.tools.synthesis.codes import read_codes
from living_evidence.tools.synthesis.labels import read_label
from living_evidence.tools.synthesis.measures import is_unadjusted

FACETS = ("population", "intervention", "comparator", "outcome")
HOW_TEXT = {
    "models": "decided by the models",
    "rule": "decided by a rule of the question groups",
    "context": "taken from the other arm: a non-use arm that names no drug",
    "study": "names no condition, so the study's usual population was used",
    "none_fits": "no standard term fits",
    "unspecified": "names no condition, drug or outcome to look up",
    "disagreed": "the two models read it as different kinds of arm",
    "failed": "the models gave no usable answer",
    "person": "decided by a person",
    "left_out": "left without a code by a person",
}


def _claims(store: Path) -> list:
    return [read_node(path) for path in active_claim_paths(store)]


def _how(facet) -> str:
    if facet.status != "coded":
        if facet.source == "person":
            return "left_out"
        return facet.coder_status if facet.coder_status in HOW_TEXT else "failed"
    return facet.source if facet.source in HOW_TEXT else "models"


def term_results(store_dir, claims: list | None = None) -> dict[str, Any]:
    """One row per distinct term of the findings in use, the uncoded first, then the
    most used."""
    store = Path(store_dir)
    rows: dict[tuple, dict] = {}
    decisions = read_term_decisions(store)
    without = 0
    for claim in _claims(store) if claims is None else claims:
        codes = with_term_decisions(read_codes(store, claim.claim_id), decisions)
        if codes is None:
            without += 1
            continue
        for name in FACETS:
            facet = getattr(codes, name)
            if facet is None or not facet.label.strip():
                continue
            key = (name, facet.label, facet.status, facet.source, tuple(facet.concept_ids))
            if key not in rows:
                how = _how(facet)
                rows[key] = {"facet": name, "label": facet.label, "coded": facet.status == "coded",
                             "concept_ids": facet.concept_ids, "concept_type": facet.concept_type,
                             "composite": facet.composite, "negated": facet.negated, "how": how,
                             "how_text": HOW_TEXT[how], "needs_look": facet.status != "coded" and facet.source != "person",
                             "models": codes.coder, "findings": 0, "studies": set()}
            rows[key]["findings"] += 1
            rows[key]["studies"].add(claim.study_id)
    terms = [{**row, "studies": len(row["studies"])} for row in rows.values()]
    terms.sort(key=lambda r: (not r["needs_look"], -r["findings"], r["facet"], r["label"]))
    return {"terms": terms, "without_codes": without, "counts": {
        "all": len(terms), "coded": sum(r["coded"] for r in terms),
        "uncoded": sum(not r["coded"] for r in terms), "rule": sum(r["how"] == "rule" for r in terms),
        "disagreed": sum(r["how"] == "disagreed" for r in terms),
        "look": sum(r["needs_look"] for r in terms)}}


DIRECTION_TEXT = {"as_listed": "treatment versus comparator, as listed",
                  "reversed": "the other way round", "unclear": "unclear"}
AGREEMENT_TEXT = {"agreed": "both models agreed", "judged": "the models differed; a third decided",
                  "single": "only one model answered", "unresolved": "the models differed and nothing settled it"}


def estimate_results(store_dir, claims: list | None = None) -> dict[str, Any]:
    """One row per finding in use that has a number, those that need a look first."""
    from living_evidence.tools.extract.results import study_identities
    from living_evidence.tools.fidelity.results import finding_text
    from living_evidence.tools.synthesis.label_run import label_is_current
    store = Path(store_dir)
    studies = study_identities(store)
    rows, in_words = [], 0
    for claim in _claims(store) if claims is None else claims:
        if claim.finding is None or claim.finding.value is None:
            in_words += 1
            continue
        label = read_label(store, claim.claim_id)
        look = []
        if label is None or not label_is_current(label, claim):
            look.append("not classified yet" if label is None else "the finding changed since")
        else:
            look += ["analysis type unclear"] * (label.analysis_type == "unclear")
            look += ["direction unclear"] * (label.orientation == "unclear")
            look += [AGREEMENT_TEXT[label.source.agreement]] * (label.source.agreement in ("single", "unresolved"))
        source = label.source if label else None
        rows.append({
            **studies.get(claim.study_id, {"study_id": claim.study_id, "title": claim.study_id,
                                          "year": None, "pmid": None, "doi": None}),
            "claim_id": claim.claim_id, "result": finding_text(claim.finding), "quote": claim.finding.quote,
            "outcome": claim.outcome.label, "population": claim.population.label,
            "intervention": claim.intervention.label,
            "comparator": claim.comparator.label if claim.comparator else None,
            "analysis_type": label.analysis_type if label else None,
            "adjustment": (None if label is None else "unadjusted" if is_unadjusted(claim.finding.effect)
                           else label.adjustment.replace("_", " ")),
            "direction": DIRECTION_TEXT[label.orientation] if label else None,
            "authors_primary": label.author_primary if label else None,
            "in_abstract": label.in_abstract if label else None,
            "agreement": source.agreement if source else None,
            "agreement_text": AGREEMENT_TEXT.get(source.agreement, "") if source else "",
            "models": ({"model_a": source.models[0], "model_b": source.models[1], "judge_model": source.judge or ""}
                       if source and len(source.models) == 2 else None),
            "needs_look": look})
    rows.sort(key=lambda r: (not r["needs_look"], r["study_id"], r["claim_id"]))
    types = Counter(r["analysis_type"] for r in rows)
    return {"estimates": rows, "in_words": in_words, "counts": {
        "all": len(rows), "look": sum(bool(r["needs_look"]) for r in rows),
        **{name: types[name] for name in ("main", "sensitivity", "subgroup", "unclear")},
        "judged": sum(r["agreement"] == "judged" for r in rows)}}
