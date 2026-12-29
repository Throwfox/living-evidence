"""OpenRouter-backed, source-linked full-document claim extractor."""
from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Callable
from typing import Any

from living_evidence.agent.model_call import as_access, send_chat
from living_evidence.agent.openrouter_judge import _default_post, _strip_fences
from living_evidence.tools.extract.chunks import (
    DEFAULT_MAX_CHARS, DEFAULT_MAX_CHUNKS, DEFAULT_MAX_TABLE_ESTIMATES, DEFAULT_OVERLAP_CHARS,
    ChunkPlanError, SourceChunk, anchor_draft, consolidate_drafts, plan_chunks,
    repair_draft_evidence,
)
from living_evidence.tools.extract.extractor import ExtractorUnreachable
from living_evidence.tools.model_servers import ModelAccess

PROMPT_VERSION = "claim-extraction-v6.1-all-outcomes"
# With the study context card and the label rules (see agent/study_context.py).
CONTEXT_PROMPT_VERSION = "claim-extraction-v11-all-outcomes"
_MAX_RAW_RESPONSE_CHARS = 2000

# A compatibility name imported by older modules.  It now means a per-call
# chunk ceiling, never a document-prefix ceiling.
_MAX_TEXT_CHARS = DEFAULT_MAX_CHARS

