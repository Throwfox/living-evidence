"""Grouping profiles: the lists that turn coded findings into questions.

A profile says, for one kind of project, what the population groups are, how
drugs are grouped into classes, which non-drug comparators exist, which
outcomes are in scope and how they are grouped, and which drug the estimates
are expressed for. It is data, not code: one profile ships for diabetes and
obesity drugs and cancer, and a project can name another file.

Concepts are referred to by vocabulary and code, which are stable across
vocabulary releases, and are resolved against the vocabulary when used.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from pydantic import BaseModel, Field

from living_evidence.tools.synthesis.vocabulary import Vocabulary

_SHIPPED = Path(__file__).resolve().parent / "profiles"


class ConceptRef(BaseModel):
    vocabulary: str
    code: str
    name: str = ""            # for readers of the file; the code is what counts
    narrower: bool = False    # a site's anchor that is only a part of the site


class Group(BaseModel):
    key: str
    label: str
    any_of: list[ConceptRef] = Field(default_factory=list)
    # How a study's eligibility text names the group (patterns), used only for a
    # population whose own wording names no condition.
    named_by: list[str] = Field(default_factory=list)


class PopulationFromDrugs(BaseModel):
    """The population a study has when its eligibility is starting certain drugs and
    it names no condition: both patterns must be in the eligibility text."""
    group: str
    starting: str                 # starting a drug: new users, initiated, ...
    drugs: str                    # drugs that are used for that condition only


class OwnClassDrug(BaseModel):
    """A single drug that is its own class instead of taking its ATC class."""
    key: str
    label: str
    ingredient: ConceptRef
    atc_codes: list[str] = Field(default_factory=list)   # the drug's own ATC codes


class DrugRollup(BaseModel):
    """A named union of classes a reader can switch to."""
    key: str
    label: str
    members: list[str]


class Drugs(BaseModel):
    atc_level: int = 4
    # ATC classes above that level whose members form one class (insulins at A10A).
    collapse: list[str] = Field(default_factory=list)
    own_class: list[OwnClassDrug] = Field(default_factory=list)
    rollups: list[DrugRollup] = Field(default_factory=list)
    # When a drug has ATC codes in several groups, the group to use (code prefixes).
    prefer_prefixes: list[str] = Field(default_factory=list)
    # Plain names for classes, by key; others keep the vocabulary's own name.
    labels: dict[str, str] = Field(default_factory=dict)


class Composite(BaseModel):
    """A named outcome that groups several, such as obesity-associated cancers.
    Studies define it differently, so each study's own definition is kept."""
    key: str
    label: str
    patterns: list[str]
    not_patterns: list[str] = Field(default_factory=list)
    in_scope: bool = True
    kind: str = "composite"       # composite | cancer_death
    definition: str = ""
    per_study: dict[str, str] = Field(default_factory=dict)   # PMID -> the study's definition
    reviewed: bool = False        # the notes have not had clinical sign-off


    def named_in(self, label: str) -> bool:
        return (any(re.search(p, label, re.IGNORECASE) for p in self.patterns)
                and not self.ruled_out_by(label))

    def ruled_out_by(self, label: str) -> bool:
        return any(re.search(p, label, re.IGNORECASE) for p in self.not_patterns)


class Outcomes(BaseModel):
    scope: list[ConceptRef]                       # in the question
    near_scope: list[ConceptRef] = Field(default_factory=list)   # own bin (benign, precursor)
    any_key: str = "any"
    any_label: str = "Any"
    death: list[ConceptRef] = Field(default_factory=list)
    sites: list[Group] = Field(default_factory=list)
    composites: list[Composite] = Field(default_factory=list)
    negative_control_pattern: str = r"negative[- ]control"
    recurrence_pattern: str = r"recurr|relaps|progress|metasta"
    # Wording for the outcome types and for the near-scope bin, where a topic
    # needs its own (the defaults are written for cancer).
    type_labels: dict[str, str] = Field(default_factory=dict)
    near_scope_label: str | None = None
    # An outcome naming several sites that no listed site covers.
    combined_key: str = "combined"
    combined_label: str = "Other combined outcomes"
    # An outcome that counts something outside the scope as well (cirrhosis or liver
    # cancer) is its own question. {site} is the in-scope part it includes.
    composite_label: str = "Composite outcome including {site}"
    # Benign and malignant together. None: treated as any other composite.
    near_combined_label: str | None = None
    # Wording that names the scope (cancer, carcinoma), and wording that names
    # something else, for an outcome whose codes left that part out.
    scope_pattern: str = r"$^"
    beside_scope_pattern: str = r"$^"
    near_scope_pattern: str = r"$^"
    # Concepts that change nothing about what is counted: carcinoma in situ in a
    # cancer outcome, where it was recorded, how long people lived.
    qualifiers: list[ConceptRef] = Field(default_factory=list)


class Index(BaseModel):
    """The drug the estimates are expressed for: index versus comparator."""
    label: str
    classes: list[str]            # class keys: ATC codes and own-class keys


class Profile(BaseModel):
    name: str
    title: str = ""
    index: Index
    populations: list[Group]                      # first match wins
    population_other: Group
    population_from_drugs: PopulationFromDrugs | None = None
    drugs: Drugs
    non_drug_comparators: list[Group]
    comparator_other: Group
    outcomes: Outcomes

    def unresolved(self, vocabulary: Vocabulary) -> list[str]:
        """Concept references this vocabulary does not contain (a release that
        lacks one would silently empty a group, so callers report these)."""
        refs: list[ConceptRef] = [*self.outcomes.scope, *self.outcomes.near_scope,
                                  *self.outcomes.death, *self.outcomes.qualifiers]
        for group in (*self.populations, *self.non_drug_comparators, *self.outcomes.sites):
            refs.extend(group.any_of)
        refs.extend(drug.ingredient for drug in self.drugs.own_class)
        return sorted({f"{r.vocabulary} {r.code} {r.name}".strip() for r in refs
                       if vocabulary.by_code(r.vocabulary, r.code) is None})


def resolve(vocabulary: Vocabulary, refs: list[ConceptRef]) -> list[int]:
    """Concept ids for the references this vocabulary contains."""
    found = (vocabulary.by_code(r.vocabulary, r.code) for r in refs)
    return [c.concept_id for c in found if c is not None]


def load_profile(name_or_path: str | Path = "diabetes-drugs-cancer") -> Profile:
    """Load a shipped profile by name, or any profile by path."""
    path = Path(name_or_path)
    if not path.suffix:
        path = _SHIPPED / f"{name_or_path}.json"
    return Profile.model_validate(json.loads(path.read_text(encoding="utf-8")))
