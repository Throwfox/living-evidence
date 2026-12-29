"""The project budget for runs started from the web app.

A paid stage run from a page is refused when the project's budget is used up,
stops when it reaches what is left, and has its spend added to the project's
ledger, exactly as a command-line run does. With no budget set, the run is not
capped but its spend is still recorded.
"""
from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from fastapi import HTTPException

from living_evidence.tools.cost.meter import BudgetExceeded, CostMeter, metering_in_context
from living_evidence.tools.cost.prices import price_table
from living_evidence.tools.cost.session import total_spent
from living_evidence.tools.model_servers import served_models
from living_evidence.tools.state.io import load_state, save_state, state_path
from living_evidence.tools.step_names import step_title


@contextmanager
def project_budget(store: Path, cfg: Mapping[str, Any] | None, stage: str,
                   state=None) -> Iterator[CostMeter]:
    """Meter the model calls made inside the block against the project's budget.

    Pass `state` when the caller holds a ledger object it loaded before the run
    and will save afterwards: it is kept in step with what is written to disk,
    so that later save does not erase the spend recorded here.
    """
    cap = None
    if state_path(store).exists():
        ledger = load_state(store)
        if ledger.budget_usd is not None:
            spent = total_spent(ledger)
            cap = ledger.budget_usd - spent
            if cap <= 0:
                raise HTTPException(409, (
                    f"The project budget of ${ledger.budget_usd:.2f} is used up "
                    f"(${spent:.2f} spent), so {step_title(stage)} was not started. Raise it with: "
                    f"living-evidence budget --store {store} --set <USD>"))
    from living_evidence.tools.effective_settings import announce
    announce(stage, dict(cfg or {}), store=store)
    meter = CostMeter(cap_usd=cap, prices=price_table(cfg), served=served_models(cfg))
    try:
        with metering_in_context(meter):
            yield meter
    except BudgetExceeded as exc:
        # Raised between model calls. Turn it into an ordinary response here, in
        # the handler's own frame, so it never travels through the server.
        raise HTTPException(409, (
            f"{exc.reason}. {step_title(stage)} was stopped before the next model call. "
            "Raise the project budget to run it again.")) from None
    finally:
        if meter.to_record and state_path(store).exists():
            on_disk = load_state(store)
            total = round(on_disk.spend_usd.get(stage, 0.0) + meter.spent_usd, 6)
            on_disk.spend_usd[stage] = total
            save_state(on_disk, store)
            if state is not None:
                state.spend_usd[stage] = total
