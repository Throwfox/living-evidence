"""Reading config.json.

`config.example.json` ships with placeholder values so a new user can see which
keys exist. A copy that has not been filled in must behave like a config with
no keys at all: a placeholder is never sent to a service as if it were real.

`KNOWN_SETTINGS` lists every setting the code reads, so that a misspelt or
retired one is reported instead of being silently ignored. A new setting must
be added there. Settings only the older commands use (`normalize`, `crosswalk`)
belong in a "legacy" block.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

PLACEHOLDERS = frozenset({"REPLACE_ME"})

# name -> None for a value, or the names a block may hold. ANY: any names.
ANY: dict[str, Any] = {"*": None}


def is_count(value: Any) -> bool:
    """Whether a setting that counts something can be used: a whole number, 1 or more."""
    return isinstance(value, int) and not isinstance(value, bool) and value >= 1


def _names(*names: str) -> dict[str, Any]:
    return dict.fromkeys(names)


LEGACY_SETTINGS: dict[str, Any] = {
    **_names("llm_backend", "bioportal_api_key", "openai_api_key", "anthropic_api_key"),
    "normalize": {
        **_names("dual", "model", "a_model", "b_model", "tiebreaker_model", "tiebreaker_enabled",
                 "claude_cli_cmd", "bioportal_first", "bioportal_ontologies"),
        "resilience": _names("max_attempts", "failure_threshold", "cooldown_seconds",
                             "backoff_seconds", "max_backoff_seconds")},
}
_TWO_AND_A_JUDGE = _names("model_a", "model_b", "judge_model", "workers")
KNOWN_SETTINGS: dict[str, Any] = {
    **_names("openrouter_api_key", "openrouter_max_parallel", "ncbi_api_key", "unpaywall_email",
             "cite_verify_home", "citation_verify_cmd"),
    # Read by the citation gate, which has its own package.
    "citation_verify": _names("crossref_mailto", "crossref_plus_api_key"),
    "models": _names("classify", "intent"),           # refining the research question
    "protocol_draft": _names("model"),
    "design_screen": _names("focus", "excluded_tiers"),
    "review_flag": _names("min_confidence"),
    "relevance_judge": _names("reviewer_a_model", "reviewer_b_model", "tiebreaker_model",
                              "tiebreaker_enabled", "workers"),
    "extract": {
        **_names("extractor_a_model", "extractor_b_model", "judge_model", "judge_mode",
                 "numeric_claims_only", "study_context", "study_context_model", "max_attempts",
                 "workers"),
        "chunking": _names("max_chars", "overlap_chars", "max_chunks")},
    "verify": _names("enabled", "verifier_a_model", "verifier_b_model", "judge_model"),
    "figures": _names("reader_a_model", "reader_b_model"),
    "fidelity_judge": _names("model", "workers"),
    "standard_vocab": _names("athena_dir", "index_path"),
    # What the exported site shows: words kept of a passage, where a problem is reported.
    "public_site": _names("passage_words", "report_url", "version"),
    "demo": _names("noindex"),                        # the app's public copy (--demo)
    "synthesis": {**_names("profile"), "code": _TWO_AND_A_JUDGE, "label": _TWO_AND_A_JUDGE},
    "pricing": ANY,                                   # one entry per model
    # One entry per server; what its values must be is checked in model_servers.py.
    "model_servers": {"*": _names("base_url", "api_key", "models", "timeout", "max_parallel")},
    "legacy": LEGACY_SETTINGS,
}


def _unread(block: dict[str, Any], known: dict[str, Any], prefix: str = "") -> list[str]:
    found: list[str] = []
    for key, value in block.items():
        name = f"{prefix}{key}"
        if key.startswith("_") or known is ANY:       # a comment, or free names
            continue
        rule = known.get(key, known.get("*"))
        if key not in known and "*" not in known:
            found.append(f"{name} is not a setting this version reads; it has no effect")
        elif isinstance(rule, dict):
            if isinstance(value, dict):
                found.extend(_unread(value, rule, f"{name}."))
            else:
                found.append(f"{name} must be a block of settings, not a single value")
    return found


def config_warnings(path: str | Path) -> list[str]:
    """What in this config file has no effect or cannot be used, one line each. Names
    only, never a value. A file that is absent or cannot be parsed gives none: the
    command that needs it reports that itself."""
    from living_evidence.tools.model_servers import read_servers
    from living_evidence.tools.parallel import workers_problems
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(raw, dict):
        return []
    older = [key for key in raw if key in LEGACY_SETTINGS]
    warnings = _unread(raw, {**KNOWN_SETTINGS, **LEGACY_SETTINGS})
    named = {line.split(" ", 1)[0] for line in warnings}
    warnings.extend(line for line in [*read_servers(raw)[1], *workers_problems(raw)]
                    if line.split(" ", 1)[0] not in named)
    if older:
        warnings.append(f"{', '.join(older)}: read only by the older normalize and crosswalk "
                        'commands; move to a "legacy" block, or remove')
    return warnings


def strip_placeholders(cfg: Any) -> Any:
    """Drop top-level values that are still placeholders, and lift the "legacy"
    block's settings to the top level, where the older commands look for them (one
    already there wins). Anything that is not a JSON object is returned unchanged
    for the caller to reject."""
    if not isinstance(cfg, dict):
        return cfg
    legacy = cfg.get("legacy")
    merged = {**(legacy if isinstance(legacy, dict) else {}),
              **{key: value for key, value in cfg.items() if key != "legacy"}}
    return {key: value for key, value in merged.items()
            if not (isinstance(value, str) and value.strip() in PLACEHOLDERS)}


def load_config(path: str | Path) -> dict[str, Any]:
    """Parse the config file; {} when it does not exist.

    Raises ValueError (with the file name) when the file is not valid JSON or
    is not a JSON object. Top-level values that are placeholders are dropped.
    """
    path = Path(path)
    if not path.exists():
        return {}
    try:
        cfg = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"{path} is not valid JSON: {exc}") from exc
    if not isinstance(cfg, dict):
        raise ValueError(f"{path} must contain a JSON object")
    return strip_placeholders(cfg)
