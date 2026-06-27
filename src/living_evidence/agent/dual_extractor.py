"""Dual-extractor + judge reconciliation for EXTRACT (the /lit-extract pattern).

Two independent extractors (different model families) each draft claims; a third,
more-capable Judge LLM adjudicates — merging same-(outcome x population) claims
and resolving per-field conflicts. Human review comes only AFTER all three: any
field the judge cannot confidently resolve (or that is low-confidence) is listed
in the claim's `_review`, which the pipeline turns into a needs_review flag.

Implements the tools-layer ClaimExtractor Protocol, so the pipeline is unchanged.
Fail-OPEN: if a reviewer is unreachable it propagates (caller keeps the study
unextracted); if only the judge is unreachable we fall back to extractor A's
drafts with every field flagged for review (data kept, human alerted).
"""
from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from living_evidence.agent.openrouter_extractor import (
    OpenRouterClaimExtractor, _ENDPOINT, _MAX_TEXT_CHARS,
)
from living_evidence.agent.openrouter_judge import _default_post, _strip_fences
from living_evidence.tools.extract.extractor import ExtractorUnreachable

_JUDGE_SYSTEM = (
    "You are adjudicating two independent extractions (A and B) of claims from a "
    "paper on GLP-1 receptor agonists and cancer. Produce the FINAL reconciled "
    "list of claims (grain = one outcome x population). Merge A's and B's claims "
    "that describe the same outcome x population. For each field pick the better-"
    "grounded value — prefer the value whose verbatim quote actually appears in "
    "the paper text. Keep the same JSON object shape as the inputs. If A and B "
    "disagree on a field and you cannot confidently resolve it, still emit your "
    "best value but add that field's name to a `_review` array on the claim; also "
    "add a field name to `_review` when its confidence is low. DROP any claim "
    "whose finding is an effect estimate the paper attributes to ANOTHER cited "
    "study (literature reviewed in the intro/background/discussion) rather than a "
    "result THIS study produced; for a case report keep only the case "
    "observation. Respond with ONLY a JSON array of the reconciled claim objects, "
    "each including `_review` (possibly empty)."
)


class DualExtractorReconciler:
    def __init__(self, api_key: str, a_model: str, b_model: str, judge_model: str,
                 post: Callable[[str, dict, bytes], bytes] = _default_post):
        self._a = OpenRouterClaimExtractor(api_key, a_model, post=post)
        self._b = OpenRouterClaimExtractor(api_key, b_model, post=post)
        self._api_key = api_key
        self._judge_model = judge_model
        self._post = post

    def extract(self, full_text: str | None, scope: str | None,
                title: str | None, study_type: str | None = None) -> list[dict[str, Any]]:
        # Reviewer ExtractorUnreachable propagates -> pipeline fails OPEN.
        drafts_a = self._a.extract(full_text, scope, title, study_type=study_type)
        drafts_b = self._b.extract(full_text, scope, title, study_type=study_type)
        try:
            return self._judge(full_text, scope, title, drafts_a, drafts_b)
        except ExtractorUnreachable:
            # Judge down: keep A's drafts but flag every field for human review.
            return [{**d, "_review": _all_field_names(d)} for d in drafts_a]

    def _judge(self, full_text, scope, title, drafts_a, drafts_b) -> list[dict[str, Any]]:
        text = (full_text or "")[:_MAX_TEXT_CHARS]
        user = (
            f"Scope: {scope or '(none)'}\n\nTitle: {title or '(no title)'}\n\n"
            f"Paper text:\n{text or '(no text)'}\n\n"
            f"Extractor A claims:\n{json.dumps(drafts_a)}\n\n"
            f"Extractor B claims:\n{json.dumps(drafts_b)}\n\n"
            "Reconcile into the final JSON array."
        )
        payload = json.dumps({
            "model": self._judge_model,
            "messages": [
                {"role": "system", "content": _JUDGE_SYSTEM},
                {"role": "user", "content": user},
            ],
            "temperature": 0,
        }).encode()
        headers = {"Authorization": f"Bearer {self._api_key}",
                   "Content-Type": "application/json"}
        try:
            raw = self._post(_ENDPOINT, headers, payload)
        except (OSError, ValueError) as exc:
            raise ExtractorUnreachable(f"judge network error: {exc}") from exc
        try:
            data = json.loads(raw)
            content = data["choices"][0]["message"]["content"]
            final = json.loads(_strip_fences(content))
        except (json.JSONDecodeError, KeyError, IndexError, TypeError) as exc:
            raise ExtractorUnreachable(f"unparseable judge response: {exc}") from exc
        if not isinstance(final, list):
            raise ExtractorUnreachable("judge did not return a JSON array")
        return [d for d in final if isinstance(d, dict)]


def _all_field_names(draft: dict[str, Any]) -> list[str]:
    return [k for k in draft.keys() if not k.startswith("_")]
