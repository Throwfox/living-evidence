"""Invocation layer for `skills/literature-search`'s CLI (protocol-ui,
protocol-save) - the fillable-form generator the webapp's Protocol phase
embeds. literature-search's `protocol-ui`/`protocol-save` subcommands are
pure-stdlib (no compiled deps, no separate venv needed), so unlike
tools/digest/cite_gate_launcher.py this shells out with the caller's own
interpreter, not a pinned one - only the skill's *location* needs resolving,
the same env-var/config precedence cite_gate_launcher.py uses for
cite_verify_home.

Callers pass `runner` (default `subprocess.run`) so this is testable without
a real subprocess, per this repo's adapter convention.
"""
from __future__ import annotations

import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Callable

from living_evidence.tools.state.ledger import Protocol

Runner = Callable[..., Any]


def resolve_literature_search_home(
    config: dict, config_path: Path, env: Mapping[str, str],
) -> Path | None:
    """`$LITERATURE_SEARCH_HOME`, else config's `literature_search_home`
    (a relative value anchored to config_path's own directory, since a
    relative path is meaningless once the caller's cwd differs from the
    config file's location)."""
    if home := env.get("LITERATURE_SEARCH_HOME"):
        return Path(home).expanduser()
    val = config.get("literature_search_home")
    if not val:
        return None
    p = Path(val).expanduser()
    if not p.is_absolute():
        p = config_path.resolve().parent / p
    return p


def ledger_protocol_to_prefill_dict(protocol: Protocol) -> dict:
    """Ledger's Protocol/Picos (no study_year_period/study_type) -> the exact
    dict shape lit_search.protocol.Protocol's dataclass fields require. Year/
    type always come back blank - the ledger never stored them, they were
    folded into inclusion/exclusion/scope_string the first time this
    protocol was saved (see to_le_intent_json's docstring on the other side
    of this conversion)."""
    picos = protocol.picos
    return {
        "research_objective": protocol.research_question,
        "population": picos.population or "",
        "intervention": picos.intervention or "",
        "comparator": picos.comparator or "",
        "outcome": picos.outcome or "",
        # study_design is a multi-select in the form; the ledger keeps one string
        "study_design": [d.strip() for d in (picos.study_design or "").split(",") if d.strip()],
        "data_source_type": [],
        "study_year_period": "",
        "study_type": "",
        "inclusion": list(protocol.inclusion),
        "exclusion": list(protocol.exclusion),
        "scope_string": protocol.scope_string,
    }


def run_protocol_ui(
    home: Path, *, slug: str, output_dir: Path, mode: str = "structured-backend",
    prefill_path: Path | None = None, shell_brand: str | None = None,
    narrow_result_path: Path | None = None, term_expansion_path: Path | None = None,
    scope_baseline_path: Path | None = None, runner: Runner = subprocess.run,
):
    """Generate protocol-<slug>.html (+ search-<slug>.html if shell_brand is
    given) into output_dir via literature-search's own CLI."""
    argv = [sys.executable, str(home / "scripts" / "cli.py"), "protocol-ui",
            "--slug", slug, "--output-dir", str(output_dir), "--mode", mode]
    if prefill_path is not None:
        argv += ["--prefill", str(prefill_path)]
    if shell_brand is not None:
        argv += ["--shell-brand", shell_brand]
    if narrow_result_path is not None:
        argv += ["--narrow-result", str(narrow_result_path)]
    if term_expansion_path is not None:
        argv += ["--term-expansion", str(term_expansion_path)]
    if scope_baseline_path is not None:
        argv += ["--scope-baseline", str(scope_baseline_path)]
    return runner(argv, capture_output=True, text=True)


def run_protocol_save(
    home: Path, *, input_path: Path, slug: str, output_dir: Path,
    mode: str = "structured-backend", research_question: str | None = None,
    runner: Runner = subprocess.run,
):
    """Persist a browser-exported protocol-<slug>.json into le-protocol.json
    (structured-backend mode) via literature-search's own CLI."""
    argv = [sys.executable, str(home / "scripts" / "cli.py"), "protocol-save",
            "--input", str(input_path), "--slug", slug, "--output-dir", str(output_dir),
            "--mode", mode]
    if research_question is not None:
        argv += ["--research-question", research_question]
    return runner(argv, capture_output=True, text=True)


def run_protocol_narrow(
    home: Path, *, input_path: Path, output_path: Path, api_key: str, model: str,
    field: str | None = None, existing_path: Path | None = None, runner: Runner = subprocess.run,
):
    """AI-narrow vague PICOS fields into wording options via literature-
    search's own CLI. Real network call (OpenRouter) - not exercised through
    a real subprocess in tests, only through a fake runner."""
    argv = [sys.executable, str(home / "scripts" / "cli.py"), "protocol-narrow",
            "--input", str(input_path), "--output", str(output_path),
            "--api-key", api_key, "--model", model]
    if field is not None:
        argv += ["--field", field]
    if existing_path is not None:
        argv += ["--existing", str(existing_path)]
    return runner(argv, capture_output=True, text=True)


def run_protocol_draft_criteria(
    home: Path, *, input_path: Path, output_path: Path, api_key: str, model: str,
    runner: Runner = subprocess.run,
):
    """AI-draft inclusion/exclusion/scope_string via literature-search's own
    CLI. Same real-network caveat as run_protocol_narrow."""
    argv = [sys.executable, str(home / "scripts" / "cli.py"), "protocol-draft",
            "--input", str(input_path), "--output", str(output_path),
            "--api-key", api_key, "--model", model]
    return runner(argv, capture_output=True, text=True)


def run_protocol_draft_picos(
    home: Path, *, input_path: Path, output_path: Path, api_key: str, model: str,
    runner: Runner = subprocess.run,
):
    """AI-draft all 7 PICO/design/period/type fields from a research
    objective via literature-search's own CLI. Same real-network caveat."""
    argv = [sys.executable, str(home / "scripts" / "cli.py"), "protocol-draft-picos",
            "--input", str(input_path), "--output", str(output_path),
            "--api-key", api_key, "--model", model]
    return runner(argv, capture_output=True, text=True)


def run_protocol_draft_queries(
    home: Path, *, input_path: Path, output_path: Path, api_key: str, model: str,
    runner: Runner = subprocess.run,
):
    """AI-expand P/I/O/study_type into term lists (using inclusion/exclusion)
    via literature-search's own CLI. Same real-network caveat."""
    argv = [sys.executable, str(home / "scripts" / "cli.py"), "protocol-draft-queries",
            "--input", str(input_path), "--output", str(output_path),
            "--api-key", api_key, "--model", model]
    return runner(argv, capture_output=True, text=True)
