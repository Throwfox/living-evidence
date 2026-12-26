"""What the four steps between extraction and the dashboard are called.

Each step has a key and a name. The key ("fidelity", "code", "label",
"synthesize") is what stores hold: ledger phases, spend totals, checkpoint and
bundle stages, web addresses. It never changes, so existing projects and bundles
keep working. The name is what people see and type: the command and the title.
The keys also still work as commands.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class StepName:
    title: str
    command: str
    description: str


NAMES: dict[str, StepName] = {
    "fidelity": StepName("Abstract check", "abstract-check",
                         "Check that each study's abstract matches its extracted findings."),
    "code": StepName("Standardize terms", "standardize-terms",
                     "Map populations, drugs and outcomes to SNOMED CT, RxNorm and ATC."),
    "label": StepName("Classify estimates", "classify-estimates",
                      "Record each estimate's analysis type, adjustment and direction."),
    "synthesize": StepName("Group by question", "group-by-question",
                           "Group findings into clinical questions and pick one estimate per "
                           "study. Nothing is pooled."),
}
_KEYS = {name.command: key for key, name in NAMES.items()}

# The ledger phases these steps record themselves as, and a count only this step
# (not the older command that used the same phase) writes there.
_PHASES = {"fidelity": ("fidelity", None), "normalize": ("code", "claims"),
           "aggregate": ("synthesize", "findings")}


def internal_key(command: str | None) -> str | None:
    """The key of a step given by command name; anything else unchanged."""
    return _KEYS.get(command, command) if command else command


def command_name(key: str | None) -> str | None:
    """The command that runs a step; the key itself for steps not renamed."""
    return NAMES[key].command if key in NAMES else key


def step_title(key: str) -> str:
    return NAMES[key].title if key in NAMES else key


def phase_name(phase: str, counts: dict | None = None) -> str:
    """How `status` shows a ledger phase: the step's command, then the ledger's own
    name. A phase recorded by the older `normalize` or `canonicalize` keeps its name."""
    if phase not in _PHASES:
        return phase
    key, marker = _PHASES[phase]
    if counts and marker and marker not in counts:
        return phase
    return f"{command_name(key)} ({phase})"
