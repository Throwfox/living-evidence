"""Codes one study-field label against the standard vocabularies.

Ported from the standard-vocabulary pilot (experiments/normalizer-pilot), with
the topic taken from the project instead of written into the prompt:

1. split: two models separate the clinical concept in the label from its
   qualifiers, and say what kind of concept it is;
2. retrieve: candidate concepts for each core term come from the vocabulary
   index (never from a model);
3. pick: two models choose among the candidates; if they differ, a third
   decides. It is shown the two answers without the reviewers' names, in an
   order fixed by the label, each with the reviewer's short reason. An
   identifier that was not among the candidates is never accepted.

Labels are coded once each, not once per finding, and every answer is cached.
"""
from __future__ import annotations

import hashlib
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from living_evidence.agent.json_chat import JsonChat

SPLIT_VERSION = "split-v3"
PICK_VERSION = "pick-v3"
JUDGE_VERSION = "judge-v5"      # its own version: a change to the judge leaves saved picks valid
CONCEPT_TYPES = ("condition", "drug", "drug_class", "procedure", "non_use", "placebo",
                 "usual_care", "composite", "unspecified")

SPLIT_SYSTEM = """You prepare study-field labels for coding against standard vocabularies (SNOMED CT for conditions and outcomes, RxNorm/ATC for drugs). The labels come from published clinical studies; the TOPIC line says what the studies are about.

Given a FACET (population, intervention, comparator or outcome) and a verbatim LABEL, separate the core clinical concept from everything else.

Return ONLY one JSON object, nothing before or after it:
{"core_terms": [...], "concept_type": "...", "negated": false, "qualifiers": {...}, "note": ""}

core_terms: 1-3 short standard-style English terms naming the concept(s) to code, lower case. Examples: "type 2 diabetes mellitus", "obesity", "malignant neoplasm of thyroid gland", "hepatocellular carcinoma", "death", "acute pancreatitis", "hip fracture", "glucagon-like peptide-1 receptor agonist", "semaglutide", "dipeptidyl peptidase 4 inhibitor", "insulin", "bariatric surgery". Use the most specific concept the label states; never add specificity the label does not state.

concept_type: one of condition, drug, drug_class, procedure, non_use, placebo, usual_care, composite, unspecified.
- non_use: the arm is defined by NOT receiving a drug ("non-users of drug X", "no drug X use", "never used"). Put that drug in core_terms and set negated=true.
- composite: a named group of several outcomes or drugs that must stay together ("obesity-associated cancers", "MACE", "insulin and/or metformin"). core_terms = the group name; list members in qualifiers.members if the label names them.
- unspecified: the label states no clinical concept (e.g. a population described only as "new users" or "matched cohort").

negated: true when an intervention or comparator arm is defined by NOT receiving the drug ("non-users", "never used"). Never true for a population (see the facet rules).

qualifiers: everything that is not the concept, using only these keys and leaving out empty ones: time_window, analysis, subgroup, population_detail, dose_or_duration, members (list).

Facet rules:
- population: the core concept is the defining disease or condition the cohort HAS (a cancer diagnosis if the cohort is cancer patients). A cohort defined by two conditions gets both. A condition the cohort does NOT have ("without diabetes", "free of cancer at baseline", "no prior stroke") is not a core term: put it in qualifiers.population_detail and leave negated false. Drug use that defines the cohort goes to qualifiers.population_detail.
- intervention / comparator: the core concept is the active ingredient(s) or drug class, or the procedure. "initiation", "use", "users", "treatment" are not concepts.
- outcome: "cancer incidence" or "any cancer" -> "malignant neoplastic disease"; all-cause mortality -> "death"; death from a named cause -> two terms, "death" and the cause. Incidence, risk and cumulative-incidence wording is not part of the concept.
Never output codes or identifiers."""

PICK_SYSTEM = """You map one study-field label to concepts from a standard vocabulary (OMOP: SNOMED CT for conditions, outcomes and procedures; RxNorm ingredients and WHO ATC classes for drugs).
You get the facet, the verbatim label, the core concept(s) already extracted from it, and numbered candidate concepts retrieved from the vocabulary. Choose the candidate(s) that represent the core concept.

Rules:
- Choose only from the candidates, by their id. Never invent identifiers.
- Match the level of detail the label states: not more specific than the label supports, and not broader when an exact match exists.
- Drug classes: choose the WHO ATC class. Single drugs: choose the RxNorm ingredient. Never choose an endogenous substance for a drug class.
- Non-use arm: choose the concept of the drug or class that was NOT used; the negation is recorded separately.
- If the label names several drugs, classes or conditions, whether taken together (a combination) or as alternatives ("insulin or metformin", "SGLT2 inhibitors, DPP-4 inhibitors or sulfonylureas"), choose a concept for each one it names. Choose one broader class instead only when the label itself names the group by that class ("other antidiabetic drugs").
- If no candidate fits, return an empty list and none_fits=true.
Return ONLY one JSON object: {"concept_ids": [<id>, ...], "none_fits": false, "confidence": <0-1>, "reason": "<at most 12 words>"}"""

