"""OpenRouter-backed FIND relevance judge (agent/ layer).

Implements the tools-layer `RelevanceJudge` Protocol with one bounded LLM call.
Network access is via an injected `post` callable so the judge is testable
offline. Any failure (network, non-2xx, unparseable, missing field) raises
`JudgeUnreachable` so the pipeline fails OPEN.
"""
from __future__ import annotations

import json
import urllib.request
from collections.abc import Callable

from living_evidence.tools.find.relevance import JudgeUnreachable, coerce_protocol
from living_evidence.tools.schema.models import Relevance
from living_evidence.tools.sources.design import STUDY_CLASSES, STUDY_DESIGNS

_ENDPOINT = "https://openrouter.ai/api/v1/chat/completions"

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


def _default_post(url: str, headers: dict[str, str], body: bytes) -> bytes:
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=30) as resp:  # noqa: S310
        return resp.read()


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
    def __init__(self, api_key: str, model: str,
                 post: Callable[[str, dict, bytes], bytes] = _default_post):
        self._api_key = api_key
        self._model = model
        self._post = post

    def judge(self, query: str, scope: "ScreeningProtocol | str | None",
              title: str | None, abstract: str | None) -> Relevance:
        proto = coerce_protocol(scope)
        rendered = proto.render() if proto else ""
        target = (proto.label if proto else "") or query
        protocol_block = rendered or target
        user = (
            f"Screening protocol:\n{protocol_block}\n\n"
            f"Title: {title or '(no title)'}\n"
            f"Abstract: {abstract or '(no abstract)'}\n\n"
            "Does this study meet the screening protocol?"
        )
        payload = json.dumps({
            "model": self._model,
            "messages": [
                {"role": "system", "content": _SYSTEM},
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
            raise JudgeUnreachable(f"network error: {exc}") from exc

        try:
            data = json.loads(raw)
            content = data["choices"][0]["message"]["content"]
            verdict = json.loads(_strip_fences(content))
            relevant = verdict["relevant"]   # KeyError -> unreachable (fail-open)
            if not isinstance(relevant, bool):
                raise JudgeUnreachable(f"non-boolean 'relevant' value: {relevant!r}")
        except (json.JSONDecodeError, KeyError, IndexError, TypeError) as exc:
            raise JudgeUnreachable(f"unparseable judge response: {exc}") from exc

        raw_class = verdict.get("study_class")
        study_class = raw_class if (raw_class and raw_class in STUDY_CLASSES) else None
        raw_design = verdict.get("study_design")
        study_design = raw_design if (raw_design and raw_design in STUDY_DESIGNS) else None

        return Relevance(
            relevant=bool(relevant),
            confidence=verdict.get("confidence"),
            reason=verdict.get("reason"),
            judged_against=target,  # concise label, not the full render
            study_class=study_class,
            study_design=study_design,
        )
