"""OpenRouter-backed headline-fidelity judge (agent/ layer).

`judge`: the study title + abstract + its full-text claims -> the statements they
make, each with its kind; a result is mapped to claim ids and gets a verdict
(supported|overclaim|unsupported|caveat_omitted) and a rationale. `locate`: for the
results no claim backs, whether the paper itself reports them. Network via an
injected `post` (testable offline). Network failure raises FidelityUnreachable
(fail-open); an unparseable body returns None.
"""
from __future__ import annotations

import json
from collections.abc import Callable

from living_evidence.agent.openrouter_judge import _default_post, _strip_fences
from living_evidence.tools.fidelity.judge import FidelityUnreachable

_ENDPOINT = "https://openrouter.ai/api/v1/chat/completions"

_SYSTEM = """You audit whether a study's title and abstract are faithful to what the study found, for a living evidence synthesis. You get the title, the abstract, and the list of FINDINGS extracted from the full text. Use the study's own population, interventions and outcomes; do not assume a disease area or treatment.

1. Split the title and abstract into their distinct statements. State the same thing once.

2. Give each statement a kind:
- "result": what this study found about an effect, an association or a difference between groups, or that there was none, including the authors' conclusion that a treatment raises, lowers or does not change a risk.
- "sample": who or what was studied: sample size, demographics, how many events or reports there were, follow-up, data source, design.
- "other": background, earlier literature, the aim or a hypothesis, mechanisms, limitations, what clinicians should do, calls for more research, opinions on what the results mean for practice.
Only a "result" gets a verdict.

3. Mark "main": true on each result that answers the study's main question (its primary outcome and comparison, or the conclusion drawn from it). Usually one to three statements; false on all others.

4. Map each result to the ids of the findings that bear on it. Use only ids from the list; never invent one. Each finding gives its time window (time), the analysis it comes from (analysis) and who was analysed (in) where known: use them for statements about a period of follow-up, a latency, sensitivity or subgroup analysis.

5. Give each result one verdict:
- "supported": the findings bear it out, in direction and size.
- "overclaim": findings on it exist, but it is stronger than they are (a larger effect, more certainty, a wider population or outcome), or they point the other way.
- "caveat_omitted": the findings bear it out, but it leaves out something in the findings that changes how it should be read, such as an effect seen only in a subgroup or a null primary result.
- "unsupported": no finding in the list reports this result.
In "rationale" give the reason in one or two plain sentences, with the numbers that matter.

A statement of kind "sample" or "other" needs only "text" and "kind"; leave out its other fields.

Respond with ONLY a JSON object: {"headline_claims": [{"text": str, "kind": "result"|"sample"|"other", "main": bool, "effect": str|null, "direction": str|null, "population": str|null, "outcome": str|null, "mapped_claim_ids": [str], "verdict": str|null, "rationale": str}]}"""

_LOCATE_SYSTEM = """You get numbered statements of results from a paper's abstract, and the paper's text. For each statement say how the paper itself reports that result, outside its title and abstract:
- "numbers": the text, a table or the text read from a figure prints a number for this result: an estimate, an interval, a P value, or the event counts of the groups compared.
- "words": the text reports this result, but prints no number for it. It may point to a figure, a table or a supplement for the numbers: "(Figure 3; Table S5)" is a pointer, not a number.
- "absent": the text does not report this result.
A general remark in the discussion is not enough when the statement is about a specific group, period or comparison.

For "numbers" and "words" copy into "quote" one passage of at most 300 characters that reports the result, exactly as it stands in the text, character for character, with no ellipsis. For "numbers" the passage must hold the number. Never copy it from the title or the abstract. For "absent" quote is null. In "rationale" say in one plain sentence what you found, and name the table, figure or supplement if there is one.

Respond with ONLY a JSON object: {"statements": [{"n": int, "reported": "numbers"|"words"|"absent", "quote": str|null, "rationale": str}]}"""


def _claims_brief(claims: list[dict]) -> str:
    lines = []
    for c in claims:
        ci = c.get("ci")
        ci_s = f" CI {ci}" if ci else ""
        details = "".join(f" {name}={c[key]}" for name, key in (
            ("time", "time_frame"), ("analysis", "analysis"), ("in", "analysis_population"))
            if c.get(key))
        lines.append(
            f"- {c.get('claim_id')}: P={c.get('population')} I={c.get('intervention')} "
            f"C={c.get('comparator')} O={c.get('outcome')} | "
            f"{c.get('effect')}={c.get('value')}{ci_s} dir={c.get('direction')}"
            f"{' |' + details if details else ''}")
    return "\n".join(lines) or "(no findings)"


def _judge_prompt(title: str, abstract: str, claims: list[dict]) -> str:
    return (f"TITLE: {title}\n\nABSTRACT: {abstract}\n\n"
            f"FINDINGS:\n{_claims_brief(claims)}\n\nReturn the JSON object.")


def prompt_chars(title: str, abstract: str, claims: list[dict]) -> int:
    """How much one check sends, for the estimate."""
    return len(_SYSTEM) + len(_judge_prompt(title, abstract, claims))


class OpenRouterFidelityJudge:
    def __init__(self, api_key: str, model: str,
                 post: Callable[[str, dict, bytes], bytes] = _default_post):
        self._api_key = api_key
        self._model = model
        self._post = post

    def _ask(self, system: str, user: str) -> dict | None:
        """The reply's JSON object, None when it is unusable. Raises
        FidelityUnreachable when the network fails."""
        payload = json.dumps({
            "model": self._model,
            "messages": [{"role": "system", "content": system},
                         {"role": "user", "content": user}],
            "temperature": 0,
        }).encode()
        headers = {"Authorization": f"Bearer {self._api_key}",
                   "Content-Type": "application/json"}
        try:
            raw = self._post(_ENDPOINT, headers, payload)
        except (OSError, ValueError) as exc:
            raise FidelityUnreachable(f"network error: {exc}") from exc
        try:
            out = json.loads(_strip_fences(json.loads(raw)["choices"][0]["message"]["content"]))
        except (ValueError, KeyError, IndexError, TypeError, AttributeError):
            return None
        return out if isinstance(out, dict) else None

    def judge(self, title: str, abstract: str, claims: list[dict]) -> dict | None:
        out = self._ask(_SYSTEM, _judge_prompt(title, abstract, claims))
        if out is None or not isinstance(out.get("headline_claims"), list):
            return None
        return {"headline_claims": [h for h in out["headline_claims"] if isinstance(h, dict)],
                "fetched": out.get("fetched")}

    def locate(self, statements: list[str], paper: str) -> list[dict] | None:
        numbered = "\n".join(f"{n}. {text}" for n, text in enumerate(statements, 1))
        out = self._ask(_LOCATE_SYSTEM, f"STATEMENTS:\n{numbered}\n\nPAPER:\n{paper}\n\n"
                                        "Return the JSON object.")
        if out is None or not isinstance(out.get("statements"), list):
            return None
        return [entry for entry in out["statements"] if isinstance(entry, dict)]
