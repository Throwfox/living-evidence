"""Cost accounting for one command-line run.

`begin` turns on a meter whose cap is the smaller of `--max-cost` and what is
left of the project's budget; `end` turns it off and adds what was spent to the
project's ledger, so the total survives across runs and shows in `status`.
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

from living_evidence.tools.config import load_config
from living_evidence.tools.cost.meter import CostMeter, activate, deactivate
from living_evidence.tools.cost.prices import price_table
from living_evidence.tools.model_servers import served_models
from living_evidence.tools.step_names import command_name


def total_spent(state) -> float:
    return float(sum(state.spend_usd.values()))


def add_spend(store: str | Path, step: str, usd: float) -> float:
    """Add what a run cost to the project's ledger; the step's new total. No spend is
    lost when two runs end at the same moment."""
    from living_evidence.tools.state.io import load_state, save_state, state_lock
    with state_lock:
        state = load_state(store)
        total = state.spend_usd[step] = round(state.spend_usd.get(step, 0.0) + usd, 6)
        save_state(state, store)
    return total


class CostSession:
    def __init__(self) -> None:
        self.meter: CostMeter | None = None
        self._store: Path | None = None
        self.command: str | None = None

    def begin(self, args) -> dict[str, Any] | None:
        """Start metering. Returns an error payload when the command must not start."""
        from living_evidence.tools.state.io import load_state, state_path
        self.command = getattr(args, "command", None)
        store = getattr(args, "store", None)
        self._store = Path(store) if isinstance(store, str) else None
        cap = getattr(args, "max_cost", None)
        if cap is not None and cap < 0:
            return {"error": "--max-cost must be zero or more"}
        # A command that takes --max-cost is one that pays for model calls.
        pays = hasattr(args, "max_cost") and not getattr(args, "dry_run", False)

        if self._store is not None and state_path(self._store).exists():
            try:
                state = load_state(self._store)
            except ValueError:
                state = None  # the command itself reports a corrupt ledger
            if state is not None and state.budget_usd is not None:
                spent = total_spent(state)
                remaining = state.budget_usd - spent
                if pays and remaining <= 0:
                    return {"error": (
                        f"project budget of ${state.budget_usd:.2f} is used up "
                        f"(${spent:.2f} spent). Raise it with: "
                        f"living-evidence budget --store {self._store} --set <USD>")}
                cap = remaining if cap is None else min(cap, remaining)

        try:
            cfg = load_config(getattr(args, "config", "") or "")
        except (ValueError, OSError):
            cfg = {}
        self.meter = CostMeter(cap_usd=cap, prices=price_table(cfg), served=served_models(cfg))
        activate(self.meter)
        return None

    def end(self) -> None:
        """Stop metering and add this run's spend to the project's ledger."""
        from living_evidence.tools.state.io import state_path
        meter, self.meter = self.meter, None
        deactivate()
        if meter is None or not meter.to_record:
            return
        label = self.command or "other"
        print(f"cost: ${meter.spent_usd:.2f} for this run ({command_name(label)}, "
              f"{meter.calls} model calls)", file=sys.stderr)
        if self._store is None or not state_path(self._store).exists():
            return
        try:
            add_spend(self._store, label, meter.spent_usd)
        except ValueError:
            return
