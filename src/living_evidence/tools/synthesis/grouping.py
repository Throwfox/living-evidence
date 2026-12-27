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
# Which rules placed the findings. Change it whenever a change here or in a shipped
# profile can move findings: question groups made with other rules are out of date.
GROUPING_RULES = "2026-12-27.2"
# Question keys, where single drugs are kept apart, of the findings that are not
# about one index drug: those of the class as a whole, and those of several drugs.
DRUG_NOT_SPECIFIED, SEVERAL_DRUGS = "unspecified:index", "several:index"
# Wording that lists more than one thing, as an outcome made of several does.
_LISTS = re.compile(r"\b(or|and|composite|combined|including)\b|[,/;+&]", re.IGNORECASE)
# What follows is not part of the outcome ("cancer, excluding non-melanoma skin cancer").
_LEFT_OUT = re.compile(r"\b(exclud\w*|except\w*|without|other than)\b", re.IGNORECASE)
_NOT_HAVING = re.compile(r"\b(without|no|not|exclud\w*|except\w*|free of|absence of)\b[^.;]*$",
                         re.IGNORECASE)
_DEATH = r"(death|mortality|died)"
# Whichever comes first, the event or death: not death from the event.
_OR_DEATH = re.compile(rf"(\bor|/)\s+((all|any)[- ]cause\s+|overall\s+)?{_DEATH}\b"
                       rf"|^\W*{_DEATH}\s+or\b|progression[- ]free|disease[- ]free|event[- ]free",
                       re.IGNORECASE)
_ANY_CAUSE = re.compile(r"\b(all|any)[- ]cause\b|\boverall (death|mortality|survival)\b"
                        r"|\b(death|mortality|survival)\s+(in|among|following|after)\b",
                        re.IGNORECASE)
_ANOTHER_CANCER = re.compile(r"\b(second|subsequent|new|another|contralateral)\b[^,;]*"
                             r"\b(primary|cancer|malignan)", re.IGNORECASE)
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
    # The one drug the arm is about where single drugs are kept apart. Unlike `specific`
    # it is also set when the arm was coded with its class as well as the drug.
    drug: str | None = None
    # An index arm only, which drug it is about: "single", "several" (named index
    # drugs taken together), "unspecified" (the class) or "with_other" (an index
    # drug together with a drug of another class).
    exposure: str | None = None


@dataclass(frozen=True)
class OutcomeGroup:
    key: str                      # site key | the "any" key | composite key | "concept:<id>"
    label: str
    type: str                     # new | cancer_death | composite | composite_death |
                                  # benign_or_malignant | after_diagnosis:<kind>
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
    # Where the population came from when the finding's own wording names no
    # condition: "eligibility" (the study's text) or "drugs" (what it started).
    population_basis: str | None = None


