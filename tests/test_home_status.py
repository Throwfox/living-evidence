from living_evidence.tools.state.ledger import (
    PhaseState,
    PhaseStatus,
    Picos,
    Protocol,
    new_state,
)
from living_evidence.webapp.routes.home import _project_status


def test_home_status_accepts_technical_normalization_completion():
    state = new_state("demo", now="2026-10-27T00:00:00Z")
    state.protocol = Protocol(
        research_question="Does treatment affect the outcome?",
        picos=Picos(population="Adults"),
        scope_string="Adults receiving treatment",
    )
    state.phases["find"] = PhaseState(status=PhaseStatus.done)
    state.phases["extract"] = PhaseState(status=PhaseStatus.done)
    state.phases["fidelity"] = PhaseState(status=PhaseStatus.done)
    state.phases["normalize"] = PhaseState(
        status=PhaseStatus.blocked,
        counts={"technical_complete": True, "completion_gate_passed": False},
    )

    assert _project_status(state) == "Next: Organize evidence"
