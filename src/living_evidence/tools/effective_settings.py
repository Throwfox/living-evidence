"""The settings a paid run will use: what config.json says, with the defaults
filled in. Shown at the start of every paid run, so a run never goes ahead on a
default nobody noticed. Built from the same functions the steps themselves use.
Names models, the server each is called on, and options; never a key or an address.
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

from living_evidence.tools.model_servers import key_needed, places, read_servers, with_server
from living_evidence.tools.parallel import workers_in
from living_evidence.tools.step_names import command_name, internal_key

Settings = list[tuple[str, str]]
CALLS_MODELS = ("find", "extract", "remediate-claims", "fidelity", "code", "label", "refresh",
                "read-figures", "normalize", "intent-refine")


def _yes(value: object) -> str:
    return "yes" if value else "no"


def _models(cfg: dict[str, Any], *models: str) -> str:
    return ", ".join(with_server(cfg, model) for model in models)


def _max_parallel(cfg: dict[str, Any], models: list[str]) -> Settings:
    """How many calls each server these models are on gets at the same time."""
    return [("max_parallel", ", ".join(f"{name} {n}" for name, n in places(cfg, models).items()))]


def _find(cfg: dict[str, Any], focus: str | None) -> Settings:
    from living_evidence.tools.pipeline.find_digest import DEFAULT_REVIEW_MIN_CONFIDENCE
    from living_evidence.tools.model_servers import model_access
    from living_evidence.tools.schema.steps import screening_in_use, screening_models
    from living_evidence.tools.sources.design import resolve_focus_name
    design = cfg.get("design_screen") or {}
    if "excluded_tiers" in design:
        shown = ("design tiers left out", ", ".join(design["excluded_tiers"]) or "none")
    else:
        shown = ("design focus", resolve_focus_name(focus or design.get("focus")))
    in_use = screening_in_use(cfg)
    if model_access(cfg, in_use) is None:
        return [("screening", f"off ({key_needed(cfg, 'screening', in_use)})"), shown]
    models = screening_models(cfg)
    tiebreak = (cfg.get("relevance_judge") or {}).get("tiebreaker_enabled", True)
    confidence = (cfg.get("review_flag") or {}).get("min_confidence", DEFAULT_REVIEW_MIN_CONFIDENCE)
    return [("screening models", _models(cfg, models["reviewer_a"], models["reviewer_b"])),
            ("screening tiebreaker", _models(cfg, models["tiebreaker"]) if tiebreak else "off"),
            ("workers for screening", str(workers_in(cfg, "find"))),
            shown, ("flag for review below confidence", str(confidence))]


def _verification(cfg: dict[str, Any]) -> Settings:
    from living_evidence.tools.schema.steps import extraction_models
    models, enabled = extraction_models(cfg)
    if not enabled:
        return [("verification", "off")]
    return [("verification models", _models(cfg, models["verifier_a"], models["verifier_b"])),
            ("verification judge", _models(cfg, models["verify_judge"]))]


def _extract(cfg: dict[str, Any]) -> Settings:
    from living_evidence.tools.schema.steps import build_extractor, extraction_models
    models, _ = extraction_models(cfg)
    extractor = build_extractor(cfg, "not-sent", models)
    return [("extraction models", _models(cfg, models["extractor_a"], models["extractor_b"])),
            ("extraction judge", f"{_models(cfg, models['judge'])}, {extractor.judge_mode}"),
            ("study context card", _models(cfg, models["study_context"]) if "study_context" in models else "off"),
            ("numeric findings only", _yes((cfg.get("extract") or {}).get("numeric_claims_only") is True)),
            *_verification(cfg), ("workers for extraction", str(workers_in(cfg, "extract")))]


def _synthesis(cfg: dict[str, Any], step: str, name: str, workers: int | None) -> Settings:
    from living_evidence.tools.schema.steps import synthesis_models
    models = synthesis_models(cfg, step)
    return [(f"models for {name}", _models(cfg, models["model_a"], models["model_b"])),
            (f"judge for {name}", _models(cfg, models["judge_model"])),
            (f"workers for {name}", str(workers or workers_in(cfg, step)))]


def _code(cfg: dict[str, Any], store: object, profile: str | None, workers: int | None) -> Settings:
    from living_evidence.tools.schema.steps import profile_name
    return [*_synthesis(cfg, "code", "standardizing terms", workers),
            ("grouping profile", profile_name(store, cfg, profile))]


def _normalize(cfg: dict[str, Any]) -> Settings:
    nz, backend = cfg.get("normalize") or {}, cfg.get("llm_backend", "openrouter")
    if nz.get("dual"):
        shown = _models(cfg, nz.get("a_model", "anthropic/claude-haiku-4.5"),
                        nz.get("b_model", "google/gemini-3-flash-preview"))
    else:
        shown = nz.get("model") or "the backend's default"
        if nz.get("model") and backend == "openrouter":
            shown = _models(cfg, shown)
    return [("normalize backend/model", f"{backend} / {shown}"),
            ("BioPortal first", _yes(nz.get("bioportal_first")))]


def effective_settings(command: str, cfg: dict[str, Any], *, store: str | Path | None = None,
                       focus: str | None = None, profile: str | None = None,
                       workers: int | None = None) -> Settings:
    """(name, value) for each setting that decides what this command does, costs and
    how much of it runs at the same time; empty for a command that calls no model.
    `focus`, `profile` and `workers` are the command-line options that override the
    config."""
    from living_evidence.tools.schema.steps import (
        extraction_in_use, fidelity_model, refine_model, screening_in_use, synthesis_models)
    command = internal_key(command)
    wrong = read_servers(cfg)[1]
    if wrong and command in CALLS_MODELS:          # the run itself is refused, with this reason
        return [("model servers", "; ".join(wrong))]
    check = ("model for the check against the abstracts", _models(cfg, fidelity_model(cfg)))
    label = _synthesis(cfg, "label", "classifying estimates", workers)
    in_use = {"find": screening_in_use(cfg), "extract": [*extraction_in_use(cfg), fidelity_model(cfg)], "fidelity": [fidelity_model(cfg)],
              **{step: list(synthesis_models(cfg, step).values()) for step in ("code", "label")}}
    at_once = _max_parallel(cfg, in_use.get(command) or [m for models in in_use.values() for m in models])
    if command == "find":
        shown = _find(cfg, focus)
        return shown if dict(shown).get("screening") else [*shown, *at_once]
    if command == "extract":
        return [*_extract(cfg), check, *at_once]
    if command == "remediate-claims":
        return _verification(cfg)
    if command == "fidelity":
        return [check, ("workers for the check", str(workers_in(cfg, "fidelity"))), *at_once]
    if command == "code":
        return [*_code(cfg, store, profile, workers), *at_once]
    if command == "label":
        return [*label, *at_once]
    if command == "refresh":
        return [*_find(cfg, focus), *_extract(cfg), check, *_code(cfg, store, None, None), *label, *at_once]
    if command == "read-figures":
        from living_evidence.tools.pipeline.figure_run import figure_models
        models = figure_models(cfg)
        return [("figure-reading models", _models(cfg, models["model_a"], models["model_b"]))]
    if command == "normalize":
        return _normalize(cfg)
    if command == "intent-refine":
        return [("question-refinement model", _models(cfg, refine_model(cfg)))]
    return []


def announce(command: str, cfg: dict[str, Any], **options: Any) -> None:
    """Print a command's settings on stderr (stdout carries its JSON result). A
    value that cannot be read is left to the command itself to report."""
    try:
        settings = effective_settings(command, cfg, **options)
    except (AttributeError, TypeError, ValueError, OSError):
        return
    if settings:
        print(f"settings for {command_name(command)}:", file=sys.stderr)
        for name, value in settings:
            print(f"  {name}: {value}", file=sys.stderr)
