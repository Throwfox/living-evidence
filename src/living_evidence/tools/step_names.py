"""What the three steps between extraction and the dashboard are called, and the check
of a study's findings against its abstract, which is part of Extract.

Each has a key and a name. The key ("fidelity", "code", "label", "synthesize") is what
stores hold: ledger phases, spend totals, checkpoint and bundle stages, web addresses.
It never changes, so existing projects and bundles keep working. The name is what people
see and type: the command and the title. The keys also still work as commands.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class StepName:
    title: str
    command: str
    description: str
    earlier: tuple[str, ...] = ()        # names the command had before; they still work


NAMES: dict[str, StepName] = {
    "code": StepName("Standardize terms", "standardize-terms",
                     "Map populations, drugs and outcomes to SNOMED CT, RxNorm and ATC."),
    "label": StepName("Classify estimates", "classify-estimates",
                      "Record each estimate's analysis type, adjustment and direction."),
    "synthesize": StepName("Group by question", "group-by-question",
                           "Group findings into clinical questions and pick one estimate per "
                           "study. Nothing is pooled."),
}
# Not a step: Extract checks each study it reads. The command and the button on the Extract
# page check the studies already extracted.
CHECK = StepName("Check against the abstracts", "completeness-check",
                 "Check that every numeric result in the abstracts of the studies already extracted is among "
                 "their findings. Extract checks each study it reads by itself.", ("abstract-check",))
_NAMED = {"fidelity": CHECK, **NAMES}
_KEYS = {command: key for key, name in _NAMED.items() for command in (name.command, *name.earlier)}

# The ledger phases these steps record themselves as, and a count only this step
# (not the older command that used the same phase) writes there.
_PHASES = {"fidelity": ("fidelity", None), "normalize": ("code", "claims"),
           "aggregate": ("synthesize", "findings")}


def internal_key(command: str | None) -> str | None:
    """The key of a step given by command name; anything else unchanged."""
    return _KEYS.get(command, command) if command else command


def command_name(key: str | None) -> str | None:
    """The command that runs a step; the key itself for steps not renamed."""
    return _NAMED[key].command if key in _NAMED else key


def step_title(key: str) -> str:
    return _NAMED[key].title if key in _NAMED else key


def phase_name(phase: str, counts: dict | None = None) -> str:
    """How `status` shows a ledger phase: the step's command, then the ledger's own
    name. A phase recorded by the older `normalize` or `canonicalize` keeps its name."""
    if phase not in _PHASES:
        return phase
    key, marker = _PHASES[phase]
    if counts and marker and marker not in counts:
        return phase
    return f"{command_name(key)} ({phase})"


# Steps of the older pipeline. A project that stopped at one of them goes on at
# Standardize terms, the step that replaced the first of them.
OLDER_STEPS = frozenset({"normalize", "normalize_review", "canonicalize", "aggregate", "mismatch"})
_OTHER_TITLES = {"protocol": "Protocol", "find": "Find & screen", "extract": "Extract", "ingest": "Extract",
                 "review": "the review of findings", "reviews-import": "the review of findings",
                 "dashboard": "Dashboard", "refresh": "Refresh", "fidelity": "the check against the abstracts"}


def current_step(key: str | None) -> str | None:
    """The present step for a step recorded by any version of the pipeline. The check of the
    abstracts was a step of its own for a time: a project that stopped there has its findings."""
    return "code" if key in OLDER_STEPS or key == "fidelity" else key


def saved_after(stage: str) -> str:
    """What a copy of the project, saved automatically after a step, is called."""
    if stage in OLDER_STEPS:
        return "After an older step"
    return f"After {_OTHER_TITLES.get(stage) or step_title(stage)}"