class Grouper:
    def __init__(self, profile: Profile, vocabulary: Vocabulary):
        self._profile = profile
        self._vocab = vocabulary
        outcomes = profile.outcomes
        self._scope = resolve(vocabulary, outcomes.scope)
        self._near_scope = resolve(vocabulary, outcomes.near_scope)
        self._death = resolve(vocabulary, outcomes.death)
        self._qualifiers = resolve(vocabulary, outcomes.qualifiers)
        self._sites = [(site, resolve(vocabulary, site.any_of)) for site in outcomes.sites]
        self._site_anchor = {anchor: site for site, anchors in self._sites for anchor in anchors}
        self._narrower_anchors = set(resolve(vocabulary, [
            ref for site in outcomes.sites for ref in site.any_of if ref.narrower]))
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

    def _population_from_study(self, facet: CodedFacet, eligibility: str | None
                               ) -> tuple[tuple[str, str], str] | None:
        """(group, basis) for a population whose wording names no condition: the one
        the study's eligibility text names, else the one its drugs stand for."""
        quote = eligibility or ""
        named = [group for group in self._profile.populations if any(
            not _NOT_HAVING.search(quote[:match.start()])
            for pattern in group.named_by for match in re.finditer(pattern, quote, re.IGNORECASE))]
        if len(named) == 1:
            return (named[0].key, named[0].label), "eligibility"
        rule = self._profile.population_from_drugs
        text = f"{facet.label}\n{quote}"
        if (not named and rule is not None and re.search(rule.starting, text, re.IGNORECASE)
                and re.search(rule.drugs, text, re.IGNORECASE)):
            group = next(g for g in self._profile.populations if g.key == rule.group)
            return (group.key, group.label), "drugs"
        return None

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
        decided_non_use = facet.concept_type == "non_use" and facet.source == "person"
        if not facet.concept_ids and not decided_non_use:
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
            named = {s.lower(): s for s in singles if s}
            # One named drug makes the arm a single-drug arm; several of one class is the class.
            specific = singles[0] if len(singles) == 1 else None
            # "Semaglutide (a GLP-1 RA)" is coded with its class as well, and is that drug;
            # "GLP-1 RAs (mostly liraglutide)" is coded as a class, and is not.
            one = len(named) == 1 and (None not in singles or facet.concept_type == "drug")
            drug = next(iter(named.values())) if one else None
            return Arm(key, label, kind, key in self._index, specific, specific, drug,
                       self._exposure(classes, bool(drug)))
        keys = sorted(classes)
        return Arm("+".join(keys), " + ".join(classes[k][0] for k in keys), "combination",
                   any(k in self._index for k in keys), exposure=self._exposure(classes, False))

    def _exposure(self, classes: dict, one_drug: bool) -> str | None:
        """Which drug an arm made of these classes is about; None when it has no index drug."""
        if not any(key in self._index for key in classes):
            return None
        if any(key not in self._index for key in classes):
            return "with_other"
        own = [key for key, (_, kind, _) in classes.items() if kind == "own_class"]
        if one_drug or (own and len(classes) == 1):
            return "single"
        named = {*own, *(s.lower() for _, _, singles in classes.values() for s in singles if s)}
        return "several" if len(named) > 1 else "unspecified"

    # --- outcome ---------------------------------------------------------------------

    def _site(self, concept_id: int) -> tuple[str, str, int | None, str | None]:
        """(group key, label, specific concept, its name) for an in-scope concept."""
        concept = self._vocab.concept(concept_id)
        name = concept.name if concept else str(concept_id)
        anchor = nearest(self._vocab, concept_id, list(self._site_anchor))
        if anchor is not None:
            site = self._site_anchor[anchor]
            narrower = concept_id != anchor or anchor in self._narrower_anchors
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

    def _composite(self, facet: CodedFacet):
        """The profile's composite the outcome is, by the profile as it is now: the
        codes may have been made with an earlier version of its patterns."""
        label = facet.label or ""
        coded = self._composites.get(facet.composite or "")
        if coded is not None and not coded.ruled_out_by(label):
            return coded
        return next((c for c in self._composites.values() if c.named_in(label)), None)

    def _beside(self, facet: CodedFacet) -> str | None:
        """What an outcome with an in-scope part counts besides it: "other" (another
        disease or a procedure), "near" (benign tumours) or None."""
        outcomes = self._profile.outcomes
        label = _LEFT_OUT.split(facet.label or "")[0]
        lists = bool(_LISTS.search(label))
        # "Hepatocellular carcinoma in cirrhosis" is one outcome; "Serious liver
        # events", coded as cirrhosis and carcinoma, is several.
        several = lists or not re.search(outcomes.scope_pattern, label, re.IGNORECASE)
        rest = [c for c in facet.concept_ids if not any(
            is_under(self._vocab, c, anchors)
            for anchors in (self._scope, self._death, self._qualifiers))]
        near = [c for c in rest if is_under(self._vocab, c, self._near_scope)]
        if several and len(rest) > len(near):
            return "other"
        if lists and re.search(outcomes.beside_scope_pattern, label, re.IGNORECASE):
            return "other"
        if (several and near) or (lists and re.search(outcomes.near_scope_pattern, label,
                                                      re.IGNORECASE)):
            return "near" if outcomes.near_combined_label else "other"
        return None

    def _combined(self, in_scope: list[int], beside: str, kind: str) -> OutcomeGroup:
        """The group of an outcome that is more than the in-scope part it includes."""
        key, label, _, _ = self._site_of(in_scope)
        outcomes = self._profile.outcomes
        site = label[:1].lower() + label[1:]
        if beside == "near":
            return OutcomeGroup(f"benign_or_malignant:{key}",
                                outcomes.near_combined_label.format(site=site),
                                kind if kind.startswith("after_") else "benign_or_malignant")
        return OutcomeGroup(f"composite:{key}", outcomes.composite_label.format(site=site), kind)

    def _followed_for(self, facet: CodedFacet, cohort_cancers: list[int]) -> bool:
        """True when the cohort is coded with the very cancer it was followed for: a
        "no history of" it, or a case-control study's cases. Such a cohort does not
        have the cancer at the start."""
        label = facet.label or ""
        in_scope = [c for c in facet.concept_ids if is_under(self._vocab, c, self._scope)]
        if (not cohort_cancers or not in_scope or self._recurrence.search(label)
                or _ANOTHER_CANCER.search(label)
                or any(is_under(self._vocab, c, self._death) for c in facet.concept_ids)):
            return False
        return {self._site(c)[0] for c in cohort_cancers} == {self._site(c)[0] for c in in_scope}

    def _outcome(self, facet: CodedFacet, cohort_cancers: list[int]) -> OutcomeGroup | str:
        """The outcome group, or the name of the bin the finding belongs in."""
        if facet.negative_control:
            return "negative_control"
        composite = self._composite(facet)
        if not facet.concept_ids and composite is None:
            return "not_coded"
        label_text = facet.label or ""
        in_scope = [c for c in facet.concept_ids if is_under(self._vocab, c, self._scope)]
        is_death = any(is_under(self._vocab, c, self._death) for c in facet.concept_ids)
        cancer_death_rule = bool(composite and composite.kind == "cancer_death")
        named_group = composite if composite and composite.kind == "composite" else None
        beside = None if composite else self._beside(facet)
        or_death = is_death and not cancer_death_rule and bool(_OR_DEATH.search(label_text))
        any_cause = is_death and not cancer_death_rule and bool(_ANY_CAUSE.search(label_text))
        cancer_death = cancer_death_rule or (is_death and bool(in_scope) and not any_cause)

        if cohort_cancers and not self._followed_for(facet, cohort_cancers):
            key, label, _, _ = self._site_of(cohort_cancers)
            if is_death and beside == "other":
                return "outside_question"          # a cardiovascular composite, say
            if or_death:
                kind = "progression_or_death"
            elif cancer_death:
                kind = "cancer_death"
            elif is_death:
                kind = "all_cause_death"
            elif self._recurrence.search(label_text):
                kind = "recurrence"
            elif in_scope or (named_group is not None and named_group.in_scope):
                if beside:
                    return self._combined(in_scope, beside, "after_diagnosis:other")
                kind = "other"
            else:
                return "outside_question"
            return OutcomeGroup(key, label, f"after_diagnosis:{kind}")

        if named_group is not None:
            if not named_group.in_scope:
                return "outside_question"
            return OutcomeGroup(named_group.key, named_group.label, "new")
        if in_scope:
            if or_death:
                return self._combined(in_scope, "other", "composite")
            if beside:
                return self._combined(in_scope, beside,
                                      "composite_death" if is_death else "composite")
            key, label, specific, specific_label = self._site_of(in_scope)
            kind = ("new" if not is_death else "cancer_death" if cancer_death
                    else "after_diagnosis:all_cause_death")
            return OutcomeGroup(key, label, kind, specific, specific_label)
        if cancer_death:
            outcomes = self._profile.outcomes
            return OutcomeGroup(outcomes.any_key, outcomes.any_label, "cancer_death")
        if any(is_under(self._vocab, c, self._near_scope) for c in facet.concept_ids):
            return "benign_or_precursor"
        return "outside_question"

    def reading(self, name: str, facet: CodedFacet) -> str:
        """What a term coded this way counts as, in the words of the question groups."""
        if name == "population":
            return self._population(facet)[1]
        if name == "outcome":
            group = self._outcome(facet, [])
            return group.label if isinstance(group, OutcomeGroup) else {
                "benign_or_precursor": "Benign or precursor"}.get(group, "Outside the question")
        return self._arm(facet).label

    # --- the whole finding --------------------------------------------------------------

    def place(self, codes: StandardCodes, eligibility: str | None = None) -> Placement:
        """Where the finding goes. `eligibility` is the study's own text on who was
        included, read only when the population's wording names no condition."""
        cohort_cancers = self._cohort_cancers(codes.population)
        followed_for = self._followed_for(codes.outcome, cohort_cancers)
        population, basis = self._population(codes.population), None
        no_condition = (not codes.population.concept_ids
                        and codes.population.coder_status == "unspecified")
        # A cohort coded with nothing but the cancer it was followed for names none either.
        if no_condition or (followed_for and set(codes.population.concept_ids) == set(cohort_cancers)):
            found = self._population_from_study(codes.population, eligibility)
            if found is not None:
                population, basis = found
        intervention = self._arm(codes.intervention)
        comparator = self._arm(codes.comparator)
        outcome = self._outcome(codes.outcome, cohort_cancers)
        shown = dict(population=population, intervention=intervention, comparator=comparator,
                     population_basis=basis)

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