JUDGE_SYSTEM = PICK_SYSTEM + """
Two reviewers disagreed. Their answers are shown as ANSWER A and ANSWER B, in random order, each with the reviewer's own short reason. Decide the correct answer yourself from the label and the candidates, using the same rules; you may take either answer or choose differently from the candidates.

What the code is for: findings from different studies are grouped by these codes, so a code must name the concept the label states: the condition that defines the cohort, the drug or drug class, the outcome event. Qualifiers (age, sex, time window, dose, how a group was selected) are left out on purpose; a candidate is not wrong for lacking them.

How to decide:
- Test each answer against the label on its own merits. An answer is not better for being shorter, longer or listed first.
- Every concept in the answer you give must be named by the label. Reject a concept that is narrower than the label states. For a population or an outcome, also reject a concept the label says is excluded; for a non-use arm the rule above still holds, the drug that was not used is the concept.
- "None of the candidates" is the right answer when no candidate names the label's concept. A less specific candidate is acceptable only one step up: the same event or condition, named less precisely ("malignant neoplasm of liver" for a subtype of liver cancer). A candidate so broad that it would put different outcomes in one group ("disease of liver" for a named liver event, "survival time" for progression-free survival) is worse than "none". When one answer is "none" and the other offers a candidate, test that candidate against the label before you agree with "none".
- When two candidates name the same concept, prefer the disorder, finding, procedure or drug concept to an observable entity or a situation."""


@dataclass(frozen=True)
class LabelCode:
    concept_ids: list[int] = field(default_factory=list)
    concept_type: str = "unspecified"
    negated: bool = False
    status: str = "failed"        # coded | none_fits | unspecified | failed | disagreed
    agreement: str = "none"       # agreed | judged | none
    terms: list[str] = field(default_factory=list)


