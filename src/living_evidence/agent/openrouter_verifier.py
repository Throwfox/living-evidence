"""OpenRouter-backed extraction verifier (agent/ layer).

Bounded LLM attempts: given an extracted claim + the paper's source text, decide
whether the claim's finding/quotes are supported by the source (preferring
results/GRADE tables over prose). Network via an injected `post` so it is testable
offline. Exhausted failures raise VerifierUnreachable so the pipeline fails OPEN.
"""
from __future__ import annotations

import json
import time
from collections.abc import Callable
from typing import Any

from living_evidence.agent.openrouter_extractor import _ENDPOINT
from living_evidence.agent.openrouter_judge import _default_post, _strip_fences
from living_evidence.tools.extract.chunks import claim_evidence_context
from living_evidence.tools.extract.claims import source_disagreement
from living_evidence.tools.extract.verifier import VerifierUnreachable
from living_evidence.tools.schema.models import Claim

# "Prose first" (2026-12-18, the team's decision). Until then a table number
# beat the prose and the prose number was a mismatch. Now two different printed
# numbers for one result are a disagreement inside the paper: neither claim is
# rejected for it, the prose number is the reference, and both numbers are
# reported so they can be kept on the claim (Finding.source_disagreement).
DISAGREEMENT_RULE = (
    "When the source itself prints two different numbers for this very same result, "
    "one in the prose and one in a table or figure (a \"Table read from the image\" "
    "block counts as a figure), that is a disagreement inside the paper, not an "
    "extraction error, and the prose number is the reference. A claim that carries "
    "either of the two printed numbers is then \"verified\" with cause "
    "\"supported\" (never \"source_conflict\": that cause is only for a mismatch), "
    "and you report both numbers: \"text_value\" = the prose estimate and interval "
    "as printed, \"other_value\" = the table or figure estimate and interval as "
    "printed, \"other_source\" = where they are (e.g. \"Table 2\"). Report them only "
    "when one of the two is the claim's own number: a disagreement about another "
    "result in the source is not reported here. Numbers that differ only "
    "because one is printed with fewer decimals (0.67 and 0.665) are the same number, "
    "not a disagreement. In every other case these three are null."
)
_SYSTEM = (
    "You are an adversarial verifier for an evidence-synthesis extraction. Given a "
    "CLAIM extracted from a paper and the paper's SOURCE TEXT, decide whether the "
    "claim is supported by the source. Check: (1) every field quote is a verbatim "
    "(or near-verbatim) span of the source; (2) the finding (effect/value/CI) is "
    "what the source reports for the result the claim's labels describe: this exact "
    "intervention, comparator, outcome, population or subgroup, time point and "
    "analysis. A number that the source gives for a different result (another "
    "subgroup, time point, outcome or analysis than the labels say) is a MISMATCH; "
    "The claim's population names the study cohort; when the result is for a subgroup "
    "or an analysis set (for example men, age 65 or older, the propensity-matched "
    "cohort, a sensitivity analysis) the claim says so in analysis_population, and it "
    "gives the time window in time_frame. Read the labels together with these two "
    "when you decide which result of the source the claim describes; "
    "(3) the claim is coherent — a real, specific intervention and outcome from THIS "
    "study, not an estimate the paper merely cites from other work. Actively try to "
    "find a number in the source that contradicts the claim's finding. "
    + DISAGREEMENT_RULE + " Respond with ONLY "
    "a JSON object: {\"status\": \"verified\"|\"mismatch\"|\"unsupported\", "
    "\"cause\": \"supported\"|\"source_conflict\"|\"model_error\"|"
    "\"missing_supplement\"|\"qualitative_evidence\"|"
    "\"insufficient_claim_content\"|\"source_not_found\", "
    "\"reason\": \"<short>\", \"source_value\": \"<the value the source actually "
    "supports, or null>\", \"text_value\": \"<str or null>\", \"other_value\": "
    "\"<str or null>\", \"other_source\": \"<str or null>\"}. mismatch = source "
    "contradicts; unsupported = not "
    "findable in the source; verified = grounded. A grounded qualitative finding "
    "is verified with cause qualitative_evidence; it does not require a numeric "
    "effect estimate."
)

