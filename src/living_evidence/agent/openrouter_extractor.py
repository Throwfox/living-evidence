"""OpenRouter-backed claim extractor (agent/ layer).

One bounded LLM call: paper text -> list of claim drafts (grain = outcome x
population), each field carrying a verbatim supporting quote + confidence. Network
via an injected `post` so it is testable offline. Any failure (network, non-2xx,
unparseable, wrong shape) raises ExtractorUnreachable so the pipeline fails OPEN.
"""
from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from living_evidence.agent.openrouter_judge import _default_post, _strip_fences
from living_evidence.tools.extract.extractor import ExtractorUnreachable

_ENDPOINT = "https://openrouter.ai/api/v1/chat/completions"

# Keep prompts bounded; full JATS bodies can be very long.
_MAX_TEXT_CHARS = 24000

# Base rule (all study types): only this study's own findings, never cited
# literature. A per-tier block is spliced in between head and tail by
# _system_for(study_type).
_BASE_HEAD = (
    "You are a structured data extractor for a living evidence synthesis on GLP-1 "
    "receptor agonists and cancer. Extract ONLY findings THIS study itself "
    "produced — its own data, analyses, or observations. Do NOT extract effect "
    "estimates, odds/hazard ratios, or results that the paper attributes to OTHER "
    "studies it cites in its introduction, background, or discussion — those "
    "belong to the cited works, not this paper."
)

# Per-design-tier specialization (selected by the classified study_type).
_TIER_BLOCKS = {
    "case_report": (
        "This paper is a CASE REPORT: the finding is the described case (a single "
        "patient or small series). Emit the observed clinical course — diagnosis, "
        "biomarker changes, treatments, outcomes — as claims with NULL findings. "
        "Never emit an OR/HR/RR; any such number would be from cited literature, "
        "not this case."
    ),
    "synthesis": (
        "This paper is a SYSTEMATIC REVIEW / META-ANALYSIS: capture the pooled "
        "primary estimate AND each prespecified subgroup as SEPARATE claims, using "
        "the subgroup's specific intervention as the claim's intervention. Prefer "
        "numeric estimates from the results tables and the GRADE summary-of-findings "
        "table over prose paraphrase. For EACH claim, when the paper reports a GRADE "
        "/ certainty-of-evidence assessment for that outcome, add a \"grade\" object: "
        '{"overall_certainty": "high"|"moderate"|"low"|"very_low"|null, '
        '"risk_of_bias","inconsistency","indirectness","imprecision","publication_bias",'
        '"large_effect","dose_response","plausible_confounding": each '
        '{"level": str|null, "reason": str|null}|null, '
        '"relative_effect": {same shape as finding}|null, '
        '"absolute_effect": {"baseline_risk": num|null, "with_intervention": num|null, '
        '"risk_difference": num|null, "unit": str|null}|null, '
        '"n_studies": int|null, "n_participants": int|null}. '
        "Also, on ANY ONE claim, add a study-level \"synthesis\" object describing the "
        'review itself: {"n_studies": int|null, "n_participants": int|null, '
        '"databases": [str], "search_dates": str|null, '
        '"model": "random_effects"|"fixed_effect"|null, "k_estimates": int|null, '
        '"heterogeneity_i2": num|null, "heterogeneity_tau2": num|null, '
        '"heterogeneity_q_p": num|null, "pub_bias_assessed": bool|null, '
        '"registration_id": str|null}.'
    ),
    "primary": (
        "Extract the study's own primary and secondary outcome estimates."
    ),
    "rct": (
        "This paper is a RANDOMIZED CONTROLLED TRIAL: capture each primary and "
        "secondary outcome as a claim, marking the trial's primary outcome with the "
        "outcome facet's \"is_primary\": true. On ANY ONE claim add an \"rct\" object "
        '(CONSORT): {"registration_id": str|null, "randomization_method": str|null, '
        '"allocation_concealment": str|null, "blinding": [str], '
        '"arms": [{"label": str, "n_randomized": int|null, "n_analyzed": int|null}], '
        '"analysis_set": "ITT"|"mITT"|"per_protocol"|null, "harms": [str]}.'
    ),
}

