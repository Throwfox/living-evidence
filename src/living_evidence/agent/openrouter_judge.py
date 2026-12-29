"""OpenRouter-backed FIND relevance judge (agent/ layer).

Implements the tools-layer `RelevanceJudge` Protocol with one bounded LLM call.
Network access is via an injected `post` callable so the judge is testable
offline. Any failure (network, non-2xx, unparseable, missing field) raises
`JudgeUnreachable` so the pipeline fails OPEN.
"""
from __future__ import annotations

import json
import time
import urllib.request
from collections.abc import Callable
from functools import partial

from living_evidence.agent.model_call import as_access, send_chat
from living_evidence.tools.find.relevance import JudgeUnreachable, coerce_protocol
from living_evidence.tools.schema.models import Relevance
from living_evidence.tools.sources.design import STUDY_CLASSES, STUDY_DESIGNS
from living_evidence.tools.cost.meter import metered_send
from living_evidence.tools.model_servers import ModelAccess

PROMPT_VERSION = "screening-v1"

_RESPONSE_FORMAT = {
    "type": "json_schema",
    "json_schema": {
        "name": "screening_verdict", "strict": True,
        "schema": {
            "type": "object", "additionalProperties": False,
            "properties": {
                "relevant": {"type": "boolean"},
                "confidence": {"type": "number", "minimum": 0, "maximum": 1},
                "reason": {"type": "string"},
                "study_class": {"type": ["string", "null"]},
                "study_design": {"type": ["string", "null"]},
            },
            "required": ["relevant", "confidence", "reason", "study_class", "study_design"],
        },
    },
}

_SYSTEM = (
    "You are a relevance screener for a living evidence-synthesis system. "
    "Given a screening protocol (research question, PICOS, and inclusion/"
    "exclusion criteria) and a study's title/abstract, decide whether the study "
    "meets the protocol. A study is on-topic if it satisfies the inclusion "
    "criteria and is not ruled out by an exclusion criterion; when criteria and "
    "the scope summary appear to conflict, the inclusion/exclusion criteria "
    "govern. Also classify the study design. "
    "Respond with ONLY a JSON object: "
    '{"relevant": <true|false>, "confidence": <0..1>, "reason": "<short reason>", '
    '"study_class": "<one of: interventional|observational|synthesis|'
    'preclinical_human|preclinical_animal|basic_invitro|non_research|null>", '
    '"study_design": "<optional subcategory e.g. rct|cohort|case_control|'
    'case_report|meta_analysis|systematic_review|narrative_review, or null>"}.'
)


TIMEOUT = 30                                   # seconds; a model server has its own in the settings


def _send(url: str, headers: dict[str, str], body: bytes, timeout: float = TIMEOUT) -> bytes:
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310
        return resp.read()


def _default_post(url: str, headers: dict[str, str], body: bytes, timeout: float = TIMEOUT) -> bytes:
    # Every real model call goes through the cost meter when one is active:
    # it refuses the call once a cap is reached and records what the call cost.
    return metered_send(partial(_send, timeout=timeout), url, headers, body)


def _strip_fences(text: str) -> str:
    t = text.strip()
    if t.startswith("```"):
        t = t[3:]
        if t.startswith("json"):
            t = t[4:]
        if t.endswith("```"):
            t = t[:-3]
    return t.strip()


class OpenRouterRelevanceJudge:
    def __init__(self, api_key: str | ModelAccess, model: str,
                 post: Callable[[str, dict, bytes], bytes] = _default_post):
        self._access = as_access(api_key)
        self._model = model
        self._backend = self._access.backend(model)
        self._post = post
        self.last_trace: list[dict] = []

    def judge(self, query: str, scope: "ScreeningProtocol | str | None",
              title: str | None, abstract: str | None, *,
              prior_decisions: dict[str, object] | None = None) -> Relevance:
        proto = coerce_protocol(scope)
        rendered = proto.render() if proto else ""
        target = (proto.label if proto else "") or query
        protocol_block = rendered or target
        adjudication = (
            "\n\nPrior reviewer decisions to adjudicate:\n"
            + json.dumps(prior_decisions, ensure_ascii=False, sort_keys=True)
            if prior_decisions else ""
        )
        question = (
            "Adjudicate the prior reviewer decisions against the screening protocol."
            if prior_decisions else "Does this study meet the screening protocol?"
        )
        user = (
            f"Screening protocol:\n{protocol_block}\n\n"
            f"Search scope:\n{query or '(none)'}\n\n"
            f"Title: {title or '(no title)'}\n"
            f"Abstract: {abstract or '(no abstract)'}"
            f"{adjudication}\n\n{question}"
        )
        payload = {
            "model": self._model,
            "messages": [
                {"role": "system", "content": _SYSTEM},
                {"role": "user", "content": user},
            ],
            "temperature": 0,
            "response_format": _RESPONSE_FORMAT,
            "provider": {"require_parameters": True},
        }
        started = time.perf_counter()
        try:
            raw = send_chat(self._post, self._access, payload)
        except (OSError, ValueError) as exc:
            self.last_trace = [{
                "role": "reviewer", "backend": self._backend, "model": self._model,
                "prompt_version": PROMPT_VERSION, "outcome": "network_error",
                "latency_ms": round((time.perf_counter() - started) * 1000, 3),
                "error": str(exc)[:500], "output": None,
            }]
            raise JudgeUnreachable(f"network error: {exc}") from exc

        try:
            data = json.loads(raw)
            content = data["choices"][0]["message"]["content"]
            if not isinstance(content, str):
                raise TypeError("judge response content is not text")
            verdict = json.loads(_strip_fences(content))
            relevant = verdict["relevant"]   # KeyError -> unreachable (fail-open)
            if not isinstance(relevant, bool):
                raise ValueError(f"non-boolean 'relevant' value: {relevant!r}")
            confidence = verdict["confidence"]
            if (isinstance(confidence, bool)
                    or not isinstance(confidence, (int, float))
                    or not 0 <= confidence <= 1):
                raise ValueError(f"invalid 'confidence' value: {confidence!r}")
            reason = verdict["reason"]
            if not isinstance(reason, str):
                raise TypeError("judge verdict reason is not text")
        except (json.JSONDecodeError, KeyError, IndexError, TypeError, ValueError) as exc:
            self.last_trace = [{
                "role": "reviewer", "backend": self._backend, "model": self._model,
                "prompt_version": PROMPT_VERSION, "outcome": "parse_error",
                "latency_ms": round((time.perf_counter() - started) * 1000, 3),
                "error": str(exc)[:500], "output": raw.decode("utf-8", "replace")[:2000],
            }]
            raise JudgeUnreachable(f"unparseable judge response: {exc}") from exc

        raw_class = verdict.get("study_class")
        study_class = raw_class if (raw_class and raw_class in STUDY_CLASSES) else None
        raw_design = verdict.get("study_design")
        study_design = raw_design if (raw_design and raw_design in STUDY_DESIGNS) else None

        trace = [{
            "role": "reviewer", "backend": self._backend, "model": self._model,
            "prompt_version": PROMPT_VERSION, "outcome": "success",
            "latency_ms": round((time.perf_counter() - started) * 1000, 3),
            "error": None, "output": verdict,
        }]
        self.last_trace = trace
        return Relevance(
            relevant=bool(relevant),
            confidence=float(confidence),
            reason=reason,
            judged_against=target,  # concise label, not the full render
            study_class=study_class,
            study_design=study_design,
            backend=self._backend, model=self._model,
            prompt_version=PROMPT_VERSION, decision_trace=trace,
        )