_VALID_STATUSES = ("verified", "mismatch", "unsupported")
_MAX_RAW_RESPONSE_CHARS = 2_000
PROMPT_VERSION = "claim-verification-v5-analysis-in-brief"
_RESPONSE_FORMAT = {
    "type": "json_schema", "json_schema": {
        "name": "claim_verification", "strict": True,
        "schema": {
            "type": "object", "additionalProperties": False,
            "properties": {
                "status": {"type": "string", "enum": list(_VALID_STATUSES)},
                "cause": {"type": "string", "enum": [
                    "supported", "source_conflict", "model_error",
                    "missing_supplement", "qualitative_evidence",
                    "insufficient_claim_content", "source_not_found",
                ]},
                "reason": {"type": "string"},
                "source_value": {"type": ["string", "null"]},
                "text_value": {"type": ["string", "null"]},
                "other_value": {"type": ["string", "null"]},
                "other_source": {"type": ["string", "null"]},
            },
            "required": ["status", "cause", "reason", "source_value",
                         "text_value", "other_value", "other_source"],
        },
    },
}


def _json_object(text: str) -> dict[str, Any]:
    """Parse a model JSON object, tolerating fences and brief surrounding text."""
    cleaned = _strip_fences(text)
    try:
        value = json.loads(cleaned)
    except json.JSONDecodeError as first_error:
        start = cleaned.find("{")
        if start < 0:
            raise first_error
        value, _end = json.JSONDecoder().raw_decode(cleaned[start:])
    if not isinstance(value, dict):
        raise TypeError("verifier verdict is not a JSON object")
    return value


def _parse_verdict_response(raw: bytes) -> dict[str, Any]:
    data = json.loads(raw)
    content = data["choices"][0]["message"]["content"]
    if not isinstance(content, str):
        raise TypeError("verifier response content is not text")
    verdict = _json_object(content)
    status = verdict["status"]
    if status not in _VALID_STATUSES:
        raise ValueError(f"bad status: {status!r}")
    if "reason" not in verdict or not isinstance(verdict["reason"], str):
        raise TypeError("verifier verdict reason is not text")
    source_value = verdict.get("source_value")
    if source_value is not None and not isinstance(source_value, str):
        raise TypeError("verifier verdict source_value is not text or null")
    cause = verdict.get("cause")
    if cause is None:  # backward-compatible response from a v1 provider/mock
        cause = {"verified": "supported", "mismatch": "model_error",
                 "unsupported": "source_not_found"}[status]
    if cause not in {
        "supported", "source_conflict", "model_error", "missing_supplement",
        "qualitative_evidence", "insufficient_claim_content", "source_not_found",
    }:
        raise ValueError(f"bad cause: {cause!r}")
    if cause == "qualitative_evidence" and status == "unsupported":
        status = "verified"
    if status == "verified" and cause == "source_conflict":
        # A model's way of saying "verified, but the paper disagrees with itself".
        # The verdict is the status; a verified claim's cause is "supported".
        cause = "supported"
    return {"status": status, "cause": cause, "reason": verdict["reason"],
            "source_value": source_value,
            "disagreement": _disagreement(verdict),
            "_usage": data.get("usage") if isinstance(data, dict) else None}


def _disagreement(verdict: dict[str, Any]) -> dict[str, Any] | None:
    """The two printed numbers a verifier reported, as plain data, or None.
    Absent keys (an older reply) and rounding-only differences give None."""
    mark = source_disagreement(
        {name: verdict.get(name) for name in ("text_value", "other_value", "other_source")},
        noted_by="verifier")
    return mark.model_dump() if mark else None


def _raw_response_snippet(raw: bytes) -> str:
    text = raw.decode("utf-8", "replace")
    if len(text) <= _MAX_RAW_RESPONSE_CHARS:
        return text
    return text[:_MAX_RAW_RESPONSE_CHARS] + "…[truncated]"


def _request_verdict(post, headers, payload, *, model: str,
                     max_attempts: int, sleep, label: str):
    """Call and parse a verifier endpoint with a small, bounded retry budget."""
    if max_attempts < 1:
        raise ValueError("max_attempts must be at least 1")
    last_error = "unknown error"
    failure_type = "unknown_error"
    call_trace: list[dict[str, Any]] = []
    for attempt in range(1, max_attempts + 1):
        started = time.perf_counter()
        try:
            raw = post(_ENDPOINT, headers, payload)
        except (OSError, ValueError) as exc:
            last_error = f"network error: {exc}"
            failure_type = "network_error"
            call_trace.append({
                "attempt": attempt, "role": label, "outcome": failure_type,
                "error": str(exc)[:500], "raw_response": None,
                "latency_ms": round((time.perf_counter() - started) * 1000, 3),
                "prompt_version": PROMPT_VERSION,
            })
        else:
            snippet = _raw_response_snippet(raw)
            try:
                verdict = _parse_verdict_response(raw)
            except (json.JSONDecodeError, KeyError, IndexError, TypeError, ValueError) as exc:
                last_error = f"unparseable response: {exc}"
                failure_type = "parse_error"
                call_trace.append({
                    "attempt": attempt, "role": label, "outcome": failure_type,
                    "error": str(exc)[:500], "raw_response": snippet,
                    "latency_ms": round((time.perf_counter() - started) * 1000, 3),
                    "prompt_version": PROMPT_VERSION,
                })
            else:
                usage = verdict.pop("_usage", None)
                call_trace.append({
                    "attempt": attempt, "role": label, "outcome": "success",
                    "error": None, "raw_response": snippet,
                    "latency_ms": round((time.perf_counter() - started) * 1000, 3),
                    "prompt_version": PROMPT_VERSION,
                    "usage": usage,
                })
                verdict["_meta"] = {
                    "backend": "openrouter", "model": model,
                    "attempts": attempt, "failure_type": None,
                    "call_trace": call_trace,
                }
                return verdict
        if attempt < max_attempts:
            sleep(min(2 ** (attempt - 1), 4))
    raise VerifierUnreachable(
        f"{label} failed after {max_attempts} attempt(s): {last_error}",
        backend="openrouter", model=model, attempts=max_attempts,
        failure_type=failure_type, call_trace=call_trace,
    )


