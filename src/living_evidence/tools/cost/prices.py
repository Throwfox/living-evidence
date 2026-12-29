"""Model prices, used when a provider does not report what a call cost.

OpenRouter reports the cost of every call in its response, and that figure is
what the meter records. This table is the fallback for estimates made before a
run, and for responses that carry token counts but no cost.
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from living_evidence.tools.model_servers import served_models

# USD per million tokens (input, output). These are the rates OpenRouter charged
# in the project's October 2026 extraction runs, recovered from the recorded
# cost of each call. Override or extend them under "pricing" in config.json.
DEFAULT_PRICES: dict[str, tuple[float, float]] = {
    "anthropic/claude-haiku-4.5": (1.00, 5.00),
    "anthropic/claude-sonnet-4.6": (3.00, 15.00),
    "google/gemini-3-flash-preview": (0.50, 3.00),
    # The label and coding steps' default models, as listed by OpenRouter on
    # 2026-12-01.
    "openai/gpt-6-luna": (0.10, 0.50),
    "anthropic/claude-haiku-5.5": (0.10, 0.50),
    "openai/gpt-6.1-terra": (1.00, 5.00),
}

PriceTable = Mapping[str, tuple[float, float]]


def price_table(cfg: Mapping[str, Any] | None) -> dict[str, tuple[float, float]]:
    """Default prices, overridden by config: {"pricing": {"<model>":
    {"input_per_mtok": 1.0, "output_per_mtok": 5.0}}}. Bad entries are ignored.
    A model on a model server costs nothing unless a price is given for it."""
    table = {**DEFAULT_PRICES, **dict.fromkeys(served_models(cfg), (0.0, 0.0))}
    overrides = (cfg or {}).get("pricing")
    if isinstance(overrides, Mapping):
        for model, entry in overrides.items():
            if not isinstance(entry, Mapping):
                continue
            try:
                table[str(model)] = (float(entry["input_per_mtok"]),
                                     float(entry["output_per_mtok"]))
            except (KeyError, TypeError, ValueError):
                continue
    return table


def token_cost(model: str | None, prompt_tokens: float, completion_tokens: float,
               table: PriceTable) -> float | None:
    """Cost in USD of one call, or None when the model has no known price."""
    if not model or model not in table:
        return None
    per_input, per_output = table[model]
    return (prompt_tokens * per_input + completion_tokens * per_output) / 1_000_000
