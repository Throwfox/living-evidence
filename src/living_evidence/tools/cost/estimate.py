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

BASIS = ("averages recorded on this project's October 2026 extraction runs "
         "(193 chunks, 1,672 verified claims); high = expected x 1.5 to allow for retries")


def _scale(chunk_chars: Sequence[int]) -> float:
    return sum(max(_MIN_SCALE, chars / REFERENCE_CHUNK_CHARS) for chars in chunk_chars)


def estimate_extraction(chunk_chars: Sequence[int], models: Mapping[str, str],
                        prices: PriceTable, *, verify: bool = True,
                        verify_chunk_chars: Sequence[int] | None = None) -> dict[str, Any]:
    """Planned calls and estimated cost for extracting the given chunks.

    `chunk_chars` holds the size of every chunk that would be sent to the
    extraction models. `verify_chunk_chars` holds every chunk whose claims
    would be verified; it defaults to the same chunks, and is larger when some
    chunks are already cached, because verification is not cached. `models`
    maps extractor_a, extractor_b, judge, verifier_a, verifier_b and
    verify_judge to model ids.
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
        add(role, scale, tokens)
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
            "verification_estimated": round(verification_calls),
        },
        "expected_usd": round(total, 2),
        "high_usd": round(total * HIGH_FACTOR, 2),
        "unpriced_models": sorted(unpriced),
        "basis": BASIS,
    }


# Screening: two reviewer calls per record, and the tiebreaker on about a quarter
# of them. Tokens per call recorded on this project's fracture search (24 records,
# 41 calls, $0.11); the frozen protocol, title and abstract dominate the prompt.
_SCREEN_CALL = (2_200, 300)
_TIEBREAK_RATE = 0.25
SCREENING_BASIS = ("two reviewer calls per record and a tiebreaker on about a quarter, "
                   "tokens as recorded on this project's searches; records rejected by "
                   "design before screening cost nothing, so this is an upper bound")
# Fidelity: one call per study with findings (title, abstract and its claims).
_FIDELITY_CALL = (6_000, 1_500)
FIDELITY_BASIS = "one call per study with findings, tokens as recorded on this project's runs"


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


def estimate_fidelity(n_studies: int, model: str, prices: PriceTable) -> dict[str, Any]:
    """What the fidelity check of `n_studies` studies would cost."""
    cost = token_cost(model, _FIDELITY_CALL[0] * n_studies, _FIDELITY_CALL[1] * n_studies, prices)
    total = cost or 0.0
    return {"calls": n_studies, "expected": round(total, 4), "high": round(total * HIGH_FACTOR, 4),
            "unpriced_models": [] if cost is not None else [str(model)],
            "basis": FIDELITY_BASIS}
