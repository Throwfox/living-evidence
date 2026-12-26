"""The settings a paid run will use: what config.json says, with the defaults
filled in. Shown at the start of every paid run, so a run never goes ahead on a
default nobody noticed. Built from the same functions the steps themselves use.
Names models and options only; never a key.
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

from living_evidence.tools.step_names import command_name, internal_key

Settings = list[tuple[str, str]]


def _yes(value: object) -> str:
    return "yes" if value else "no"


def _find(cfg: dict[str, Any], focus: str | None) -> Settings:
    from living_evidence.tools.pipeline.find_digest import DEFAULT_REVIEW_MIN_CONFIDENCE
    from living_evidence.tools.schema.steps import screening_models
    from living_evidence.tools.sources.design import resolve_focus_name
    design = cfg.get("design_screen") or {}
    if "excluded_tiers" in design:
        shown = ("design tiers left out", ", ".join(design["excluded_tiers"]) or "none")
    else:
        shown = ("design focus", resolve_focus_name(focus or design.get("focus")))
    if not cfg.get("openrouter_api_key"):
        return [("screening", "off (openrouter_api_key is not set)"), shown]
    models = screening_models(cfg)
    tiebreak = (cfg.get("relevance_judge") or {}).get("tiebreaker_enabled", True)
    confidence = (cfg.get("review_flag") or {}).get("min_confidence", DEFAULT_REVIEW_MIN_CONFIDENCE)
    return [("screening models", f"{models['reviewer_a']}, {models['reviewer_b']}"),
            ("screening tiebreaker", models["tiebreaker"] if tiebreak else "off"),
            shown, ("flag for review below confidence", str(confidence))]


def _verification(cfg: dict[str, Any]) -> Settings:
    from living_evidence.tools.schema.steps import extraction_models
    models, enabled = extraction_models(cfg)
    if not enabled:
        return [("verification", "off")]
    return [("verification models", f"{models['verifier_a']}, {models['verifier_b']}"),
            ("verification judge", models["verify_judge"])]


def _extract(cfg: dict[str, Any]) -> Settings:
    from living_evidence.tools.schema.steps import build_extractor, extraction_models
    models, _ = extraction_models(cfg)
    extractor = build_extractor(cfg, "not-sent", models)
    return [("extraction models", f"{models['extractor_a']}, {models['extractor_b']}"),
            ("extraction judge", f"{models['judge']} ({extractor.judge_mode})"),
            ("study context card", models.get("study_context", "off")),
            ("numeric findings only", _yes((cfg.get("extract") or {}).get("numeric_claims_only") is True)),
            *_verification(cfg)]


def _synthesis(cfg: dict[str, Any], step: str, name: str) -> Settings:
    from living_evidence.tools.schema.steps import synthesis_models
    models = synthesis_models(cfg, step)
    return [(f"models for {name}", f"{models['model_a']}, {models['model_b']}"),
            (f"judge for {name}", models["judge_model"])]


def _code(cfg: dict[str, Any], store: object, profile: str | None) -> Settings:
    from living_evidence.tools.schema.steps import profile_name
    return [*_synthesis(cfg, "code", "standardizing terms"),
            ("grouping profile", profile_name(store, cfg, profile))]


def _normalize(cfg: dict[str, Any]) -> Settings:
    nz = cfg.get("normalize") or {}
    if nz.get("dual"):
        shown = ", ".join((nz.get("a_model", "anthropic/claude-haiku-4.5"),
                           nz.get("b_model", "google/gemini-3-flash-preview")))
    else:
        shown = nz.get("model") or "the backend's default"
    return [("normalize backend/model", f"{cfg.get('llm_backend', 'openrouter')} / {shown}"),
            ("BioPortal first", _yes(nz.get("bioportal_first")))]


def effective_settings(command: str, cfg: dict[str, Any], *, store: str | Path | None = None,
                       focus: str | None = None, profile: str | None = None) -> Settings:
    """(name, value) for each setting that decides what this command does and
    costs; empty for a command that calls no model. `focus` and `profile` are the
    command-line options that override the config."""
    from living_evidence.tools.schema.steps import fidelity_model, refine_model
    command = internal_key(command)
    fidelity = [("abstract check model", fidelity_model(cfg))]
    label = _synthesis(cfg, "label", "classifying estimates")
    if command == "find":
        return _find(cfg, focus)
    if command == "extract":
        return _extract(cfg)
    if command == "remediate-claims":
        return _verification(cfg)
    if command == "fidelity":
        return fidelity
    if command == "code":
        return _code(cfg, store, profile)
    if command == "label":
        return label
    if command == "refresh":
        return [*_find(cfg, focus), *_extract(cfg), *fidelity, *_code(cfg, store, None), *label]
    if command == "read-figures":
        from living_evidence.tools.pipeline.figure_run import figure_models
        models = figure_models(cfg)
        return [("figure-reading models", f"{models['model_a']}, {models['model_b']}")]
    if command == "normalize":
        return _normalize(cfg)
    if command == "intent-refine":
        return [("question-refinement model", refine_model(cfg))]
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
