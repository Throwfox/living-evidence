"""Labels one reported estimate: analysis type, adjustment, population scope,
whether the authors call it primary, and which way round the ratio is.

Two models answer independently from the extracted fields and the quoted
sentence. Identical answers are accepted; otherwise a third model decides.
The article itself is never sent.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from living_evidence.agent.json_chat import JsonChat

PROMPT_VERSION = "estimate-label-v1"

SYSTEM = """You label one effect estimate reported by an observational study, so that a reader can tell which of the study's several estimates is its main result. You see only fields extracted from the paper and the sentence the estimate was quoted from. Use nothing else.

Return ONLY one JSON object:
{"analysis_type": "...", "adjustment": "...", "population_scope": "...", "author_primary": true, "orientation": "...", "reason": "<at most 20 words>"}

analysis_type
- main: the study's principal analysis of this outcome and comparison.
- sensitivity: a re-analysis that changes a definition, an assumption or the method to test robustness: lag or latency periods, as-treated or per-protocol when intention-to-treat is the main analysis, alternative exposure or outcome definitions, exclusions, a different model, negative controls, E-values, competing-risk re-analysis, separate time windows.
- subgroup: an estimate within part of the study population (by age, sex, BMI, baseline disease, dose, duration of use, calendar period).
- unclear: the fields do not say.

adjustment
- unadjusted: crude, no confounders accounted for.
- partly_adjusted: a minimal or intermediate set, such as age and sex only, or an earlier model when a fuller one exists.
- fully_adjusted: the fullest confounder control the study reports for this estimate: multivariable adjustment, propensity-score matching or weighting, the last of a series of models.
- unclear: the fields do not say.

population_scope
- whole: the estimate covers the study's whole analysis population for this comparison.
- subgroup: it covers only part of that population.
- unclear: the fields do not say.

author_primary
- true if the fields or the quote call this the primary or main analysis, result or model.
- false if they call it secondary, exploratory, sensitivity or supplementary.
- null if they do not say.

orientation: INTERVENTION and COMPARATOR are the two groups as extracted. Decide which group the ratio is relative to.
- as_listed: INTERVENTION compared with COMPARATOR, COMPARATOR being the reference ("A vs B", "A compared with B", "B as reference").
- reversed: the ratio is COMPARATOR relative to INTERVENTION.
- unclear: the stated comparison and the quote do not settle it, or there is no comparator. Do not guess from which group is listed first.

Use "unclear" or null whenever the fields do not support an answer."""

JUDGE_SYSTEM = SYSTEM + """