_BASE_TAIL = (
    "From the paper text, extract every distinct claim the study makes, where ONE "
    "claim = ONE (outcome x population) pair. For each claim emit a JSON object "
    "with these fields:\n"
    '  "frame": one of "PICO", "PICO+estimand", "ICO";\n'
    '  "population","intervention","comparator","outcome": each an object '
    '{"label": str, "quote": <verbatim span>, "confidence": 0..1, '
    '"code_list": [str]|omit, "validation": str|null}; comparator may be null; '
    '"outcome" may also carry "level": "clinical"|"surrogate" and "is_primary": true '
    "for the study's primary outcome. Use \"code_list\" for "
    'any ICD/CPT/Read codes that operationalize the concept and "validation" for a '
    'stated algorithm validation / positive predictive value (especially the outcome);\n'
    '  "finding": {"effect": "HR"|"OR"|"RR"|null, "value": number|null, '
    '"ci": [low, high]|null, "direction": str|null, "quote": str};\n'
    '  "estimand": the five ICH E9(R1) attributes when stated: '
    '{"treatment_strategy": str|null, "variable_endpoint": str|null, '
    '"population_summary_measure": str|null, "intercurrent_event_strategy": one of '
    '"treatment_policy"|"composite"|"hypothetical"|"principal_stratum"|"while_on_treatment"|null, '
    '"intercurrent_events": [str], "time_zero": str|null, '
    '"causal_contrast": "ITT"|"per-protocol"|null};\n'
    '  "data_asset": {"source": str|null, "linkage": str|null, "relevance": str|null, '
    '"reliability": str|null};\n'
    '  "rwe": for observational / real-world-evidence / target-trial-emulation '
    'studies, the methods that produced this estimate: {"data_source_name": str|null, '
    '"data_source_version": str|null, "data_source_region": str|null, '
    '"study_period": str|null, "comparator_type": "active_comparator"|"non_user"|"other"|null, '
    '"design_features": [str], "exposure_window": str|null, "washout_window": str|null, '
    '"follow_up_start": str|null, "follow_up_exit": str|null, "confounders": [str], '
    '"covariate_assessment_window": str|null, "confounding_adjustment_method": str|null, '
    '"analytic_method": str|null, "missing_data_handling": str|null, '
    '"sensitivity_analyses": [str], "subgroup_analyses": [str], '
    '"negative_control_analyses": [str], '
    '"counts": {"n_exposed": int|null, "n_comparator": int|null, "n_events": int|null}}.\n'
    '  on ANY ONE claim you may add a study-level "transparency" object: '
    '{"funding": str|null, "conflicts": str|null, "code_availability": str|null, '
    '"protocol_url": str|null, "data_sharing": str|null}.\n'
    "Leave any field value null (or omit a list) if the paper does not state it — a "
    "null is a signal, never a guess. Every non-null label/finding MUST have a "
    "verbatim quote copied from the text. Respond with ONLY a JSON array of claim "
    "objects (empty array if no extractable claim)."
)


def _system_for(study_type: str | None) -> str:
    """Base own-findings rule + JSON spec, with the study-type tier block spliced
    in. Unknown/None study_type -> base only (generic, backward-compatible)."""
    tier = _TIER_BLOCKS.get(study_type or "")
    parts = [_BASE_HEAD] + ([tier] if tier else []) + [_BASE_TAIL]
    return " ".join(parts)


class OpenRouterClaimExtractor:
    def __init__(self, api_key: str, model: str,
                 post: Callable[[str, dict, bytes], bytes] = _default_post):
        self._api_key = api_key
        self._model = model
        self._post = post

    def extract(self, full_text: str | None, scope: str | None,
                title: str | None, study_type: str | None = None) -> list[dict[str, Any]]:
        text = (full_text or "")[:_MAX_TEXT_CHARS]
        user = (
            f"Scope: {scope or '(none)'}\n\n"
            f"Title: {title or '(no title)'}\n\n"
            f"Paper text:\n{text or '(no text)'}\n\n"
            "Extract the claims as the specified JSON array."
        )
        payload = json.dumps({
            "model": self._model,
            "messages": [
                {"role": "system", "content": _system_for(study_type)},
                {"role": "user", "content": user},
            ],
            "temperature": 0,
        }).encode()
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }
        try:
            raw = self._post(_ENDPOINT, headers, payload)
        except (OSError, ValueError) as exc:
            raise ExtractorUnreachable(f"network error: {exc}") from exc

        try:
            data = json.loads(raw)
            content = data["choices"][0]["message"]["content"]
            drafts = json.loads(_strip_fences(content))
        except (json.JSONDecodeError, KeyError, IndexError, TypeError) as exc:
            raise ExtractorUnreachable(f"unparseable extractor response: {exc}") from exc
        if not isinstance(drafts, list):
            raise ExtractorUnreachable(f"expected a JSON array, got {type(drafts).__name__}")
        return [d for d in drafts if isinstance(d, dict)]
