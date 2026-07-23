"""Shared PICOS criteria + the intent-refine system prompt.

This is the single source of truth for what a good PICOS looks like. The Phase-0
interview guidance in the living-evidence skill and the `intent refine` LLM call
both work from these same criteria, so refining reuses the interview's framing
rather than inventing a second, divergent rubric.

Nothing here touches the network; the OpenRouter backend
(`agent/openrouter_intent.py`) imports `REFINE_SYSTEM` and issues the call.
"""
from __future__ import annotations

# The per-component rubric, lifted from the skill's Phase-0 PICOS interview.
PICOS_CRITERIA = """\
PICOS components a screening protocol must pin down:
- Population — who/what, made specific: the disease/condition, the relevant
  patient state, and (when it matters) the care setting or eligibility. Spell out
  a union boundary explicitly when both a diseased population and a general
  population-at-risk are in scope.
- Intervention — the specific agent or agent class (e.g. a named drug or a drug
  class), not a bare category like "treatment".
- Comparator — the specific contrast: an active comparator, placebo, non-user,
  usual care, or explicitly none. "Any/none" is an acceptable final answer.
- Outcome — the specific endpoint(s), and whether they are clinical or surrogate.
  Name the events, not just an outcome domain.
- Study design — the human study designs in scope (RCT, cohort, case-control,
  registry) and whether preclinical is included or excluded.

A component is too vague when it is a bare generic noun ("patients", "adults",
"a drug", "treatment", "outcomes") carrying no specific condition, agent, or
endpoint. Sharpen a generic population like "patients" into something operational,
e.g. "adults with type 2 diabetes or obesity eligible for GLP-1 RA therapy"."""

# System prompt for the refine call. Output contract is strict JSON so the
# tools-layer orchestrator can consume it without heuristics.
REFINE_SYSTEM = (
    "You are helping an evidence-synthesis analyst sharpen a vague PICOS into a "
    "screening protocol a relevance judge can apply consistently.\n\n"
    f"{PICOS_CRITERIA}\n\n"
    "Given the research question and the current (possibly vague) PICOS, do two "
    "things: (1) for each component that is genuinely underspecified, propose up "
    "to 3 distinct, concrete candidate wordings, each grounded in the research "
    "question — never invent scope the analyst did not imply — and each paired "
    "with a one-sentence reasoning explaining what that specific wording does "
    "differently (broader/narrower/different boundary) from the others. Omit a "
    "component entirely from `options` if it is already specific enough; propose "
    "fewer than 3 if you cannot find 3 genuinely distinct wordings. (2) separately, "
    "ask clarifying questions ONLY for things that are a real open decision rather "
    "than a wording choice (e.g. whether to include preclinical studies) — do not "
    "restate a wording choice as a question.\n\n"
    "Respond with ONLY a JSON object:\n"
    '{"clarifying_questions": ["<question>", ...], '
    '"options": {"population": [{"wording": "<candidate wording>", '
    '"reasoning": "<one sentence: what this wording does differently>"}, ...], '
    '"intervention": [...], "comparator": [...], "outcome": [...], '
    '"study_design": [...]}}. '
    "Include only the component keys you are actually proposing options for, and "
    "at most 3 option objects per component."
)
