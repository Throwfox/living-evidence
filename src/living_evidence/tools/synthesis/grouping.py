"""Placing a coded finding into a question, or into a bin that forms none.

A question is population group x index-drug class x comparator class x outcome
group (with the outcome's type). Membership comes from the vocabulary
hierarchy and the project's grouping profile, never from validation status.
The question is always written index drug versus comparator, whichever way
round the claim listed its arms.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from living_evidence.tools.synthesis.codes import CodedFacet, StandardCodes
from living_evidence.tools.synthesis.profile import Profile, resolve
from living_evidence.tools.synthesis.vocabulary import Vocabulary, is_under, nearest

BINS = ("outside_question", "benign_or_precursor", "within_class", "negative_control",
        "no_comparator", "not_coded")
# Length of an ATC code at each level: A / A10 / A10B / A10BJ / A10BJ06.
_ATC_CODE_WIDTH = {1: 1, 2: 3, 3: 4, 4: 5, 5: 7}


@dataclass(frozen=True)
class Arm:
    key: str                      # class key: an ATC code, an own-class key, "A+B", or a fixed key
    label: str
    kind: str                     # drug_class | own_class | combination | non_use |
                                  # placebo_usual_care | procedure | other | not_coded
    is_index: bool = False
    specific: str | None = None   # a single drug within the class, when the arm is one
    specific_label: str | None = None


@dataclass(frozen=True)
class OutcomeGroup:
    key: str                      # site key | the "any" key | composite key | "concept:<id>"
    label: str
    type: str                     # new | cancer_death | after_diagnosis:<kind>
    specific: int | None = None   # the coded concept, when narrower than the group
    specific_label: str | None = None


@dataclass(frozen=True)
class Placement:
    bin: str | None                                # None when the finding is in a question
    question: tuple[str, str, str, str, str] | None = None
    population: tuple[str, str] | None = None      # (key, label)
    intervention: Arm | None = None                # as the claim listed it
    comparator: Arm | None = None
    outcome: OutcomeGroup | None = None
    index_is_comparator: bool = False              # the claim lists the index drug second
    at_question_level: bool = True                 # no narrower than the question on any axis
    single_drug: bool = False                      # narrower because an arm is a single drug


class Grouper:
    def __init__(self, profile: Profile, vocabulary: Vocabulary):
        self._profile = profile
        self._vocab = vocabulary
        outcomes = profile.outcomes
        self._scope = resolve(vocabulary, outcomes.scope)
        self._near_scope = resolve(vocabulary, outcomes.near_scope)
        self._death = resolve(vocabulary, outcomes.death)
        self._sites = [(site, resolve(vocabulary, site.any_of)) for site in outcomes.sites]
        self._site_anchor = {anchor: site for site, anchors in self._sites for anchor in anchors}
        self._populations = [(g, resolve(vocabulary, g.any_of)) for g in profile.populations]
        self._procedures = [(g, resolve(vocabulary, g.any_of))
                            for g in profile.non_drug_comparators if g.any_of]
        self._fixed = {g.key: g for g in profile.non_drug_comparators}
        self._own_class = {}
        for drug in profile.drugs.own_class:
            concept = vocabulary.by_code(drug.ingredient.vocabulary, drug.ingredient.code)
            if concept is not None:
                self._own_class[concept.concept_id] = drug
        self._composites = {c.key: c for c in outcomes.composites}
        self._recurrence = re.compile(outcomes.recurrence_pattern, re.IGNORECASE)
        self._index = set(profile.index.classes)

    # --- population ---------------------------------------------------------------

    def _population(self, facet: CodedFacet) -> tuple[str, str]:
        if not facet.concept_ids:
            return "not_coded", "Not coded"
        if not facet.negated:
            for group, anchors in self._populations:
                if any(is_under(self._vocab, cid, anchors) for cid in facet.concept_ids):
                    return group.key, group.label
        other = self._profile.population_other
        return other.key, other.label

    def _cohort_cancers(self, facet: CodedFacet) -> list[int]:
        """In-scope conditions the cohort has (a cohort of people with cancer)."""
        if facet.negated:
            return []
        return [cid for cid in facet.concept_ids if is_under(self._vocab, cid, self._scope)]

    # --- arms -----------------------------------------------------------------------

    def _class_label(self, code: str) -> str:
        """The profile's plain name for a class, else the vocabulary's own."""
        if code in self._profile.drugs.labels:
            return self._profile.drugs.labels[code]
        named = self._vocab.by_code("ATC", code)
        return named.name if named else code

    def _drug_class(self, concept_id: int) -> tuple[str, str, str, str | None]:
        """(class key, class label, kind, single-drug name or None) for one drug concept.

        A drug is classed by its own ATC code. In the vocabulary an ingredient also
        sits under every combination product that contains it (semaglutide under an
        insulin combination), so its ancestors alone would put it in the wrong class.
        """
        concept = self._vocab.concept(concept_id)
        if concept is None:
            other = self._profile.comparator_other
            return other.key, other.label, "other", None
        own = self._own_class.get(concept_id) or next(
            (d for d in self._profile.drugs.own_class
             if concept.vocabulary == "ATC" and concept.code in d.atc_codes), None)
        if own is not None:
            return own.key, own.label, "own_class", None

        atc = [c for c in (self._vocab.concept(a) for a in self._vocab.ancestors(concept_id))
               if c and c.vocabulary == "ATC"]
        is_fifth = concept.vocabulary == "ATC" and concept.concept_class == "ATC 5th"
        is_single_drug = concept.vocabulary != "ATC" or is_fifth
        drug_name = concept.name.split(";")[0].strip()
        single = drug_name if is_single_drug else None

        width = _ATC_CODE_WIDTH[self._profile.drugs.atc_level]
        if is_fifth:
            codes = {concept.code[:width]}
        elif concept.vocabulary != "ATC":
            # The 5th-level codes named after this drug alone, not combinations.
            own_codes = [c.code for c in atc if c.concept_class == "ATC 5th"
                         and c.name.split(";")[0].strip().lower() == drug_name.lower()]
            codes = {code[:width] for code in own_codes} or {
                c.code for c in atc if len(c.code) == width}
        else:
            codes = {c.code for c in atc if len(c.code) == width}
        if codes:
            preferred = [code for prefix in self._profile.drugs.prefer_prefixes
                         for code in sorted(codes) if code.startswith(prefix)]
            code = (preferred or sorted(codes))[0]
            code = next((c for c in self._profile.drugs.collapse if code.startswith(c)), code)
            return code, self._class_label(code), "drug_class", single
        if concept.vocabulary == "ATC":
            # A class broader than the profile's level, as coded.
            code = next((c for c in self._profile.drugs.collapse if concept.code.startswith(c)),
                        concept.code)
            return code, self._class_label(code), "drug_class", None
        other = self._profile.comparator_other
        return other.key, other.label, "other", None

    def _arm(self, facet: CodedFacet | None) -> Arm | None:
        if facet is None:
            return None
        if facet.concept_type in ("placebo", "usual_care"):
            group = self._fixed["placebo_usual_care"]
            return Arm(group.key, group.label, "placebo_usual_care")
        if not facet.concept_ids:
            return Arm("not_coded", "Not coded", "not_coded")
        if facet.negated or facet.concept_type == "non_use":
            group = self._fixed["non_use"]
            return Arm(group.key, group.label, "non_use")
        for group, anchors in self._procedures:
            if any(is_under(self._vocab, cid, anchors) for cid in facet.concept_ids):
                return Arm(group.key, group.label, "procedure")
        if facet.concept_type == "procedure":
            other = self._profile.comparator_other
            return Arm(other.key, other.label, "other")
        classes = {}
        for cid in facet.concept_ids:
            key, label, kind, single = self._drug_class(cid)
            classes.setdefault(key, (label, kind, []))[2].append(single)
        if len(classes) == 1:
            (key, (label, kind, singles)), = classes.items()
            named = [s for s in singles if s]
            # One named drug makes the arm a single-drug arm; several of one class is the class.
            specific = named[0] if len(singles) == 1 and named else None
            return Arm(key, label, kind, key in self._index, specific, specific)
        keys = sorted(classes)
        return Arm("+".join(keys), " + ".join(classes[k][0] for k in keys), "combination",
                   any(k in self._index for k in keys))

    # --- outcome ---------------------------------------------------------------------

    def _site(self, concept_id: int) -> tuple[str, str, int | None, str | None]:
        """(group key, label, specific concept, its name) for an in-scope concept."""
        concept = self._vocab.concept(concept_id)
        name = concept.name if concept else str(concept_id)
        anchor = nearest(self._vocab, concept_id, list(self._site_anchor))
        if anchor is not None:
            site = self._site_anchor[anchor]
            narrower = concept_id != anchor
            return site.key, site.label, (concept_id if narrower else None), (name if narrower else None)
        if concept_id in self._scope:
            return self._profile.outcomes.any_key, self._profile.outcomes.any_label, None, None
        return f"concept:{concept_id}", name, None, None

    def _site_of(self, concept_ids: list[int]) -> tuple[str, str, int | None, str | None]:
        """The site of an outcome that names one or more in-scope concepts. Several
        concepts at one site give that site; at different sites, the nearest site
        that covers them all; with none, the profile's "any" group."""
        sites = [self._site(c) for c in concept_ids]
        if len({site[0] for site in sites}) == 1:
            key, label, specific, name = sites[0]
            return (key, label, specific, name) if len(concept_ids) == 1 else (key, label, None, None)
        covering = []
        for order, (anchor, site) in enumerate(self._site_anchor.items()):
            above = [self._vocab.ancestors(c) for c in concept_ids]
            if all(anchor in a for a in above):
                covering.append((max(a[anchor] for a in above), order, site))
        if covering:
            site = min(covering)[2]
            return site.key, site.label, None, None
        # Several named sites are not the same outcome as "any": their own group.
        outcomes = self._profile.outcomes
        return outcomes.combined_key, outcomes.combined_label, None, None

    def _outcome(self, facet: CodedFacet, cohort_cancers: list[int]) -> OutcomeGroup | str:
        """The outcome group, or the name of the bin the finding belongs in."""
        if facet.negative_control:
            return "negative_control"
        composite = self._composites.get(facet.composite or "")
        in_scope = [c for c in facet.concept_ids if is_under(self._vocab, c, self._scope)]
        is_death = any(is_under(self._vocab, c, self._death) for c in facet.concept_ids)
        cancer_death = bool(composite and composite.kind == "cancer_death") or (is_death and bool(in_scope))
        if not facet.concept_ids and composite is None:
            return "not_coded"

        if cohort_cancers:
            key, label, _, _ = self._site_of(cohort_cancers)
            if cancer_death:
                kind = "cancer_death"
            elif is_death:
                kind = "all_cause_death"
            elif self._recurrence.search(facet.label or ""):
                kind = "recurrence"
            elif in_scope or (composite is not None and composite.in_scope):
                kind = "other"
            else:
                return "outside_question"
            return OutcomeGroup(key, label, f"after_diagnosis:{kind}")

        if composite is not None and composite.kind == "composite":
            if not composite.in_scope:
                return "outside_question"
            return OutcomeGroup(composite.key, composite.label, "new")
        if in_scope:
            key, label, specific, specific_label = self._site_of(in_scope)
            return OutcomeGroup(key, label, "cancer_death" if cancer_death else "new",
                                specific, specific_label)
        if cancer_death:
            outcomes = self._profile.outcomes
            return OutcomeGroup(outcomes.any_key, outcomes.any_label, "cancer_death")
        if any(is_under(self._vocab, c, self._near_scope) for c in facet.concept_ids):
            return "benign_or_precursor"
        return "outside_question"

    # --- the whole finding --------------------------------------------------------------

    def place(self, codes: StandardCodes) -> Placement:
        population = self._population(codes.population)
        intervention = self._arm(codes.intervention)
        comparator = self._arm(codes.comparator)
        outcome = self._outcome(codes.outcome, self._cohort_cancers(codes.population))
        shown = dict(population=population, intervention=intervention, comparator=comparator)

        if outcome == "negative_control":
            return Placement("negative_control", **shown)
        if outcome == "not_coded" or intervention is None or intervention.kind == "not_coded":
            return Placement("not_coded", **shown)
        if isinstance(outcome, str):
            return Placement(outcome, **shown)
        shown["outcome"] = outcome
        if comparator is None:
            return Placement("no_comparator", **shown)
        if comparator.kind == "not_coded":
            return Placement("not_coded", **shown)
        if intervention.is_index and comparator.is_index:
            return Placement("within_class", **shown)
        if not intervention.is_index and not comparator.is_index:
            return Placement("outside_question", **shown)

        index, other = (intervention, comparator) if intervention.is_index else (comparator, intervention)
        single_drug = bool(index.specific or other.specific)
        return Placement(
            None, question=(population[0], index.key, other.key, outcome.key, outcome.type),
            index_is_comparator=comparator.is_index,
            at_question_level=not single_drug and outcome.specific is None,
            single_drug=single_drug, **shown)
