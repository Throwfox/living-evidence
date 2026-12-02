"""The synthesis steps, shared by the command line and the web app.

`code`, `label` and `synthesize` are run the same way from both: the command
handlers in `cli.py` and the web app's step pages call these functions, so
neither re-implements them. Errors that stop a step before it starts (no
vocabulary index, no model key, a profile that cannot be read) are raised as
`StepError` with a message for the person running it.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class StepError(Exception):
    """A synthesis step cannot start: no vocabulary index, no model key, or no profile."""


DEFAULT_PROFILE = "diabetes-drugs-cancer"


def profile_for(store, cfg: dict, explicit: str | None, *, remember: bool):
    """The project's grouping profile: the one named now, else the one this
    project used before, else config `synthesis.profile`, else the shipped
    default. One named now is remembered for the project when `remember`."""
    from living_evidence.tools.state.io import load_state, save_state, state_path
    from living_evidence.tools.synthesis.profile import load_profile
    state = load_state(store) if state_path(store).exists() else None
    if explicit and Path(explicit).suffix:
        explicit = str(Path(explicit).resolve())     # a path keeps working from any folder
    name = (explicit or (state.synthesis_profile if state else None)
            or (cfg.get("synthesis") or {}).get("profile") or DEFAULT_PROFILE)
    try:
        profile = load_profile(name)
    except (OSError, ValueError) as exc:
        raise StepError(f"cannot read grouping profile {name}: {exc}") from exc
    if remember and explicit and state is not None and state.synthesis_profile != explicit:
        state.synthesis_profile = explicit
        save_state(state, store)
    return profile


def synthesis_models(cfg: dict, step: str) -> dict[str, str]:
    conf = (cfg.get("synthesis") or {}).get(step) or {}
    return {"model_a": conf.get("model_a", "openai/gpt-6-luna"),
            "model_b": conf.get("model_b", "anthropic/claude-haiku-5.5"),
            "judge_model": conf.get("judge_model", "openai/gpt-6.1-terra")}


def open_vocabulary(cfg: dict, cfg_path):
    from living_evidence.tools.synthesis.athena import VocabularyMissing, open_index
    try:
        return open_index(cfg, cfg_path)
    except (OSError, ValueError, VocabularyMissing) as exc:
        raise StepError(str(exc)) from exc


def code_step(store, cfg: dict, cfg_path, *, profile_name: str | None = None,
              workers: int = 8, dry_run: bool = False, on_progress=None) -> dict:
    """The `code` step, shared by the command and by refresh."""
    from living_evidence.agent.concept_coder import ConceptCoder
    from living_evidence.agent.json_chat import JsonChat
    from living_evidence.tools.cost.prices import price_table
    from living_evidence.tools.state.io import load_state, save_state, state_path
    from living_evidence.tools.state.ledger import PhaseState, PhaseStatus
    from living_evidence.tools.synthesis.code_run import plan_codes, run_codes
    index = open_vocabulary(cfg, cfg_path)
    profile = profile_for(store, cfg, profile_name, remember=not dry_run)
    or_key = cfg.get("openrouter_api_key")
    if not or_key and not dry_run:
        raise StepError("openrouter_api_key not set; coding needs a model")
    models = synthesis_models(cfg, "code")
    state = load_state(store) if state_path(store).exists() else None
    topic = None
    if state is not None and state.protocol is not None:
        topic = state.protocol.research_question or state.protocol.scope_string
    chat = JsonChat(or_key or "dry-run", cache_path=(
        Path(store) / "_audit" / "model-cache" / "standard-codes.jsonl"))
    coder = ConceptCoder(chat, index, topic=topic, **models)
    if dry_run:
        plan = plan_codes(store, coder, profile, index, prices=price_table(cfg))
        return {**plan, "models": models, "vocabulary_release": index.release()}
    result = run_codes(store, coder, profile, index,
                       vocabulary_release=index.release(), workers=workers,
                       on_progress=on_progress)
    if state is not None:
        state = load_state(store)
        # Coding takes the place of the older normalize stage in the ledger.
        state.phases["normalize"] = PhaseState(
            status=PhaseStatus.done, last_run=_now(),
            counts={"claims": result["claims"],
                    "claims_fully_coded": result["claims_fully_coded"],
                    "distinct_labels": result["distinct_labels"],
                    "labels_failed": len(result["labels_failed"])})
        state.updated = _now()
        save_state(state, store)
    return {**result, "profile": profile.name, "vocabulary_release": index.release()}


def label_step(store, cfg: dict, *, workers: int = 8, dry_run: bool = False,
               on_progress=None) -> dict:
    """The `label` step, shared by the command and by refresh."""
    from living_evidence.agent.estimate_labeler import EstimateLabeler, StudyDesignLabeler
    from living_evidence.agent.json_chat import JsonChat
    from living_evidence.tools.cost.prices import price_table
    from living_evidence.tools.synthesis.label_run import plan_labels, run_labels
    or_key = cfg.get("openrouter_api_key")
    if not or_key and not dry_run:
        raise StepError("openrouter_api_key not set; labelling needs a model")
    models = synthesis_models(cfg, "label")
    # Answers are cached in the store, so a rerun pays only for new findings.
    chat = JsonChat(or_key or "dry-run", cache_path=(
        Path(store) / "_audit" / "model-cache" / "estimate-labels.jsonl"))
    labeler = EstimateLabeler(chat, **models)
    if dry_run:
        return {**plan_labels(store, labeler, prices=price_table(cfg)), "models": models}
    return run_labels(store, labeler, workers=workers, on_progress=on_progress,
                      study_labeler=StudyDesignLabeler(chat, models["model_a"], models["model_b"]))


def synthesize_step(store, cfg: dict, cfg_path, *, profile_name: str | None = None) -> dict:
    """The `synthesize` step, shared by the command and by refresh. No model."""
    from living_evidence.tools.state.io import load_state, save_state, state_path
    from living_evidence.tools.state.ledger import PhaseState, PhaseStatus
    from living_evidence.tools.synthesis.synthesize import (
        SYNTHESIS_FILE, NothingCoded, run_synthesis)
    index = open_vocabulary(cfg, cfg_path)
    profile = profile_for(store, cfg, profile_name, remember=True)
    try:
        result = run_synthesis(store, profile, index, vocabulary_release=index.release())
    except NothingCoded as exc:
        raise StepError(str(exc)) from exc
    counts = result["counts"]
    if state_path(store).exists():
        state = load_state(store)
        # Synthesis takes the place of the older roll-up in the ledger.
        state.phases["aggregate"] = PhaseState(
            status=PhaseStatus.done, last_run=_now(),
            counts={"questions": counts["questions"],
                    "multi_study_questions": counts["multi_study_questions"],
                    "findings": counts["findings"], "in_questions": counts["in_questions"]})
        state.updated = _now()
        save_state(state, store)
    return {"counts": counts, "path": str(Path(store) / SYNTHESIS_FILE),
            "profile": profile.name, "vocabulary_release": index.release(),
            "profile_concepts_missing_from_vocabulary": profile.unresolved(index)}


def create_dashboard_checkpoint(store) -> int:
    """Snapshot a store after its synthesis as a "dashboard" checkpoint, ready
    for checkpoint-export. Returns the checkpoint's version."""
    from living_evidence.tools.schema.cli import checkpoint_after
    from living_evidence.tools.state.io import load_state, state_path
    store = Path(store)
    if not state_path(store).exists():
        raise StepError(f"no state.json in {store}; run `init` first")
    synthesis_file = store / "synthesis" / "synthesis.json"
    if not synthesis_file.is_file():
        raise StepError("no synthesis in this store: run `synthesize` "
                        "(and `dashboard`) before a dashboard checkpoint")
    if not (store / "dashboard.html").is_file():
        from living_evidence.tools.dashboard.build import build_dashboard
        build_dashboard(store)
    counts = json.loads(synthesis_file.read_text(encoding="utf-8")).get("counts") or {}
    state = load_state(store)
    return checkpoint_after(
        state, store, "dashboard", config={"profile": state.synthesis_profile},
        counts={key: counts.get(key) for key in (
            "findings", "studies", "questions", "multi_study_questions",
            "questions_with_two_ratios")},
        now=_now())
