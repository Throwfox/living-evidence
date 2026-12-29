"""Estimating what an extraction run will cost before it starts.

The numbers are averages recorded on this project's own runs: the GLP-1 and
cancer extractions of October 2026 (193 chunks of full text, 1,672 verified
claims, about $82 in all). They are estimates. Models differ in how much they
write, papers differ in how much they report, and a failed call that is retried
is paid for twice; the "high" figure allows for that.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from living_evidence.tools.cost.prices import PriceTable, token_cost

# Average chunk size, in characters, of the runs the token figures come from.
REFERENCE_CHUNK_CHARS = 10_216
# Average (prompt tokens, completion tokens) per call, by role, at that chunk size.
_PER_CHUNK = {
    "extractor_a": (4_541, 9_487),
    "extractor_b": (4_366, 2_170),
    "judge": (24_479, 12_144),          # reconciles the two extractions
}
# Verification runs once per extracted claim: two checks, and a judge when they disagree.
CLAIMS_PER_CHUNK = 8.8
_PER_VERIFIER_CALL = (3_090, 133)
_PER_VERIFY_JUDGE_CALL = (3_277, 141)
VERIFY_JUDGE_RATE = 0.117
# Actual spend on the largest recorded run was 1.2 times what these averages
# predict, because of retries; 1.5 leaves room above that.
HIGH_FACTOR = 1.5
_MIN_SCALE = 0.3   # even a very short chunk carries the full instructions

# Extraction with a study context card (2026-12-15). Not yet measured on a full
# run: the extractor factor is the November 2026 pilot's (three papers, $0.76 ->
# $1.35 with the card and label rules); the decisions-only judge's output is an
# assumption to replace with the 5-paper pilot's measurement.
CONTEXT_EXTRACTOR_FACTOR = 1.8
_DECISION_JUDGE_COMPLETION = 1_500
_CONTEXT_CALL = (450, 700)        # card call: instructions, then output tokens
_CHARS_PER_TOKEN = 4
DECISION_BASIS = ("decisions-only judge: output assumed about 1,500 tokens per chunk "
                  "(not yet measured)")
CONTEXT_BASIS = ("study context card: one call per study; extractors x1.8 as in the "
                 "November 2026 pilot")

BASIS = ("averages recorded on this project's October 2026 extraction runs "
         "(193 chunks, 1,672 verified claims); high = expected x 1.5 to allow for retries")


def _scale(chunk_chars: Sequence[int]) -> float:
    return sum(max(_MIN_SCALE, chars / REFERENCE_CHUNK_CHARS) for chars in chunk_chars)


def estimate_extraction(chunk_chars: Sequence[int], models: Mapping[str, str],
                        prices: PriceTable, *, verify: bool = True,
                        verify_chunk_chars: Sequence[int] | None = None,
                        context_chars: Sequence[int] = (),
                        judge_mode: str = "rewrite",
                        study_context: bool = False) -> dict[str, Any]:
    """Planned calls and estimated cost for extracting the given chunks.

    `chunk_chars` holds the size of every chunk that would be sent to the
    extraction models. `verify_chunk_chars` holds every chunk whose claims
    would be verified; it defaults to the same chunks, and is larger when some
    chunks are already cached, because verification is not cached. `models`
    maps extractor_a, extractor_b, judge, verifier_a, verifier_b and
    verify_judge to model ids, and study_context when cards are written.
    `context_chars` holds the source size of each study context card to write;
    `judge_mode` "decisions" uses the smaller decisions-only judge output.
    """
    n = len(chunk_chars)
    scale = _scale(chunk_chars)
    verify_scale = _scale(chunk_chars if verify_chunk_chars is None else verify_chunk_chars)
    total = 0.0
    unpriced: set[str] = set()

    def add(role: str, calls: float, tokens: tuple[float, float]) -> None:
        nonlocal total
        if not calls:
            return
        model = models.get(role)
        cost = token_cost(model, tokens[0] * calls, tokens[1] * calls, prices)
        if cost is None:
            unpriced.add(str(model))
        else:
            total += cost

    for role, tokens in _PER_CHUNK.items():
        if role == "judge" and judge_mode == "decisions":
            tokens = (tokens[0], _DECISION_JUDGE_COMPLETION)
        elif role != "judge" and study_context:
            tokens = (tokens[0] * CONTEXT_EXTRACTOR_FACTOR,
                      tokens[1] * CONTEXT_EXTRACTOR_FACTOR)
        add(role, scale, tokens)
    for chars in context_chars:
        add("study_context", 1, (_CONTEXT_CALL[0] + chars / _CHARS_PER_TOKEN,
                                 _CONTEXT_CALL[1]))
    verification_calls = 0.0
    if verify and verify_scale:
        claims = CLAIMS_PER_CHUNK * verify_scale
        add("verifier_a", claims, _PER_VERIFIER_CALL)
        add("verifier_b", claims, _PER_VERIFIER_CALL)
        add("verify_judge", claims * VERIFY_JUDGE_RATE, _PER_VERIFY_JUDGE_CALL)
        verification_calls = claims * (2 + VERIFY_JUDGE_RATE)

    return {
        "calls": {
            "extractor_a": n, "extractor_b": n, "reconciliation_judge": n,
            **({"study_context": len(context_chars)} if study_context else {}),
            "verification_estimated": round(verification_calls),
        },
        "expected_usd": round(total, 2),
        "high_usd": round(total * HIGH_FACTOR, 2),
        "unpriced_models": sorted(unpriced),
        "basis": "; ".join([BASIS,
                            *([DECISION_BASIS] if judge_mode == "decisions" else []),
                            *([CONTEXT_BASIS] if study_context else [])]),
    }


# Screening: two reviewer calls per record, and the tiebreaker on about a quarter
# of them. Tokens per call recorded on this project's fracture search (24 records,
# 41 calls, $0.11); the frozen protocol, title and abstract dominate the prompt.
_SCREEN_CALL = (2_200, 300)
_TIEBREAK_RATE = 0.25
SCREENING_BASIS = ("two reviewer calls per record and a tiebreaker on about a quarter, "
                   "tokens as recorded on this project's searches; records rejected by "
                   "design before screening cost nothing, so this is an upper bound")
# The completeness check: one call per study with a number that code cannot match alone
# (title, abstract, those numbers and the study's findings). Calibrated on the 2026-12-26 run
# of the check before it: lists of findings are ids and numbers, about 2 characters a token.
_CHECK_CHARS_PER_TOKEN, _ANSWER_TOKENS, _ANSWER_TOKENS_PER_NUMBER = 2, 60, 110
# Before an extraction the findings are not known: of the 109 studies of the 2026-12-26 run
# one had 34 findings of 430 characters on average. Its 12 studies with a number printed
# without its interval were all asked about, and one other.
_CHECK_INSTRUCTIONS, _FINDINGS_PER_STUDY, _CHARS_PER_FINDING = 1_600, 34, 430
FIDELITY_BASIS = ("one call per study with a number printed without its interval or without a matching "
                  "finding; the other studies are compared without a model, at no cost")


def estimate_screening(n_records: int, models: Mapping[str, str],
                       prices: PriceTable) -> dict[str, Any]:
    """What screening `n_records` search results would cost, at most.

    `models` maps reviewer_a, reviewer_b and tiebreaker to model ids."""
    calls = ((models.get("reviewer_a"), n_records), (models.get("reviewer_b"), n_records),
             (models.get("tiebreaker"), n_records * _TIEBREAK_RATE))
    total, unpriced = 0.0, set()
    for model, count in calls:
        cost = token_cost(model, _SCREEN_CALL[0] * count, _SCREEN_CALL[1] * count, prices)
        if cost is None:
            unpriced.add(str(model))
        else:
            total += cost
    per_record = total / n_records if n_records else 0.0
    return {"records": n_records, "calls": round(n_records * (2 + _TIEBREAK_RATE)),
            "expected": round(total, 4), "high": round(total * HIGH_FACTOR, 4),
            "per_record": round(per_record, 6), "unpriced_models": sorted(unpriced),
            "basis": SCREENING_BASIS}


def estimate_fidelity(n_studies: int, model: str, prices: PriceTable, *,
                      prompt_chars: int, numbers: int) -> dict[str, Any]:
    """What asking about `numbers` numbers of `n_studies` studies would cost. `prompt_chars`
    are the characters of all those calls."""
    cost = token_cost(model, prompt_chars / _CHECK_CHARS_PER_TOKEN,
                      _ANSWER_TOKENS * n_studies + _ANSWER_TOKENS_PER_NUMBER * numbers, prices)
    unpriced, total = cost is None and n_studies > 0, cost or 0.0
    return {"calls": n_studies, "expected": round(total, 4), "high": round(total * HIGH_FACTOR, 4),
            "unpriced_models": [str(model)] if unpriced else [], "basis": FIDELITY_BASIS}


def estimate_check(work: Sequence[Mapping[str, int]], model: str, prices: PriceTable) -> dict[str, Any]:
    """What checking studies against their abstracts costs right after their extraction.

    `work` holds, for each study, the `chars` of its title and abstract, how many `numbers`
    it prints, and how many of them stand `without_interval`. Those always need a call. The
    others need one only where the extraction missed them, so the high figure counts a call
    for every study that prints a number."""
    def cost(studies: list[Mapping[str, int]], asked: str) -> float | None:
        chars = sum(_CHECK_INSTRUCTIONS + study["chars"] + _FINDINGS_PER_STUDY * _CHARS_PER_FINDING for study in studies)
        return token_cost(model, chars / _CHECK_CHARS_PER_TOKEN, _ANSWER_TOKENS * len(studies)
                          + _ANSWER_TOKENS_PER_NUMBER * sum(study[asked] for study in studies), prices)
    sure = [study for study in work if study["without_interval"]]
    possible = [study for study in work if study["numbers"]]
    expected, high = cost(sure, "without_interval"), cost(possible, "numbers")
    return {"calls": len(sure), "expected": expected or 0.0, "high": (high or 0.0) * HIGH_FACTOR,
            "unpriced_models": [str(model)] if possible and high is None else []}