def _claim_brief(c: Claim) -> str:
    def f(x):
        return f"{x.label!r} (quote: {x.quote!r})" if x else "null"
    fn = c.finding
    finding = (f"{fn.effect} {fn.value} ci={fn.ci} (quote: {fn.quote!r})"
               if fn else "null")
    brief = (f"intervention={f(c.intervention)}\ncomparator={f(c.comparator)}\n"
             f"outcome={f(c.outcome)}\npopulation={f(c.population)}\nfinding={finding}")
    # The extractor keeps the subgroup or analysis set and the time window out of the
    # four labels (label rule 6) and writes them here. Without these two lines the
    # verifier could not tell a subgroup's result from the whole cohort's and called
    # correctly labelled subgroup results a mismatch (2026-12-19).
    attributes = c.estimate_attributes
    if attributes is not None and (attributes.analysis_population or attributes.time_frame):
        brief += (f"\nanalysis_population={attributes.analysis_population!r}"
                  f"\ntime_frame={attributes.time_frame!r}")
    # Which analysis the number is from, when the extractor named it (primary,
    # sensitivity, a named model). With the two lines above and not this one, the
    # verifier read "propensity score matched cohort" as the primary analysis and
    # rejected a correctly named complementary-model result (dev W2-03, 2026-12-19).
    if attributes is not None and attributes.analysis_id:
        brief += f"\nanalysis_id={attributes.analysis_id!r}"
    if c.grade is not None:
        g = c.grade
        brief += (f"\nGRADE: certainty={g.overall_certainty}; "
                  f"n_studies={g.n_studies}; n_participants={g.n_participants}")
    if c.rwe is not None:
        r = c.rwe
        cnt = r.counts
        brief += (f"\nRWE: data_source={r.data_source_name}; "
                  f"adjustment={r.confounding_adjustment_method}; "
                  f"n_events={cnt.n_events if cnt else None}")
    return brief


class OpenRouterClaimVerifier:
    def __init__(self, api_key: str, model: str,
                 post: Callable[[str, dict, bytes], bytes] = _default_post,
                 *, max_attempts: int = 2,
                 sleep: Callable[[float], None] = time.sleep):
        self._api_key = api_key
        self._model = model
        self._post = post
        self._max_attempts = max_attempts
        self._sleep = sleep

    def verify(self, claim: Claim, source_text: str | None) -> dict[str, Any]:
        context, context_error = claim_evidence_context(claim, source_text)
        if context_error:
            return {
                "status": "unsupported", "cause": "source_not_found",
                "reason": context_error, "source_value": None,
                "_meta": {
                    "backend": "deterministic_source_anchor", "model": None,
                    "attempts": 0, "failure_type": None,
                    "call_trace": [{
                        "attempt": 0, "role": "source_anchor", "outcome": "unsupported",
                        "error": context_error, "raw_response": None,
                        "latency_ms": 0, "prompt_version": PROMPT_VERSION,
                    }],
                },
            }
        user = (
            f"CLAIM:\n{_claim_brief(claim)}\n\n"
            f"SOURCE TEXT:\n{context}\n\n"
            "Verify the claim against the source as the specified JSON object."
        )
        payload = json.dumps({
            "model": self._model,
            "messages": [{"role": "system", "content": _SYSTEM},
                         {"role": "user", "content": user}],
            "temperature": 0,
            "response_format": _RESPONSE_FORMAT,
            "provider": {"require_parameters": True},
        }).encode()
        headers = {"Authorization": f"Bearer {self._api_key}",
                   "Content-Type": "application/json"}
        return _request_verdict(
            self._post, headers, payload, model=self._model,
            max_attempts=self._max_attempts,
            sleep=self._sleep, label="verifier",
        )
