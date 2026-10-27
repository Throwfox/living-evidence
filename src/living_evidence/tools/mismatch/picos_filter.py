"""Filter CanonicalQuestions directly against user-picked PICOS criteria, as
an alternative to mismatch's distance/clustering (Phase 5b). Facets are coded
values (a Claim's Facet.code, mirrored as a plain code string on QuestionKey)
rather than free text, so the "selectable list" this is built for is drawn
from codes/labels that actually exist in the store today -- not typed text
matched fuzzily against a controlled vocabulary.
"""
from __future__ import annotations

from pathlib import Path

from living_evidence.tools.claims.curation import active_claim_paths
from living_evidence.tools.schema.mdio import read_node
from living_evidence.tools.schema.models import CanonicalQuestion, Claim

PICO_FACETS = ("population", "intervention", "comparator", "outcome")


def _claim_label_lookup(store_dir: str | Path, claim_nodes=None) -> dict[str, dict[str, str]]:
    """{facet: {code: label}} built from every claim's own Facet objects --
    the only place a human-readable label lives for a given code, since
    QuestionKey only carries the bare code."""
    lookup: dict[str, dict[str, str]] = {f: {} for f in PICO_FACETS}
    claims = claim_nodes
    if claims is None:
        claims = []
        for f in active_claim_paths(store_dir):
            try:
                claims.append(read_node(f))
            except (ValueError, OSError):
                continue
    for claim in claims:
        if not isinstance(claim, Claim):
            continue
        for facet_name in PICO_FACETS:
            facet = getattr(claim, facet_name, None)
            if facet is not None and facet.code and facet.label:
                lookup[facet_name].setdefault(facet.code, facet.label)
    return lookup


def _questions(store_dir: str | Path) -> list[CanonicalQuestion]:
    q_dir = Path(store_dir) / "canonical_question"
    if not q_dir.is_dir():
        return []
    out = []
    for f in sorted(q_dir.glob("q_*.json")):
        try:
            question = read_node(f)
        except (ValueError, OSError):
            continue
        if isinstance(question, CanonicalQuestion):
            out.append(question)
    return out


def available_picos_values(store_dir: str | Path, *, claim_nodes=None) -> dict[str, list[dict[str, str]]]:
    """Distinct {code, label} options per PICO facet, from every
    CanonicalQuestion currently in the store -- the checklist source for the
    filter UI. A facet with no coded questions yet returns an empty list."""
    labels = _claim_label_lookup(store_dir, claim_nodes=claim_nodes)
    seen: dict[str, set[str]] = {f: set() for f in PICO_FACETS}
    for question in _questions(store_dir):
        for facet_name in PICO_FACETS:
            code = getattr(question.key, facet_name, None)
            if code:
                seen[facet_name].add(code)
    return {
        facet: sorted(({"code": code, "label": labels[facet].get(code, code)}
                       for code in codes), key=lambda o: o["label"])
        for facet, codes in seen.items()
    }


def filter_by_picos(store_dir: str | Path, criteria: dict[str, list[str]]) -> dict:
    """Return CanonicalQuestions matching every PICO component that has a
    non-empty selection -- AND across components, OR within one component's
    checked codes. A component with no codes selected imposes no constraint
    on that axis (matches everything for that facet)."""
    active = {f: set(v) for f, v in criteria.items() if v}
    matches = []
    for question in _questions(store_dir):
        ok = True
        for facet_name, wanted in active.items():
            if getattr(question.key, facet_name, None) not in wanted:
                ok = False
                break
        if ok:
            matches.append({
                "question_id": question.question_id, "label": question.label,
                "key": question.key.model_dump(mode="json"), "status": question.status,
                "n_claims": len(question.answered_by), "claim_ids": list(question.answered_by),
            })
    return {"criteria": {f: sorted(v) for f, v in active.items()}, "questions": matches,
           "total_questions": len(matches)}