# Base rule (all study types): only this study's own findings, never cited
# literature. A per-tier block is spliced in between head and tail by
# _system_for(study_type).
_BASE_HEAD = (
    "You are a structured data extractor for a living evidence synthesis. "
    "The supplied Scope defines the current protocol's population, interventions, "
    "comparators, outcomes, and eligible study designs; do not assume a disease "
    "area or treatment from another project. Extract ONLY findings THIS study itself "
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
    # 2026-12-19: this read "Extract the study's own primary and secondary outcome
    # estimates.", which contradicts label rule 9 (safety results are extracted too).
    # With it, extractor A left out every adverse-event hazard ratio of a development
    # paper (7 of its 23 reference estimates) on each of three calls at temperature 0;
    # with this wording it reported all 7.
    "primary": (
        "Extract every effect estimate the study itself reports, for all of its "
        "outcomes: primary, secondary and safety (adverse event) outcomes alike."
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
    "From the paper text, extract every distinct atomic estimate the study makes. "
    "Two results are separate when any contrast, subgroup/analysis population, "
    "time frame, outcome measure, effect measure, analysis, or arm differs. Never "
    "collapse results merely because outcome and population match; unknown fields "
    "do not prove equivalence. For each estimate emit a JSON object "
    "with these fields:\n"
    '  "claim_relevance": {"disposition": "protocol_specific"|"out_of_scope"|'
    '"uncertain", "reason": str}. Judge EACH claim independently against the '
    'provided Scope. A study may be eligible while one of its findings is out of '
    'scope. Protocol relevance is independent of whether the paper calls an '
    'outcome primary or secondary. Use uncertain when the scope or evidence is insufficient;\n'
    '  "frame": one of "PICO", "PICO+estimand", "ICO";\n'
    '  "population","intervention","comparator","outcome": each an object '
    '{"label": str, "quote": <verbatim span>, "confidence": 0..1, '
    '"code_list": [str]|omit, "validation": str|null}; comparator may be null; '
    '"outcome" may also carry "level": "clinical"|"surrogate" and "is_primary": true '
    "only when the paper identifies it as the study's primary outcome, never "
    "because it is a priority in Scope. Use \"code_list\" for "
    'any ICD/CPT/Read codes that operationalize the concept and "validation" for a '
    'stated algorithm validation / positive predictive value (especially the outcome);\n'
    '  "finding": {"effect": str|null, "value": number|null, '
    '"ci": [low, high]|null, "direction": str|null, "quote": str};\n'
    'Use the measure reported by the paper, including HR, OR, RR, RD, IRR, '
    'incidence rate, proportion, absolute risk, mean change, event count, or NNH. '
    'Keep effect null only for a genuinely qualitative finding;\n'
    '  "estimand": the five ICH E9(R1) attributes when stated: '
    '{"treatment_strategy": str|null, "variable_endpoint": str|null, '
    '"population_summary_measure": str|null, "intercurrent_event_strategy": one of '
    '"treatment_policy"|"composite"|"hypothetical"|"principal_stratum"|"while_on_treatment"|null, '
    '"intercurrent_events": [str], "time_zero": str|null, '
    '"causal_contrast": "ITT"|"per-protocol"|null, "comparator_strategy": str|null, '
    '"time_frame": str|null, "outcome_measure": str|null, '
    '"analysis_population": str|null};\n'
    '  "estimate_attributes": {"analysis_id": str|null, "arm_ids": [str], '
    '"shared_control_id": str|null, "comparison_direction": str|null, '
    '"analysis_population": str|null, "estimator": str|null, '
    '"time_frame": str|null, "outcome_measure": str|null};\n'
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
    "null is a signal, never a guess. Every non-null label/finding MUST have one "
    "single, contiguous, verbatim quote copied character-for-character from the "
    "Paper text block. Never paraphrase, join separate passages with ellipses, or "
    "quote the Scope/Title unless those same words occur inside Paper text. If no "
    "contiguous supporting span exists, set the quote to null. Respond with ONLY a "
    "JSON array of claim "
    "objects (empty array if no extractable claim). Retain out-of-scope findings "
    "with their disposition; downstream policy, not the extractor, excludes them "
    "from formal synthesis."
)


# Appended when the extractor reads a study context card. Pilot-tested
# 2026-11-18 (patch 0002), made protocol-neutral. Rule 11 keeps only "copy
# numbers exactly". Rule 12 (2026-12-18, the team's decision): when the prose
# and a table or figure disagree, the prose number is the claim's number and
# both numbers are kept in finding.source_disagreement, so a later step can
# show that the paper disagrees with itself. An extractor sees one chunk, so
# this only covers prose and tables that are close together; the verifier has
# the matching rule (agent/openrouter_verifier.py). Rule 13 (2026-12-18, the
# team's decision): in a study that compares groups, a number that describes the
# whole cohort without splitting it by those groups (overall incidence of each
# cancer, baseline characteristics) is not a claim. Widened the same day (the
# team's decision): one group's own value (its share with the outcome, its
# incidence rate) is not a claim either, even next to the other group's value;
# the team's codebook keeps those as cells of a claim, and a claim needs an
# effect estimate.
LABEL_RULES = (
    "LABEL RULES. These rules decide how every \"label\" is written.\n"
    "1. A label must be understandable on its own by a reader who has not seen the "
    "paper, and must name the actual concept.\n"
    "2. intervention and comparator: name the drug, drug class or procedure the group "
    "received. For a group defined by NOT receiving something, say what was not "
    "received, e.g. \"No statin use (propensity-matched non-users)\". Never write only "
    "\"control group\", \"controls\", \"comparator\", \"comparison group\", \"non-users\", "
    "\"reference group\", \"matched cohort\", \"unexposed\" or \"usual care\" without "
    "saying what that group did or did not receive.\n"
    "3. population: name the disease or condition that defines the cohort, e.g. "
    "\"Adults with type 2 diabetes\" or \"Adults with obesity without diabetes\". A drug "
    "that people started, or a database name, is not a population.\n"
    "4. outcome: name the event. For a composite outcome, list its components in "
    "parentheses, e.g. \"Major adverse cardiovascular events (myocardial infarction, "
    "stroke, cardiovascular death)\".\n"
    "5. When the passage uses shorthand such as \"the control group\", \"the comparator "
    "cohort\", \"users vs non-users\" or \"the primary outcome\", take the full "
    "definition from the STUDY CONTEXT block, which comes from this paper's own "
    "abstract and methods. If neither the passage nor the STUDY CONTEXT says what a "
    "group received, keep the paper's wording and add \"(not defined)\".\n"
    "6. Keep subgroup, time window and analysis type out of the four labels: put the "
    "subgroup or analysis set in \"analysis_population\" and the time window in "
    "\"time_frame\". Word the same concept identically across all claims of this paper.\n"
    "7. Each label's \"quote\" is still a verbatim span of the Paper text. If the "
    "passage only has shorthand, quote the shorthand and write the full meaning in "
    "the label.\n"
    "8. Extract claims only from the Paper text block, never from the STUDY CONTEXT or "
    "TABLE HEADING blocks. Do not create one claim per outcome or group listed in "
    "STUDY CONTEXT: emit a claim only when the Paper text itself reports a result for "
    "it (a number, or an explicit statement of the finding), and never emit a claim "
    "whose finding has no quote.\n"
    "COMPLETENESS RULES.\n"
    "9. Report every effect estimate that the Paper text gives with a confidence "
    "interval or p-value: primary, secondary, safety, subgroup and sensitivity "
    "results, in prose and in tables, also when the outcome is outside the Scope. "
    "Mark relevance in \"claim_relevance\" instead of leaving results out.\n"
    "10. When one sentence or one table row lists several estimates (several "
    "outcomes, cohorts or comparators), emit one claim for each estimate.\n"
    "11. Copy numbers exactly as printed, with all their decimals.\n"
    "12. When the prose and a table or figure of the Paper text print different "
    "numbers for the same result (same groups, outcome, population or subgroup, time "
    "point and analysis), the prose decides. A \"Table read from the image\" block "
    "counts as a figure. Write the prose numbers in \"finding\" with the prose quote, "
    "emit no second claim for the table or figure numbers, and add inside "
    "\"finding\" the key \"source_disagreement\": {\"text_value\": \"<the prose "
    "estimate and interval as printed>\", \"other_value\": \"<the table or figure "
    "estimate and interval as printed>\", \"other_source\": \"<where they are, e.g. "
    "Table 2>\", "
    "\"other_quote\": \"<verbatim span of the table or figure>\"}. Numbers that "
    "differ only because one is printed with fewer decimals (0.67 and 0.665) are the "
    "same number, not a disagreement. Leave \"source_disagreement\" out in every "
    "other case.\n"
    "13. When the study compares groups, emit a claim only for an effect estimate "
    "that compares them: a ratio (HR, OR, RR, IRR ...) or a difference between the "
    "groups (risk difference, mean difference ...). Do not emit a claim for one "
    "group's own value (its number or percentage of participants with the outcome, "
    "its incidence rate or cumulative incidence), even when the Paper text gives it "
    "next to the other group's value. Do not emit a claim either for a number that "
    "describes the whole cohort or sample without splitting it by the compared "
    "groups, such as how many participants in all developed each outcome "
    "(\"During follow-up, 2.4% of all participants developed cancer (lung: n = 52, "
    "0.2%; ...)\"), baseline characteristics, sample sizes or follow-up time."
)


def _system_for(study_type: str | None, label_rules: bool = False) -> str:
    """Base own-findings rule + JSON spec, with the study-type tier block spliced
    in. Unknown/None study_type -> base only (generic, backward-compatible).
    `label_rules` appends LABEL_RULES (used with a study context card)."""
    tier = _TIER_BLOCKS.get(study_type or "")
    parts = [_BASE_HEAD] + ([tier] if tier else []) + [_BASE_TAIL]
    system = " ".join(parts)
    return f"{system}\n\n{LABEL_RULES}" if label_rules else system


def _json_array(text: str) -> list[Any]:
    """Parse one model JSON array while tolerating fences and trailing prose.

    OpenRouter providers occasionally return a valid array followed by a brief
    explanation (or an extra fenced block).  Strict ``json.loads`` turns that
    otherwise usable response into a study-level extraction failure.  The
    fallback deliberately decodes only the first complete array; malformed or
    truncated arrays still fail and are handled by the bounded retry loop.
    """
    cleaned = _strip_fences(text).strip()
    try:
        value = json.loads(cleaned)
    except json.JSONDecodeError as first_error:
        start = cleaned.find("[")
        if start < 0:
            raise first_error
        value, _end = json.JSONDecoder().raw_decode(cleaned[start:])
    if not isinstance(value, list):
        raise TypeError(f"expected a JSON array, got {type(value).__name__}")
    return value


def _raw_response_snippet(raw: bytes) -> str:
    text = raw.decode("utf-8", "replace")
    if len(text) <= _MAX_RAW_RESPONSE_CHARS:
        return text
    return text[:_MAX_RAW_RESPONSE_CHARS] + "…[truncated]"


class OpenRouterClaimExtractor:
    def __init__(self, api_key: str | ModelAccess, model: str,
                 post: Callable[[str, dict, bytes], bytes] = _default_post,
                 *, max_chunk_chars: int = DEFAULT_MAX_CHARS,
                 overlap_chars: int = DEFAULT_OVERLAP_CHARS,
                 max_chunks: int = DEFAULT_MAX_CHUNKS,
                 max_attempts: int = 1,
                 sleep: Callable[[float], None] = time.sleep,
                 label_rules: bool = False):
        self._access = as_access(api_key)
        self._model = model
        self._backend = self._access.backend(model)
        self._label_rules = bool(label_rules)
        self._post = post
        self._max_chunk_chars = max_chunk_chars
        self._overlap_chars = overlap_chars
        self._max_chunks = max_chunks
        self._max_attempts = max(1, int(max_attempts))
        self._sleep = sleep
        self.last_trace: list[dict[str, Any]] = []
        self.last_chunk_plan: dict[str, Any] | None = None
        self.last_metadata_conflicts: list[str] = []

    @property
    def prompt_version(self) -> str:
        # Read at call time, so a changed module constant changes the recipe.
        return CONTEXT_PROMPT_VERSION if self._label_rules else PROMPT_VERSION

    def extraction_signature(self, scope: str | None, title: str | None,
                             study_type: str | None = None) -> str:
        """Identify the extraction recipe without credentials or source text.

        The pipeline combines this with its source identity to decide whether
        stored claims are current. This does not depend on a prior extract call.
        """
        recipe = {
            "signature_version": 1,
            "backend": "openrouter-single",
            "model": self._model,
            "prompt_version": self.prompt_version,
            "system": _system_for(study_type, self._label_rules),
            "scope": scope,
            "title": title,
            "study_type": study_type,
            "chunking": {
                "max_chars": self._max_chunk_chars,
                "overlap_chars": self._overlap_chars,
                "max_chunks": self._max_chunks,
                "max_table_estimates": DEFAULT_MAX_TABLE_ESTIMATES,
            },
        }
        return hashlib.sha256(json.dumps(
            recipe, sort_keys=True, separators=(",", ":")).encode()).hexdigest()

    def extract(self, full_text: str | None, scope: str | None,
                title: str | None, study_type: str | None = None) -> list[dict[str, Any]]:
        self.last_trace = []
        self.last_metadata_conflicts = []
        try:
            plan = plan_chunks(
                full_text, max_chars=self._max_chunk_chars,
                overlap_chars=self._overlap_chars, max_chunks=self._max_chunks,
            )
        except (ChunkPlanError, ValueError) as exc:
            self.last_chunk_plan = {
                "coverage_complete": False, "error": str(exc),
                "characters": len(full_text or ""),
            }
            self.last_trace = [{
                "role": "extractor", "backend": self._backend, "model": self._model,
                "prompt_version": self.prompt_version, "attempt": 0,
                "latency_ms": 0, "error": f"chunk_plan_error: {exc}", "output": None,
            }]
            raise ExtractorUnreachable(f"chunk plan failed: {exc}") from exc
        self.last_chunk_plan = plan.manifest()
        if not plan.chunks:
            return []
        all_drafts: list[dict[str, Any]] = []
        for chunk in plan.chunks:
            drafts, trace = self.extract_chunk(
                chunk, scope, title, study_type=study_type,
            )
            self.last_trace.append(trace)
            all_drafts.extend(drafts)
        try:
            final, conflicts = consolidate_drafts(all_drafts)
            final = [repair_draft_evidence(draft, plan, full_text or "")
                     for draft in final]
        except Exception as exc:  # noqa: BLE001
            raise ExtractorUnreachable(
                f"invalid model output: {type(exc).__name__}: {str(exc)[:200]}") from exc
        self.last_metadata_conflicts = conflicts
        return final

    def extract_chunk(self, chunk: SourceChunk, scope: str | None,
                      title: str | None, study_type: str | None = None,
                      context: str | None = None
                      ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        """Run exactly one bounded call for a preplanned source chunk.

        `context` (study context card, table heading) is read beside the chunk;
        claims and quotes still come only from the chunk's Paper text."""
        text = chunk.text
        user = (
            f"Scope: {scope or '(none)'}\n\n"
            f"Title: {title or '(no title)'}\n\n"
            + (f"{context}\n\n" if context else "")
            + f"Source chunk: {chunk.chunk_id} ({chunk.ordinal})\n"
            f"Section: {chunk.section or '(unknown)'}\n"
            f"Paper text:\n{text or '(no text)'}\n\n"
            "Extract the claims as the specified JSON array."
        )
        payload = {
            "model": self._model,
            "messages": [
                {"role": "system", "content": _system_for(study_type, self._label_rules)},
                {"role": "user", "content": user},
            ],
            "temperature": 0,
        }
        attempt_history: list[dict[str, Any]] = []
        last_error = "unknown error"
        last_exception: Exception | None = None
        for attempt in range(1, self._max_attempts + 1):
            started = time.perf_counter()
            try:
                raw = send_chat(self._post, self._access, payload, sleep=self._sleep)
            except (OSError, ValueError) as exc:
                last_exception = exc
                last_error = f"network error: {exc}"
                attempt_history.append({
                    "attempt": attempt, "outcome": "network_error",
                    "error": str(exc)[:500], "raw_response": None,
                    "latency_ms": round((time.perf_counter() - started) * 1000, 3),
                })
            else:
                try:
                    data = json.loads(raw)
                    content = data["choices"][0]["message"]["content"]
                    if not isinstance(content, str):
                        raise TypeError("extractor response content is not text")
                    drafts = _json_array(content)
                    # Anchoring belongs to reading the response: a draft that
                    # cannot be anchored is an unusable response, not a crash.
                    result = [anchor_draft(d, chunk) for d in drafts
                              if isinstance(d, dict)]
                except Exception as exc:  # noqa: BLE001
                    last_exception = exc
                    last_error = f"unparseable extractor response: {exc}"
                    attempt_history.append({
                        "attempt": attempt, "outcome": "parse_error",
                        "error": str(exc)[:500],
                        "raw_response": _raw_response_snippet(raw),
                        "latency_ms": round((time.perf_counter() - started) * 1000, 3),
                    })
                else:
                    attempt_history.append({
                        "attempt": attempt, "outcome": "success", "error": None,
                        "raw_response": _raw_response_snippet(raw),
                        "latency_ms": round((time.perf_counter() - started) * 1000, 3),
                        "usage": data.get("usage") if isinstance(data, dict) else None,
                    })
                    trace = {
                        "role": "extractor", "backend": self._backend,
                        "model": self._model, "prompt_version": self.prompt_version,
                        "attempt": attempt,
                        "latency_ms": sum(x["latency_ms"] for x in attempt_history),
                        "error": None, "output": drafts, "chunk": chunk.reference(),
                        "usage": data.get("usage") if isinstance(data, dict) else None,
                        "attempt_history": attempt_history,
                    }
                    return result, trace
            if attempt < self._max_attempts:
                self._sleep(min(2 ** (attempt - 1), 4))

        trace = {
            "role": "extractor", "backend": self._backend, "model": self._model,
            "prompt_version": self.prompt_version, "attempt": self._max_attempts,
            "latency_ms": sum(x["latency_ms"] for x in attempt_history),
            "error": str(last_exception)[:500] if last_exception else last_error[:500],
            "output": (attempt_history[-1].get("raw_response")
                       if attempt_history else None),
            "chunk": chunk.reference(), "attempt_history": attempt_history,
        }
        self.last_trace.append(trace)
        raise ExtractorUnreachable(
            f"extractor failed after {self._max_attempts} attempt(s): {last_error}"
        ) from last_exception