Two reviewers labelled this estimate and disagree. Their answers follow the fields. Decide every label yourself by the same rules; you may agree with either or with neither."""

_FIELDS = ("analysis_type", "adjustment", "population_scope", "author_primary", "orientation")
_ALLOWED = {
    "analysis_type": {"main", "sensitivity", "subgroup", "unclear"},
    "adjustment": {"unadjusted", "partly_adjusted", "fully_adjusted", "unclear"},
    "population_scope": {"whole", "subgroup", "unclear"},
    "orientation": {"as_listed", "reversed", "unclear"},
}
_FIELD_NAMES = [
    ("POPULATION", "population"), ("INTERVENTION", "intervention"), ("COMPARATOR", "comparator"),
    ("OUTCOME", "outcome"), ("OUTCOME IS THE STUDY'S PRIMARY OUTCOME", "outcome_is_primary"),
    ("EFFECT MEASURE", "effect"), ("VALUE", "value"), ("INTERVAL", "interval"),
    ("ANALYSIS LABEL", "analysis_label"), ("ANALYSIS POPULATION", "analysis_population"),
    ("ESTIMATOR", "estimator"), ("STATED COMPARISON", "stated_comparison"),
    ("TIME FRAME", "time_frame"), ("CAUSAL CONTRAST", "causal_contrast"),
    ("ESTIMAND POPULATION", "estimand_population"), ("ADJUSTMENT METHOD", "adjustment_method"),
    ("NUMBER OF CONFOUNDERS LISTED", "confounders"), ("QUOTE", "quote"),
]


class LabelerUnreachable(RuntimeError):
    """Neither model returned a usable answer."""


@dataclass(frozen=True)
class ModelLabel:
    analysis_type: str = "unclear"
    adjustment: str = "unclear"
    population_scope: str = "unclear"
    author_primary: bool | None = None
    orientation: str = "unclear"
    agreement: str = "single"          # agreed | judged | single | unresolved
    models: list[str] = field(default_factory=list)
    judge: str | None = None


def render_inputs(inputs: dict[str, Any]) -> str:
    lines = []
    for title, key in _FIELD_NAMES:
        value = inputs.get(key)
        lines.append(f"{title}: {'(not stated)' if value in (None, '', []) else value}")
    return "\n".join(lines)


def _coerce(answer: dict[str, Any]) -> dict[str, Any]:
    """Keep only allowed values; anything else means the model did not answer."""
    clean: dict[str, Any] = {}
    for name, allowed in _ALLOWED.items():
        value = answer.get(name)
        clean[name] = value if isinstance(value, str) and value in allowed else "unclear"
    primary = answer.get("author_primary")
    clean["author_primary"] = primary if isinstance(primary, bool) else None
    return clean


class EstimateLabeler:
    def __init__(self, chat: JsonChat, model_a: str, model_b: str, judge_model: str):
        self._chat = chat
        self.model_a, self.model_b, self.judge_model = model_a, model_b, judge_model

    def uncached_calls(self, inputs: dict[str, Any]) -> int:
        """How many of the two reviewer calls would actually be sent (for the dry run)."""
        user = render_inputs(inputs)
        return sum(not self._chat.is_cached(model, SYSTEM, user, PROMPT_VERSION)
                   for model in (self.model_a, self.model_b))

    def label(self, inputs: dict[str, Any]) -> ModelLabel:
        user = render_inputs(inputs)
        answers: dict[str, dict[str, Any]] = {}
        for model in (self.model_a, self.model_b):
            reply = self._chat.ask(model, SYSTEM, user, PROMPT_VERSION, max_tokens=400)
            if reply.ok and reply.json is not None:
                answers[model] = _coerce(reply.json)
        if not answers:
            raise LabelerUnreachable("neither labelling model returned a usable answer")
        if len(answers) == 1:
            (model, only), = answers.items()
            return ModelLabel(**only, agreement="single", models=[model])

        first, second = answers[self.model_a], answers[self.model_b]
        models = [self.model_a, self.model_b]
        if first == second:
            return ModelLabel(**first, agreement="agreed", models=models)

        judge_user = (user + "\n\nReviewer 1: " + _summary(first) +
                      "\nReviewer 2: " + _summary(second))
        verdict = self._chat.ask(self.judge_model, JUDGE_SYSTEM, judge_user, PROMPT_VERSION,
                                 max_tokens=500)
        if verdict.ok and verdict.json is not None:
            # The judge settles only the fields in dispute; what both reviewers
            # agreed on stands.
            ruled = _coerce(verdict.json)
            settled = {name: first[name] if first[name] == second[name] else ruled[name]
                       for name in _FIELDS}
            return ModelLabel(**settled, agreement="judged", models=models,
                              judge=self.judge_model)
        # No verdict: keep what the two agree on, and leave the rest unanswered.
        merged = {name: first[name] if first[name] == second[name]
                  else (None if name == "author_primary" else "unclear") for name in _FIELDS}
        return ModelLabel(**merged, agreement="unresolved", models=models)


def _summary(answer: dict[str, Any]) -> str:
    return "; ".join(f"{name}={answer[name]}" for name in _FIELDS)


STUDY_PROMPT_VERSION = "study-reference-v1"

STUDY_SYSTEM = """You read the abstract of an observational study that compares groups of patients, and the names of its comparison groups as they were extracted.

Name the REFERENCE group: the group the study's ratio estimates are relative to (the denominator). Phrases such as "compared with X", "versus X", "X as the reference" make X the reference.

Return ONLY one JSON object: {"reference": "<exactly one of the listed group names>", "reason": "<at most 20 words>"}
Use {"reference": null, ...} when the abstract does not say, or when the study makes several comparisons with different reference groups. Never answer with a name that is not in the list."""


class StudyDesignLabeler:
    """Reads a study's reference group from its abstract. Two models must name
    the same arm; anything else is no answer."""

    def __init__(self, chat: JsonChat, model_a: str, model_b: str):
        self._chat = chat
        self.model_a, self.model_b = model_a, model_b

    def label(self, abstract: str, arms: list[str]) -> tuple[str | None, list[str]]:
        """The reference arm both models name, or None when they do not agree or
        the abstract does not say. Raises LabelerUnreachable when a model gave no
        usable answer, so an outage is never recorded as "the abstract does not say"."""
        user = "GROUPS:\n" + "\n".join(f"- {arm}" for arm in arms) + f"\n\nABSTRACT:\n{abstract}"
        names: list[str | None] = []
        models: list[str] = []
        for model in (self.model_a, self.model_b):
            reply = self._chat.ask(model, STUDY_SYSTEM, user, STUDY_PROMPT_VERSION,
                                   max_tokens=300)
            if not (reply.ok and reply.json is not None):
                raise LabelerUnreachable(f"{model} gave no usable answer")
            models.append(model)
            name = reply.json.get("reference")
            names.append(name if isinstance(name, str) and name in arms else None)
        if names[0] is not None and names[0] == names[1]:
            return names[0], models
        return None, models