class ConceptCoder:
    def __init__(self, chat: JsonChat, index, model_a: str, model_b: str, judge_model: str,
                 *, topic: str | None = None):
        self._chat = chat
        self._index = index
        self.model_a, self.model_b, self.judge_model = model_a, model_b, judge_model
        self._topic = (topic or "not stated").strip()

    def _split_user(self, facet: str, label: str) -> str:
        return f"TOPIC: {self._topic}\nFACET: {facet}\nLABEL: {label}"

    def split_is_cached(self, facet: str, label: str) -> bool:
        user = self._split_user(facet, label)
        return all(self._chat.is_cached(model, SPLIT_SYSTEM, user, SPLIT_VERSION)
                   for model in (self.model_a, self.model_b))

    @staticmethod
    def _terms(value: Any) -> list[str] | None:
        """The core terms of one answer, or None when the answer cannot be used."""
        if value is None:
            return []
        if isinstance(value, str):
            value = [value]
        if not isinstance(value, list):
            return None
        return [term.strip().lower() for term in value if isinstance(term, str) and term.strip()]

    @staticmethod
    def _arm_kind(kind: str, negated: bool) -> str:
        if negated or kind == "non_use":
            return "non_use"
        return "placebo_usual_care" if kind in ("placebo", "usual_care") else "active"

    def _split(self, facet: str, label: str) -> tuple[list[str], str, bool] | str | None:
        """(terms, concept type, negated) from the two answers; None when neither
        answer can be used; "disagreed" when the answers describe different kinds
        of arm (non-use, placebo or usual care, an active treatment)."""
        user = self._split_user(facet, label)
        answers: list[tuple[list[str], str, bool]] = []
        for model in (self.model_a, self.model_b):
            reply = self._chat.ask(model, SPLIT_SYSTEM, user, SPLIT_VERSION, max_tokens=500)
            if not (reply.ok and isinstance(reply.json, dict)):
                continue
            terms = self._terms(reply.json.get("core_terms"))
            if terms is None:
                continue
            # A group the label names ("insulin or metformin") is searched for by
            # its members as well: the group's own name may find only one of them.
            qualifiers = reply.json.get("qualifiers")
            members = qualifiers.get("members") if isinstance(qualifiers, dict) else None
            if isinstance(members, list):
                terms += [term for term in (self._terms(members) or []) if term not in terms]
            kind = reply.json.get("concept_type")
            answers.append((terms, kind if kind in CONCEPT_TYPES else "unspecified",
                            reply.json.get("negated") is True))
        if not answers:
            return None
        if facet == "population":
            # A cohort is described by what it has. An answer that negates may hold
            # the condition the cohort was chosen NOT to have, so it is not used.
            answers = [answer for answer in answers if not answer[2]]
            if not answers:
                return [], "unspecified", False
        elif facet in ("intervention", "comparator"):
            if len({self._arm_kind(kind, negated) for _, kind, negated in answers}) > 1:
                return "disagreed"
        terms: list[str] = []
        for answer_terms, _, _ in answers:
            terms.extend(term for term in answer_terms if term not in terms)
        kinds = [kind for _, kind, _ in answers]
        named = [kind for kind in kinds if kind != "unspecified"]
        kind = Counter(named or kinds).most_common(1)[0][0]
        return terms, kind, all(negated for _, _, negated in answers)

    @staticmethod
    def _render(facet: str, label: str, terms: list[str], kind: str, negated: bool,
                candidates: list[dict[str, Any]]) -> str:
        lines = [f"FACET: {facet}", f"LABEL: {label}",
                 f"CORE: {'; '.join(terms)} (concept_type {kind}{', negated' if negated else ''})",
                 "CANDIDATES:"]
        for c in candidates:
            parents = f" | parents: {'; '.join(c['parents'])}" if c.get("parents") else ""
            lines.append(f"- id={c['concept_id']} | {c['vocab']} {c['code']} | {c['name']} | "
                         f"{c['class']}{parents}")
        return "\n".join(lines)

    @staticmethod
    def _chosen(reply, allowed: set[int]) -> list[int] | None:
        """The ids a model chose, or None when its answer cannot be used."""
        if not (reply.ok and reply.json is not None):
            return None
        try:
            ids = sorted({int(x) for x in reply.json.get("concept_ids") or []})
        except (TypeError, ValueError):
            return None
        return ids if all(i in allowed for i in ids) else None

    @staticmethod
    def _reason(reply) -> str:
        """The short reason a reviewer gave with its choice."""
        reason = reply.json.get("reason") if reply.ok and isinstance(reply.json, dict) else None
        return " ".join(reason.split())[:160] if isinstance(reason, str) else ""

    @staticmethod
    def _judge_user(user: str, facet: str, label: str,
                    answers: list[tuple[list[int] | None, str]],
                    candidates: list[dict[str, Any]]) -> str:
        """The pick question followed by the two answers. The answers carry no reviewer
        name, and which one comes first depends on the label alone: the same label
        always gives the same question (so the answer can be cached), but the first
        place is not always the same reviewer's."""
        names = {c["concept_id"]: c["name"] for c in candidates}
        if hashlib.sha256(f"{facet}\n{label}".encode("utf-8")).digest()[0] % 2:
            answers = answers[::-1]
        lines = [user]
        for tag, (ids, reason) in zip("AB", answers):
            if ids is None:
                chosen = "no usable answer"
            elif not ids:
                chosen = "none of the candidates"
            else:
                chosen = "; ".join(f"id={i} {names.get(i, '')}".rstrip() for i in ids)
            lines.append(f"ANSWER {tag}: {chosen}" + (f" | reason: {reason}" if reason else ""))
        return "\n".join(lines)

    def code(self, facet: str, label: str) -> LabelCode:
        split = self._split(facet, label)
        if split is None:
            return LabelCode(status="failed")
        if split == "disagreed":
            return LabelCode(status="disagreed")
        terms, kind, negated = split
        if kind in ("placebo", "usual_care"):
            return LabelCode(concept_type=kind, status="coded", terms=terms)
        if kind == "unspecified" or not terms:
            return LabelCode(concept_type=kind, negated=negated, status="unspecified", terms=terms)

        # Each term's best candidates first, then their second best, and so on, so
        # a term with many weak matches cannot crowd the others off the list.
        per_term = [self._index.candidates(term, facet, kind, k=8) for term in terms]
        candidates: list[dict[str, Any]] = []
        seen: set[int] = set()
        for rank in range(max((len(found) for found in per_term), default=0)):
            for found in per_term:
                if rank < len(found) and found[rank]["concept_id"] not in seen:
                    seen.add(found[rank]["concept_id"])
                    candidates.append(found[rank])
        candidates = candidates[:16]
        base = dict(concept_type=kind, negated=negated, terms=terms)
        if not candidates:
            return LabelCode(status="none_fits", **base)

        allowed = {c["concept_id"] for c in candidates}
        user = self._render(facet, label, terms, kind, negated, candidates)
        reply_a = self._chat.ask(self.model_a, PICK_SYSTEM, user, PICK_VERSION, max_tokens=1200)
        reply_b = self._chat.ask(self.model_b, PICK_SYSTEM, user, PICK_VERSION, max_tokens=1200)
        first, second = self._chosen(reply_a, allowed), self._chosen(reply_b, allowed)
        if first is not None and first == second:
            return LabelCode(concept_ids=first, status="coded" if first else "none_fits",
                             agreement="agreed", **base)
        judge_user = self._judge_user(user, facet, label, [(first, self._reason(reply_a)),
                                                           (second, self._reason(reply_b))], candidates)
        verdict = self._chosen(self._chat.ask(self.judge_model, JUDGE_SYSTEM, judge_user,
                                              JUDGE_VERSION, max_tokens=1500), allowed)
        if verdict is None:
            return LabelCode(status="failed", **base)
        return LabelCode(concept_ids=verdict, status="coded" if verdict else "none_fits",
                         agreement="judged", **base)
