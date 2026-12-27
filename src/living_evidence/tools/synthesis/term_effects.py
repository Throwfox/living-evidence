"""What deciding a term without a code would change: the questions with findings from
other studies that its own study would join. Reads the saved question groups and codes;
changes nothing."""
from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path

from living_evidence.tools.claims.curation import active_claim_paths
from living_evidence.tools.file_memory import shared_node
from living_evidence.tools.review.terms import (
    concept_kind, decided_facet, read_term_decisions, with_term_decisions)
from living_evidence.tools.synthesis.codes import read_codes
from living_evidence.tools.synthesis.grouping import Grouper
from living_evidence.tools.synthesis.measures import RATIO_FAMILIES, measure_family


class TermEffects:
    def __init__(self, store_dir, profile, vocabulary, questions: list[dict] | None = None):
        store = Path(store_dir)
        self._vocabulary, self._grouper = vocabulary, Grouper(profile, vocabulary)
        if questions is None:
            try:
                questions = json.loads((store / "synthesis" / "synthesis.json").read_text(
                    encoding="utf-8"))["questions"]
            except (OSError, ValueError, KeyError):
                questions = []
        self._questions = {}
        for question in questions:
            k = question["key"]
            self._questions[(k["population"], k["index_class"], k["comparator_class"], k["outcome"],
                             k["outcome_type"])] = (question["label"], {s["study_id"] for s in question["studies"]})
        decisions, self._open = read_term_decisions(store), defaultdict(list)
        for path in active_claim_paths(store):
            claim = shared_node(path)
            if claim.finding is None or claim.finding.value is None or (
                    measure_family(claim.finding.effect) not in RATIO_FAMILIES):
                continue
            codes = with_term_decisions(read_codes(store, claim.claim_id), decisions)
            if codes is None:
                continue
            without = [name for name in ("population", "intervention", "comparator", "outcome")
                       if (facet := getattr(codes, name)) is not None and facet.status != "coded"
                       and facet.source != "person"]
            for name in without:
                self._open[name, getattr(codes, name).label].append((codes, claim.population.quote, len(without)))

    def could_matter(self, name: str, label: str) -> bool:
        """False when no reading of the term could put a finding in a question: it is not
        an open term of a ratio, or another term of each finding has no code either.
        (A population is never in the way: findings without one form questions too.)"""
        return any(others == 1 or all(
            getattr(codes, n) is None or getattr(codes, n).status == "coded" or n in (name, "population")
            for n in ("population", "intervention", "comparator", "outcome"))
            for codes, _, others in self._open.get((name, label), ()))

    def studies(self, name: str, label: str) -> list[str]:
        return sorted({codes.study_id for codes, _, _ in self._open.get((name, label), ())})

    def of(self, name: str, label: str, means: str, concept_ids) -> dict:
        """What the term would count as, read this way, and the questions its study joins."""
        concepts = [c for c in map(self._vocabulary.concept, concept_ids) if c is not None]
        facet = decided_facet(label, means, concept_kind(name, concepts) if concepts else means,
                              [c.concept_id for c in concepts])
        joins = {}
        for codes, eligibility, _ in self._open.get((name, label), ()):
            placed = self._grouper.place(codes.model_copy(update={name: facet}), eligibility)
            found = self._questions.get(placed.question) if placed.question else None
            if found is not None and found[1] - {codes.study_id} and codes.study_id not in found[1]:
                joins[found[0]] = True
        return {"reading": self._grouper.reading(name, facet), "joins": list(joins)}
