"""Thin JSON CLI over the schema tools. Language-agnostic agent surface.

Usage:
    living-evidence validate <path>   # -> {"valid": bool, "errors": [...]}
    living-evidence read <path>       # -> object JSON
"""
from __future__ import annotations

import argparse
import getpass
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from living_evidence.tools.schema.mdio import read_node
from living_evidence.tools.schema.validator import validate_file
from living_evidence.tools.config import config_warnings, load_config, strip_placeholders
from living_evidence.tools.model_servers import ModelAccess, ModelServerError, key_needed, model_access
from living_evidence.tools.parallel import workers_in
from living_evidence.tools.step_names import NAMES, command_name, current_step, internal_key, phase_name


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


_LLM_BACKEND_KEY_FIELD = {"openrouter": "openrouter_api_key", "openai": "openai_api_key",
                         "anthropic": "anthropic_api_key"}
# claude-cli authenticates via the installed `claude` CLI's own login (a
# Claude.ai subscription), not a config-held API key -- no key field to check.
_KEYLESS_BACKENDS = {"claude-cli"}


def normalize_models(cfg: dict) -> list[str]:
    """The models the older `normalize` command calls through the default back end."""
    nz = cfg.get("normalize") or {}
    if not nz.get("dual"):
        return [nz.get("model", "anthropic/claude-sonnet-4.6")]
    third = [nz.get("tiebreaker_model", "anthropic/claude-sonnet-4.6")] if nz.get("tiebreaker_enabled", True) else []
    return [nz.get("a_model", "anthropic/claude-haiku-4.5"), nz.get("b_model", "google/gemini-3-flash-preview"),
            *third]


def _llm_backend_key(cfg: dict) -> tuple[str, str | None]:
    """Which LLM backend is configured (default: openrouter, the original/only
    backend) and its resolved API key (a truthy placeholder for keyless
    backends, so existing "key missing" checks at call sites need no special
    case). Only the single (non-dual) normalizer path honors this today --
    the dual-reviewer stages (extract/fidelity/relevance-judge) remain
    OpenRouter-only; making a 2-reviewer-consensus class work across every
    backend is a separate, bigger piece of work."""
    backend = cfg.get("llm_backend", "openrouter")
    if backend in _KEYLESS_BACKENDS:
        return backend, "cli"
    key_field = _LLM_BACKEND_KEY_FIELD.get(backend, "openrouter_api_key")
    return backend, cfg.get(key_field)


def normalize_access(cfg: dict) -> tuple[str, str | ModelAccess | None]:
    """The back end of `normalize` and what its calls need: a key, or for the default one
    the OpenRouter key and the model servers. None: it cannot run."""
    backend, key = _llm_backend_key(cfg)
    if backend in ("openai", "anthropic") or backend in _KEYLESS_BACKENDS:
        return backend, key
    return backend, model_access(cfg, normalize_models(cfg))


def normalize_refusal(cfg: dict, backend: str) -> str:
    """Why `normalize` cannot run: the key its back end is missing."""
    if backend in ("openai", "anthropic"):
        return f"{_LLM_BACKEND_KEY_FIELD[backend]} not set; normalization needs an LLM backend"
    return key_needed(cfg, "normalization", normalize_models(cfg))


def _build_normalizer(cfg: dict, api_key: str | ModelAccess):
    """Single or dual-normalizer+judge by config. `normalize.dual: true` composes
    two OpenRouter reviewers + a tiebreaker (the relevance-judge trio defaults);
    else one LLM, backend selectable via `llm_backend` (openrouter/openai/
    anthropic). When `normalize.bioportal_first` is set (and a bioportal_api_key
    exists), the chosen normalizer is wrapped in a BioPortal-first grounding layer."""
    nz = cfg.get("normalize", {})
    if nz.get("dual"):
        from living_evidence.agent.dual_normalizer import DualFieldNormalizer
        base = DualFieldNormalizer(
            api_key,
            a_model=nz.get("a_model", "anthropic/claude-haiku-4.5"),
            b_model=nz.get("b_model", "google/gemini-3-flash-preview"),
            tiebreaker_model=nz.get("tiebreaker_model", "anthropic/claude-sonnet-4.6"),
            tiebreaker_enabled=nz.get("tiebreaker_enabled", True))
    else:
        backend, _ = _llm_backend_key(cfg)
        if backend == "openai":
            from living_evidence.agent.openai_client import OpenAIFieldNormalizer
            base = OpenAIFieldNormalizer(api_key, nz.get("model", "gpt-4.1"))
        elif backend == "anthropic":
            from living_evidence.agent.anthropic_client import AnthropicFieldNormalizer
            base = AnthropicFieldNormalizer(api_key, nz.get("model", "claude-sonnet-4-6"))
        elif backend == "claude-cli":
            from living_evidence.agent.claude_cli_client import ClaudeCliFieldNormalizer
            base = ClaudeCliFieldNormalizer(model=nz.get("model"),
                                            cmd=nz.get("claude_cli_cmd", "claude"))
        else:
            from living_evidence.agent.openrouter_normalizer import OpenRouterFieldNormalizer
            base = OpenRouterFieldNormalizer(api_key, nz.get("model", "anthropic/claude-sonnet-4.6"))
    if nz.get("bioportal_first"):
        bp_key = cfg.get("bioportal_api_key")
        if not bp_key:
            print(json.dumps({"warning": "normalize.bioportal_first set but "
                              "bioportal_api_key missing — running LLM-only"}))
            return base
        from living_evidence.agent.bioportal import (
            BioPortalCrosswalkClient, is_configured_api_key,
        )
        if not is_configured_api_key(bp_key):
            print(json.dumps({"warning": "normalize.bioportal_first set but "
                              "bioportal_api_key is a template placeholder — "
                              "recording BioPortal as not configured and running fallback"}))
        from living_evidence.agent.bioportal_normalizer import BioPortalFirstNormalizer
        from living_evidence.tools.normalize.crosswalk import DEFAULT_ONTOLOGIES
        onts = nz.get("bioportal_ontologies") or DEFAULT_ONTOLOGIES
        return BioPortalFirstNormalizer(BioPortalCrosswalkClient(bp_key), base, ontologies=onts)
    return base


def checkpoint_after(state, store_dir, phase: str, config: dict, counts: dict, now: str) -> int:
    """Snapshot the store + record a Checkpoint entry for `phase`. Call right
    after a phase handler's existing record_<phase>(...) + save_state(...)
    pair, inside whatever `state is not None`/state.json-exists guard is
    already there. Returns the new version number."""
    from living_evidence.tools.state.checkpoint import snapshot_store, next_safe_version
    from living_evidence.tools.state.io import save_state
    from living_evidence.tools.state.ledger import record_checkpoint, next_checkpoint_version
    version = next_safe_version(store_dir, phase, next_checkpoint_version(state, phase))
    checkpoint = record_checkpoint(state, phase, config=config, counts=counts, now=now, version=version)
    snapshot_store(store_dir, phase, checkpoint.version)
    save_state(state, store_dir)
    return checkpoint.version


_MAX_COST_HELP = ("stop once model calls in this run have cost this many US dollars "
                  "(the project budget, if one is set, applies as well)")
_RETMAX_HELP = ("screen at most this many records, and say how many that leaves out "
                "(default: every record PubMed has for the search)")


def main(argv: list[str] | None = None) -> int:
    """Run one command with cost accounting around it.

    Model calls made by the command are metered. A run stops with exit code 3
    when its cap (--max-cost, or what is left of the project budget) is
    reached; work finished before the stop is kept.
    """
    from living_evidence.tools.cost.meter import BudgetExceeded
    from living_evidence.tools.cost.session import CostSession
    session = CostSession()
    try:
        return _main(argv, session)
    except BudgetExceeded as exc:
        print(json.dumps({
            "error": exc.reason,
            "spent_usd": round(exc.spent_usd, 4),
            "cap_usd": exc.cap_usd,
            "note": _cost_stop_note(session.command),
        }))
        return 3
    except ModelServerError as exc:            # refused before any call: see model_servers.py
        print(json.dumps({"error": str(exc)}))
        return 1
    finally:
        session.end()


from living_evidence.tools.schema.steps import (  # noqa: E402  (shared with the web app)
    StepError, build_extractor, build_screener, build_verifier, code_step, extraction_access,
    extraction_models, fidelity_estimate, fidelity_model, is_cohort_label, label_step, models_in_use,
    note_unscreened, project_query, records_to_screen, refine_model, synthesize_step,
)


def _cost_stop_note(command: str | None) -> str:
    """What a cost stop means for a rerun. Only extraction resumes."""
    if command == "extract":
        return ("Stopped before the next model call. Studies already finished and chunks "
                "already extracted are kept and are not paid for again; run the command "
                "again with a higher cap to continue.")
    if command in ("code", "label"):
        return ("Stopped before the next model call. Every answer already received is saved "
                "and is not paid for again; run the command again with a higher cap to "
                "continue from where it stopped.")
    return ("Stopped before the next model call. This stage does not resume: running it "
            "again starts it from the beginning and pays again for the calls already "
            "made, so raise the cap before re-running.")


def _main(argv: list[str] | None, session) -> int:
    parser = argparse.ArgumentParser(prog="living-evidence")
    sub = parser.add_subparsers(dest="command", required=True)

    def _renamed_step(key: str):
        """A step known by its new command name; its old name is an alias."""
        name = NAMES[key]
        return sub.add_parser(name.command, aliases=[*name.earlier, key], help=name.description,
                              description=name.description)

    p_validate = sub.add_parser("validate", help="validate a store .md file")
    p_validate.add_argument("path")

    p_read = sub.add_parser("read", help="read a store .md file as JSON")
    p_read.add_argument("path")

    p_claim_view = sub.add_parser(
        "claims-view", help="read the same Estimate set at family or contrast granularity")
    p_claim_view.add_argument("--store", required=True)
    p_claim_view.add_argument(
        "--granularity", choices=["contrast_specific", "outcome_population"],
        default="contrast_specific")

    p_find = sub.add_parser("find", help="run FIND+DIGEST for a query into the store")
    p_find.add_argument("query", nargs="?",
                        help="search query, or a provenance label when --pmid-file is used")
    p_find.add_argument("--query-file", default=None,
                        help="read the exact query/provenance string from a UTF-8 file")
    p_find.add_argument("--pmid-file", default=None,
                        help="fetch this frozen JSON PMID array instead of executing ESearch")
    p_find.add_argument("--raw-pubmed-dir", default=None,
                        help="where fixed-cohort EFetch XML is frozen (default: STORE/_inputs/pubmed_raw)")
    p_find.add_argument("--pubmed-batch-size", type=int, default=100,
                        help="bounded EFetch batch size for --pmid-file (default: 100)")
    p_find.add_argument("--store", default="store")
    p_find.add_argument("--retmax", type=int, default=None, help=_RETMAX_HELP)
    p_find.add_argument("--dry-run", action="store_true",
                        help="count the records PubMed has and estimate the cost of screening "
                             "them; calls no model and writes nothing")
    p_find.add_argument("--config", default="config.json")
    p_find.add_argument("--scope", default=None,
                        help="topic/scope string the relevance judge screens against")
    p_find.add_argument("--focus", choices=["rwd", "all"], default=None,
                        help="design focus preset (default: config design_screen.focus, else rwd)")
    p_find.add_argument("--max-cost", type=float, default=None, metavar="USD",
                        help=_MAX_COST_HELP)

    p_init = sub.add_parser("init", help="create a new state.json ledger in the store")
    p_init.add_argument("store")
    p_init.add_argument("--query", default=None)

    p_intent = sub.add_parser("intent", help="set/update the screening protocol")
    p_intent.add_argument("--store", required=True)
    p_intent.add_argument("--from", dest="from_path", required=True,
                          help="path to a protocol.json")

    p_refine = sub.add_parser("intent-refine",
                              help="advisory: clarifying questions + sharper PICOS "
                                   "wording for a vague protocol (read-only)")
    p_refine.add_argument("--store", required=True)
    p_refine.add_argument("--config", default="config.json")
    p_refine.add_argument("--from", dest="from_path", default=None,
                          help="draft protocol.json to refine "
                               "(default: the store's current protocol)")

    p_status = sub.add_parser("status", help="render workflow state + next action")
    p_status.add_argument("--store", required=True)
    p_status.add_argument("--format", choices=["json", "text"], default="json")

    p_decide = sub.add_parser("decide", help="append a dated decision to the ledger")
    p_decide.add_argument("--store", required=True)
    p_decide.add_argument("note")
    p_decide.add_argument("--actor", default="user")

    p_extract = sub.add_parser("extract", help="extract claims from accepted studies")
    p_extract.add_argument("--store", required=True)
    p_extract.add_argument("--config", default="config.json")
    p_extract.add_argument("--quiet", action="store_true", help="suppress stderr progress (heartbeat still written)")
    p_extract.add_argument("--dry-run", action="store_true",
                           help="list the model calls a run would make and their estimated "
                                "cost; calls no model, uses no network, writes nothing")
    p_extract.add_argument("--study-id", action="append", default=[],
                           help="read only this study again, in full, from the stored text, and "
                                "replace its findings (repeatable)")
    p_extract.add_argument("--reextract-outdated", action="store_true",
                           help="also redo studies extracted with an earlier version or "
                                "recipe (they are kept by default)")
    p_extract.add_argument("--max-cost", type=float, default=None, metavar="USD",
                           help=_MAX_COST_HELP)

    p_label = _renamed_step("label")
    p_label.add_argument("--store", required=True)
    p_label.add_argument("--config", default="config.json")
    p_label.add_argument("--dry-run", action="store_true",
                         help="show how many findings would be classified and the estimated "
                              "cost; calls no model and writes nothing")
    p_label.add_argument("--max-cost", type=float, default=None, metavar="USD",
                         help=_MAX_COST_HELP)
    p_label.add_argument("--workers", type=int, default=None,
                         help="findings classified at the same time (default: the setting "
                              "synthesis.label.workers, else 8)")

    p_vidx = sub.add_parser(
        "vocab-index", help="build or describe the standard-vocabulary index (Athena download)")
    vidx_sub = p_vidx.add_subparsers(dest="vocab_index_cmd", required=True)
    for name, text in (("build", "build the index from the Athena files named in config"),
                       ("info", "show which Athena release the index holds")):
        p_v = vidx_sub.add_parser(name, help=text)
        p_v.add_argument("--config", default="config.json")

    p_synth = _renamed_step("synthesize")
    p_synth.add_argument("--store", required=True)
    p_synth.add_argument("--config", default="config.json")
    p_synth.add_argument("--profile", default=None,
                         help="grouping profile: a shipped name or a path "
                              "(default: config synthesis.profile, else diabetes-drugs-cancer)")

    p_code = _renamed_step("code")
    p_code.add_argument("--store", required=True)
    p_code.add_argument("--config", default="config.json")
    p_code.add_argument("--profile", default=None,
                        help="grouping profile: a shipped name or a path")
    p_code.add_argument("--workers", type=int, default=None,
                        help="terms standardized at the same time (default: the setting "
                             "synthesis.code.workers, else 8)")
    p_code.add_argument("--dry-run", action="store_true",
                        help="show how many terms would be standardized and the estimated cost; "
                             "calls no model and writes nothing")
    p_code.add_argument("--max-cost", type=float, default=None, metavar="USD",
                        help=_MAX_COST_HELP)

    p_figures = sub.add_parser(
        "read-figures",
        help="copy the numbers printed in figures and image-only tables into text for extract")
    p_figures.add_argument("--store", required=True)
    p_figures.add_argument("--config", default="config.json")
    p_figures.add_argument("--dry-run", action="store_true",
                           help="count the images and estimate the cost; no network, no model")
    p_figures.add_argument("--recompare", action="store_true",
                           help="compare the saved readings again with the current rules; free, no "
                                "network, no model. A study whose text changes is extracted again by "
                                "the next `extract`; add --dry-run to list those studies first")
    p_figures.add_argument("--study-id", action="append", default=[],
                           help="with --recompare: only this study (repeatable)")
    p_figures.add_argument("--max-cost", type=float, default=None, metavar="USD",
                           help=_MAX_COST_HELP)

    p_budget = sub.add_parser("budget", help="show or set the project's cap on model spend")
    p_budget.add_argument("--store", required=True)
    p_budget.add_argument("--set", type=float, default=None, metavar="USD", dest="set_usd",
                          help="cap total model spend for this project at this many US dollars")
    p_budget.add_argument("--clear", action="store_true", help="remove the cap")

    p_acquire = sub.add_parser("acquire-fulltext", help="recover full text without running LLM extraction")
    p_acquire.add_argument("--store", required=True)
    p_acquire.add_argument("--config", default="config.json")
    p_acquire.add_argument("--study-id", action="append", default=[],
                           help="recover selected study IDs; repeat to select several studies")

    p_normalize = sub.add_parser("normalize", help="assign canonical codes to claim facets")
    p_normalize.add_argument("--store", required=True)
    p_normalize.add_argument("--config", default="config.json")
    p_normalize.add_argument("--max-cost", type=float, default=None, metavar="USD",
                             help=_MAX_COST_HELP)
    p_normalize.add_argument(
        "--vocab-root", default=None,
        help="active versioned vocabulary directory (default: auto-discover from the app checkout)")
    p_normalize.add_argument("--quiet", action="store_true", help="suppress stderr progress (heartbeat still written)")
    p_normalize.add_argument("--bioportal", action="store_true",
                             help="force BioPortal-first grounding for this run "
                                  "(overrides config normalize.bioportal_first)")
    p_normalize.add_argument(
        "--claim-id", action="append", default=[],
        help="normalize one active claim id; repeat for an incremental batch")
    p_normalize.add_argument(
        "--claim-id-file", default=None,
        help="newline-delimited or JSON-array claim ids for an incremental batch")

    p_remediate = sub.add_parser(
        "remediate-claims",
        help="repair and reverify pipeline-owned Claim defects")
    p_remediate.add_argument("--store", required=True)
    p_remediate.add_argument("--config", default="config.json")
    p_remediate.add_argument("--dry-run", action="store_true")
    p_remediate.add_argument(
        "--finalize-unresolved", action="store_true",
        help="give remaining unsupported records a terminal exclusion disposition")

    p_curate = sub.add_parser(
        "claim-curate",
        help="build a traceable active claim set while preserving raw claims")
    p_curate.add_argument("--store", required=True)
    p_curate.add_argument(
        "--roles", default="primary,secondary,subgroup",
        help="comma-separated active roles, or 'all' (default: primary,secondary,subgroup)")
    p_curate.add_argument(
        "--apply", action="store_true",
        help="materialize curated_claims and activate its lineage manifest")

    p_canon = sub.add_parser("canonicalize", help="roll coded claims into CanonicalQuestions")
    p_canon.add_argument("--store", required=True)
    p_canon.add_argument("--hierarchical", action="store_true")
    p_canon.add_argument("--allow-incomplete", action="store_true",
                         help="audited override of the normalization completion gate")
    p_canon.add_argument("--override-reason", default=None,
                         help="required justification when --allow-incomplete is used")
    p_canon.add_argument("--outcomes", default=None,
                         help="focus filter: comma-separated claim roles "
                              "(primary,secondary,subgroup,sensitivity), 'main' "
                              "(=primary,secondary), or 'all' (default). Drops "
                              "out-of-scope sub-results; propagates to mismatch/dashboard.")

    p_mm = sub.add_parser("mismatch", help="compute question distance map + same-question clusters")
    p_mm.add_argument("--store", required=True)
    p_mm.add_argument("--threshold", type=float, default=0.25)

    p_repeats = sub.add_parser(
        "repeats", help="set aside findings that repeat an estimate already recorded for the same "
                        "study, and flag numbers that disagree (free; runs after extract by itself)")
    p_repeats.add_argument("--store", required=True)
    p_repeats.add_argument("--dry-run", action="store_true", help="count them and change nothing")
    p_repeats.add_argument("--list", action="store_true",
                           help="show the conflicts, the matches with a time window on one side only and "
                                "the possible pairs; with --dry-run: name every group it would make")
    p_repeats.add_argument("--undo", action="store_true", help="put them back")
    p_repeats.add_argument("--finding", action="append", default=None, metavar="CLAIM_ID",
                           help="with --undo: only this finding, which is then never set aside again; with "
                                "--same-as or --mark: the finding meant")
    p_repeats.add_argument("--same-as", default=None, metavar="CLAIM_ID",
                           help="set --finding aside by hand as a repeat of this one")
    p_repeats.add_argument("--mark", default=None, choices=["checked", "extraction_error", "different", "conflict", "undo"],
                           help="record a decision about --finding; 'different' takes the two of a possible "
                                "pair, or a finding that notes another number; 'conflict' says the paper prints "
                                "that result with two values (with --same-as: and sets --finding aside)")
    p_repeats.add_argument("--other", default=None, metavar="RESULT",
                           help="with --mark conflict: the second value the paper prints, when no finding holds it")
    p_repeats.add_argument("--other-place", default=None, metavar="PLACE",
                           help="with --mark conflict: where the second value is printed, e.g. 'Table 2'")
    p_repeats.add_argument("--note", default=None, help="a note kept with --same-as or --mark")

    p_term = sub.add_parser(
        "term-decision", help="say what a term means when the models could not, or read it wrongly; Group by "
                              "question then uses it, and it lasts through reruns; free")
    p_term.add_argument("--store", required=True)
    p_term.add_argument("--config", default="config.json")
    p_term.add_argument("--facet", choices=["population", "intervention", "comparator", "outcome"])
    p_term.add_argument("--term", help="the wording exactly as `results standardize-terms` shows it")
    p_term.add_argument("--means", choices=["concept", "non_use", "placebo", "usual_care", "leave_out", "undo"],
                        help="without it, the decisions made so far are listed")
    p_term.add_argument("--concept", action="append", type=int, default=[], metavar="ID",
                        help="with --means concept: the standard term's number (repeat for several)")
    p_term.add_argument("--note", default=None)

    from living_evidence.tools.step_names import command_name
    from living_evidence.tools.step_summary import STEPS as SUMMARY_STEPS
    p_summary = sub.add_parser(
        "summary", help="one step in short: where it stands, and what needs a person, ranked by its effect on "
                        "the dashboard; free")
    p_summary.add_argument("step", type=internal_key, choices=SUMMARY_STEPS,
                           metavar="{" + ",".join(command_name(k) for k in SUMMARY_STEPS) + "}")
    p_summary.add_argument("--store", required=True)
    p_summary.add_argument("--config", default="config.json")
    p_summary.add_argument("--format", choices=["json", "text"], default="json")

    p_authors = sub.add_parser(
        "first-authors", help="look up the first author of each included study at PubMed, to name studies by; free")
    p_authors.add_argument("--store", required=True)
    p_authors.add_argument("--config", default="config.json")

    p_saved = sub.add_parser(
        "results", help="show what a step saved: records and decisions (find), studies with cost (extract), "
                        "terms (standardize-terms) or estimates (classify-estimates); free")
    p_saved.add_argument("step", choices=["find", "extract", "standardize-terms", "code", "classify-estimates", "label"])
    p_saved.add_argument("--store", required=True)
    p_saved.add_argument("--needs-look", action="store_true", help="only the terms or estimates that need a look")

    p_screen = sub.add_parser(
        "screening", help="change a screening decision by hand, enter the counts of a search not run here, "
                          "or (with neither) print the flow of records; free")
    p_screen.add_argument("--store", required=True)
    p_screen.add_argument("--config", default="config.json")
    change = p_screen.add_mutually_exclusive_group()
    change.add_argument("--exclude", metavar="STUDY_ID", help="set a study and its findings aside")
    change.add_argument("--include", metavar="STUDY_ID", help="include an excluded record, if its citation verifies")
    change.add_argument("--undo", metavar="STUDY_ID", help="take a change back")
    change.add_argument("--counts", nargs=3, type=int, metavar=("SCREENED", "INCLUDED", "EXCLUDED"),
                        help="counts to show in the flow of records, marked as entered by hand")
    change.add_argument("--clear-counts", action="store_true", help="remove those counts")
    p_screen.add_argument("--note", default=None, help="why, kept with the decision")
    p_screen.add_argument("--search-date", default=None, help="with --counts; left out: not recorded")
    p_screen.add_argument("--sources", default=None, help="with --counts; left out: not recorded")

    p_results = sub.add_parser(
        "completeness-results", aliases=["abstract-results"],
        help="list the completeness check's results: each abstract's numbers with the findings "
             "they match, studies with a missing number first (free)")
    p_results.add_argument("--store", required=True)
    p_results.add_argument("--status", default=None, choices=["missing", "different", "matched"],
                           help="only studies with such a number, for example missing")

    p_note = sub.add_parser(
        "abstract-review", help="mark a study of the completeness check as reviewed, with a note, "
                                "or flag it on the dashboard; kept when the check runs again")
    p_note.add_argument("study_id")
    p_note.add_argument("--store", required=True)
    p_note.add_argument("--note", default=None)
    p_note.add_argument("--flag", action="store_true",
                        help="also flag it on the dashboard, from the next time that is built")
    p_note.add_argument("--unflag", action="store_true", help="only take the flag away")
    p_note.add_argument("--undo", action="store_true", help="remove the note, review and flag")

    p_added = sub.add_parser(
        "added-findings", help="add a finding the extraction missed, with the passage it stands in; "
                               "list or remove the ones added (free)")
    added_sub = p_added.add_subparsers(dest="added_cmd", required=True)
    p_add = added_sub.add_parser("add", help="save one finding; the passage must stand in the study's abstract "
                                             "or stored full text and print the numbers")
    p_add.add_argument("study_id")
    p_add.add_argument("--passage", required=True, help="the sentence the numbers were read from, as it stands there")
    for option, text in (("--effect", "the measure: HR, OR, RR, IRR, SHR or a difference"), ("--value", "the value"),
                         ("--outcome", "the outcome"), ("--intervention", "the drug studied"),
                         ("--comparator", "what it is compared with; the ratio is the drug relative to this"),
                         ("--population", "who was studied")):
        p_add.add_argument(option, required=True, help=text)
    for option, text in (("--low", "lower end of the interval"), ("--high", "upper end of the interval"),
                         ("--time-frame", "time window"), ("--analysis", "name of the analysis"),
                         ("--data-source", "database or registry"), ("--adjustment", "how it was adjusted"),
                         ("--note", "a note")):
        p_add.add_argument(option, default=None, help=text)
    p_gone = added_sub.add_parser("remove", help="take out a finding that was added by hand")
    p_gone.add_argument("claim_id")
    for part in (p_add, p_gone, added_sub.add_parser("list", help="the findings added by hand")):
        part.add_argument("--store", required=True)

    p_fid = _renamed_step("fidelity")
    p_fid.add_argument("--store", required=True)
    p_fid.add_argument("--config", default="config.json")
    p_fid.add_argument("--dry-run", action="store_true",
                       help="show how many studies would be checked and the estimated cost; "
                            "calls no model and writes nothing")
    p_fid.add_argument("--study-id", action="append", default=[],
                       help="check only this study again and keep the other results (repeatable)")
    p_fid.add_argument("--quiet", action="store_true", help="suppress stderr progress (heartbeat still written)")
    p_fid.add_argument("--max-cost", type=float, default=None, metavar="USD", help=_MAX_COST_HELP)

    p_dash = sub.add_parser("dashboard", help="build the self-contained dashboard.html")
    p_dash.add_argument("--store", required=True)
    p_dash.add_argument("--out", default=None)

    p_site = sub.add_parser(
        "export-site", help="write the public website of a project to a folder (free; nothing is put online)",
        description="Writes the questions as a static website: an index, one page per question, how it is made, and "
                    "tables to download. Internal notes, IDs, costs and paths are left out, passages are cut to "
                    "public_site.passage_words, and the finished folder is checked before it replaces the last one.")
    where = p_site.add_mutually_exclusive_group(required=True)
    where.add_argument("--store", help="the project's folder, such as stores/my-project")
    where.add_argument("--project", help="the project's name in the stores folder, instead of --store")
    p_site.add_argument("--out", default=None, help="the folder to write (default: public-site/<project>)")
    p_site.add_argument("--config", default="config.json")

    p_refresh = sub.add_parser("refresh", help="incremental living refresh: find->...->dashboard (P5)")
    p_refresh.add_argument("--store", required=True)
    p_refresh.add_argument("--config", default="config.json")
    p_refresh.add_argument("--quiet", action="store_true", help="suppress stderr progress (heartbeat still written)")
    p_refresh.add_argument("--retmax", type=int, default=None, help=_RETMAX_HELP)
    p_refresh.add_argument("--since", default=None, help="override mindate (YYYY-MM-DD)")
    p_refresh.add_argument("--full", action="store_true", help="ignore watermark; full pull")
    p_refresh.add_argument("--force-extract", action="store_true", help="re-extract every study")
    p_refresh.add_argument("--max-cost", type=float, default=None, metavar="USD",
                           help=_MAX_COST_HELP)

    p_rescreen = sub.add_parser("rescreen",
        help="eject stored studies now in a focus-excluded tier + cascade-delete their claims")
    p_rescreen.add_argument("--store", required=True)
    p_rescreen.add_argument("--config", default="config.json")
    p_rescreen.add_argument("--focus", choices=["rwd", "all"], default=None,
                            help="design focus preset (default: config design_screen.focus, else rwd)")

    p_xwalk = sub.add_parser("crosswalk", help="backfill vocab crosswalk ids via BioPortal (verified)")
    p_xwalk.add_argument("--vocab", required=True, help="dimension, e.g. interventions/outcomes")
    p_xwalk.add_argument("--config", default="config.json")
    p_xwalk.add_argument("--ontologies", default=None, help="csv of BioPortal acronyms")
    p_xwalk.add_argument("--overwrite", action="store_true")

    p_ingest = sub.add_parser("ingest",
                              help="convert dropped PDFs in fulltext/ingest/ and match to studies")
    p_ingest.add_argument("--store", required=True)
    p_ingest.add_argument("--dry-run", action="store_true",
                          help="only say where each waiting PDF stands; nothing is filed")
    p_ingest.add_argument("--confirm", metavar="FILE.pdf", default=None,
                          help="file one waiting PDF to the study named with --study-id, as a person's decision")
    p_ingest.add_argument("--study-id", default=None)

    p_reviewui = sub.add_parser("review-ui", help="generate the review HTML for the store")
    p_reviewui.add_argument("--store", required=True)

    p_rqueue = sub.add_parser("review-queue",
                              help="emit the ordered in-session review queue (tiers/groups)")
    p_rqueue.add_argument("--store", required=True)
    p_rqueue.add_argument("--outcomes", default=None,
                          help="focus filter: comma-separated claim roles "
                               "(primary,secondary,subgroup,sensitivity), 'main', or "
                               "'all' (default). Drops out-of-scope sub-results.")

    p_vocab = sub.add_parser("vocab", help="curate the central canonical vocab")
    vsub = p_vocab.add_subparsers(dest="vocab_cmd", required=True)
    p_vpromote = vsub.add_parser("promote", help="apply reviewer vocab edits (dry-run unless --apply)")
    p_vpromote.add_argument("file", help="vocab-edits-<slug>.json from the review UI")
    p_vpromote.add_argument("--apply", action="store_true", help="write changes (default: dry-run)")
    p_vpromote.add_argument("--store", default=None, help="store dir to record the ledger phase")
    p_vpromote.add_argument("--vocab-root", default=None,
                            help="override vocab directory (default: built-in VOCAB_ROOT)")
    p_vclear = vsub.add_parser(
        "clear-ids", help="publish a vocab release without the ontology ids a check file "
                          "marks wrong (dry-run unless --apply)")
    p_vclear.add_argument("file", help="check file: one row per id with a verdict")
    p_vclear.add_argument("--apply", action="store_true", help="write changes (default: dry-run)")
    p_vclear.add_argument("--vocab-root", default=None,
                          help="override vocab directory (default: built-in VOCAB_ROOT)")
    p_vreconcile = vsub.add_parser(
        "reconcile", help="build a recommendation-only semantic review package")
    p_vreconcile.add_argument("--vocab-root", default=None)
    p_vreconcile.add_argument("--baseline-root", default=None)
    p_vreconcile.add_argument("--store", default=None,
                              help="optional store for a non-mutating occurrence dry run")
    p_vreconcile.add_argument("--out", required=True,
                              help="output JSON review package (never activates vocab)")

    p_reviews = sub.add_parser("reviews", help="reviews overlay operations")
    reviews_sub = p_reviews.add_subparsers(dest="reviews_cmd", required=True)
    p_rimport = reviews_sub.add_parser("import", help="merge an exported reviews file")
    p_rimport.add_argument("file")
    p_rimport.add_argument("--store", required=True)

    p_rapply = reviews_sub.add_parser(
        "apply", help="write the recorded corrections to the findings, so the later steps read them (free)")
    p_rapply.add_argument("--store", required=True)

    p_rlabel = reviews_sub.add_parser(
        "label", help="correct how an estimate was classified (free; kept until the finding changes)")
    p_rlabel.add_argument("--store", required=True)
    p_rlabel.add_argument("--finding", required=True, metavar="CLAIM_ID")
    p_rlabel.add_argument("--analysis-type", default=None, choices=["main", "sensitivity", "subgroup", "unclear"])
    p_rlabel.add_argument("--adjustment", default=None,
                          choices=["unadjusted", "partly_adjusted", "fully_adjusted", "unclear"])

    p_rrecord = reviews_sub.add_parser("record", help="record one human verdict into the overlay")
    p_rrecord.add_argument("content_key")
    p_rrecord.add_argument("verdict", choices=["approve", "reject", "flag"])
    p_rrecord.add_argument("--store", required=True)
    p_rrecord.add_argument("--kind",
                           choices=["claim", "estimate", "estimand", "claim_family", "study"],
                           default="claim")
    p_rrecord.add_argument("--note", default="")
    p_rrecord.add_argument("--relevance",
                           choices=["protocol_specific", "out_of_scope", "uncertain"],
                           default=None, help="explicit claim-level scope adjudication")
    p_rrecord.add_argument("--correct", action="append", default=[],
                           metavar="PATH=RAW", help="repeatable; split on the first '='")

    p_share = sub.add_parser(
        "share", help="make one file that opens the project elsewhere, with its dashboard and results (free)")
    p_share.add_argument("--store", required=True)
    p_share.add_argument("--name", default=None, help='default: "<project> · <date>"')
    p_share.add_argument("--output", default="checkpoint-bundles", metavar="FOLDER",
                         help="folder for the file (default: checkpoint-bundles)")

    p_backup = sub.add_parser(
        "backup", help="save a full copy of the project that can be restored later (free)")
    p_backup.add_argument("--store", required=True)
    p_backup.add_argument("--name", default=None, help='default: "<project> · <date>"')
    p_backup.add_argument("--note", default=None)
    p_backup.add_argument("--list", action="store_true", help="list the project's backups instead")
    p_backup.add_argument("--edit", default=None, metavar="KEY",
                          help="change the --name or --note of a saved backup (KEY as --list shows it)")

    p_ckpt_new = sub.add_parser(
        "checkpoint-create",
        help="snapshot the store as a checkpoint (e.g. --phase dashboard after synthesize), "
             "ready for checkpoint-export")
    p_ckpt_new.add_argument("--store", required=True)
    p_ckpt_new.add_argument("--phase", required=True, choices=["dashboard"])

    p_ckpts = sub.add_parser("checkpoints", help="list checkpoints recorded for a store")
    p_ckpts.add_argument("--store", required=True)
    p_ckpts.add_argument("--phase", default=None,
                         help="filter to one phase (e.g. extract, mismatch)")
    p_ckpts.add_argument("--format", choices=["json", "text"], default="json")

    p_ckrestore = sub.add_parser("checkpoint-restore",
                                 help="restore the live store to a prior checkpoint "
                                      "(takes a safety-net checkpoint first)")
    p_ckrestore.add_argument("--store", required=True)
    p_ckrestore.add_argument("--phase", required=True)
    p_ckrestore.add_argument("--version", type=int, required=True)

    p_ckexport = sub.add_parser(
        "checkpoint-export", help="export a validated checkpoint as a portable bundle")
    p_ckexport.add_argument("--store", required=True)
    p_ckexport.add_argument("--phase", required=True)
    p_ckexport.add_argument("--version", type=int, required=True)
    p_ckexport.add_argument(
        "--output", default=None,
        help="bundle file or exchange directory (default: checkpoint-bundles)")
    p_ckexport.add_argument(
        "--owner", default=None,
        help="person or team responsible for the exported bundle")
    p_ckexport.add_argument("--format", choices=["json", "text"], default="json")

    p_bundles = sub.add_parser(
        "checkpoint-bundles", help="list portable bundles in an exchange directory")
    p_bundles.add_argument("--root", default="checkpoint-bundles")
    p_bundles.add_argument("--format", choices=["json", "text"], default="json")

    p_binspect = sub.add_parser(
        "checkpoint-bundle-inspect", help="validate a portable checkpoint bundle")
    p_binspect.add_argument("bundle")
    p_binspect.add_argument(
        "--target-store", default=None,
        help="also validate import compatibility for this proposed new store")
    p_binspect.add_argument("--format", choices=["json", "text"], default="json")

    p_bimport = sub.add_parser(
        "checkpoint-bundle-import", help="import a portable bundle into a new store")
    p_bimport.add_argument("bundle")
    p_bimport.add_argument("--target-store", required=True)
    p_bimport.add_argument("--project-name", default=None)
    p_bimport.add_argument("--dry-run", action="store_true")
    p_bimport.add_argument("--format", choices=["json", "text"], default="json")

    p_auth = sub.add_parser("auth", help="manage web-interface accounts")
    auth_sub = p_auth.add_subparsers(dest="auth_cmd", required=True)
    p_auth_create = auth_sub.add_parser("create-admin", help="create an administrator account")
    p_auth_create.add_argument("--db", required=True, help="authentication SQLite database")
    p_auth_create.add_argument("--email", required=True)
    p_auth_create.add_argument("--name", required=True)
    p_auth_list = auth_sub.add_parser("list", help="list accounts")
    p_auth_list.add_argument("--db", required=True)
    p_auth_reset = auth_sub.add_parser("reset-password", help="issue a temporary password")
    p_auth_reset.add_argument("--db", required=True)
    p_auth_reset.add_argument("--email", required=True)

    args = parser.parse_args(argv)
    args.command = internal_key(args.command)     # spend and the ledger keep the old keys

    refusal = session.begin(args)
    if refusal is not None:
        print(json.dumps(refusal))
        return 1
    if hasattr(args, "config"):
        for warning in config_warnings(args.config):
            print(f"warning: {args.config}: {warning}", file=sys.stderr)
        from living_evidence.tools.effective_settings import announce
        try:
            announce(args.command, load_config(args.config), store=getattr(args, "store", None),
                     focus=getattr(args, "focus", None), profile=getattr(args, "profile", None),
                     workers=getattr(args, "workers", None))
        except (ValueError, OSError):
            pass                     # the command itself reports a config it cannot read

    if args.command == "budget":
        from living_evidence.tools.cost.session import total_spent
        from living_evidence.tools.state.io import load_state, save_state
        try:
            state = load_state(args.store)
        except FileNotFoundError:
            print(json.dumps({"error": f"no state.json in {args.store}; run `init` first"}))
            return 1
        except ValueError as exc:
            print(json.dumps({"error": f"corrupt state.json in {args.store}: {exc}"}))
            return 1
        if args.set_usd is not None and args.clear:
            print(json.dumps({"error": "use either --set or --clear, not both"}))
            return 1
        if args.set_usd is not None:
            if args.set_usd < 0:
                print(json.dumps({"error": "--set must be zero or more"}))
                return 1
            state.budget_usd = args.set_usd
            save_state(state, args.store)
        elif args.clear:
            state.budget_usd = None
            save_state(state, args.store)
        spent = total_spent(state)
        print(json.dumps({
            "budget_usd": state.budget_usd,
            "spent_usd": round(spent, 4),
            "remaining_usd": (None if state.budget_usd is None
                              else round(max(0.0, state.budget_usd - spent), 4)),
            "spent_by_command": {k: round(v, 4) for k, v in sorted(state.spend_usd.items())},
        }))
        return 0

    if args.command == "auth":
        from living_evidence.webapp.auth import AuthStore, PasswordRejected
        store = AuthStore(args.db)
        if args.auth_cmd == "create-admin":
            password = getpass.getpass("Password: ")
            confirmation = getpass.getpass("Password again: ")
            if password != confirmation:
                print(json.dumps({"error": "passwords differ"}))
                return 1
            try:
                user = store.create_user(args.email, args.name, password, role="admin",
                                         must_change_password=False, actor="cli")
            except (ValueError, PasswordRejected) as exc:
                print(json.dumps({"error": str(exc)}))
                return 1
            print(json.dumps({"created": True, "user": user}))
            return 0
        if args.auth_cmd == "list":
            print(json.dumps({"users": store.list_users()}))
            return 0
        if args.auth_cmd == "reset-password":
            user = store.get_user_by_email(args.email)
            if not user:
                print(json.dumps({"error": "account not found"}))
                return 1
            password = store.reset_password(user["id"], actor="cli")
            print(json.dumps({"email": user["email"], "temporary_password": password}))
            return 0

    if args.command == "validate":
        try:
            errors = validate_file(args.path)
        except (FileNotFoundError, IsADirectoryError, PermissionError) as exc:
            print(json.dumps({"valid": False, "errors": [f"cannot read file: {exc}"]}))
            return 1
        print(json.dumps({"valid": not errors, "errors": errors}))
        return 0 if not errors else 1

    if args.command == "read":
        try:
            obj = read_node(args.path)
        except (FileNotFoundError, IsADirectoryError, PermissionError, ValueError) as exc:
            print(json.dumps({"error": str(exc)}))
            return 1
        from living_evidence.tools.review.overlay import Overlay, apply_to_study, apply_to_claim
        from living_evidence.tools.review.reviews_io import reviews_path
        from living_evidence.tools.schema.models import Study, Claim
        node_path = Path(args.path)
        store = node_path.parent.parent           # studies|claims/<file>.json -> store dir
        rp = reviews_path(store, store.name)
        if rp.exists():
            ov = Overlay.load(rp)
            if isinstance(obj, Study):
                obj, _ = apply_to_study(obj, ov)
            elif isinstance(obj, Claim):
                obj, _ = apply_to_claim(obj, ov)
        print(json.dumps(obj.model_dump(mode="json")))
        return 0

    if args.command == "init":
        from living_evidence.tools.state.ledger import new_state
        from living_evidence.tools.state.io import save_state, state_path
        if state_path(args.store).exists():
            print(json.dumps({"error": f"state.json already exists in {args.store}"}))
            return 1
        save_state(new_state(args.store, now=_now(), query=args.query), args.store)
        print(json.dumps({"created": True, "store": args.store}))
        return 0

    if args.command == "intent":
        from living_evidence.tools.state.ledger import Protocol, set_protocol
        from living_evidence.tools.state.io import load_state, save_state
        try:
            state = load_state(args.store)
        except FileNotFoundError:
            print(json.dumps({"error": f"no state.json in {args.store}; run `init` first"}))
            return 1
        try:
            raw = json.loads(Path(args.from_path).read_text(encoding="utf-8"))
            protocol = Protocol.model_validate(raw)
        except (FileNotFoundError, json.JSONDecodeError, ValueError) as exc:
            print(json.dumps({"error": f"bad protocol file: {exc}"}))
            return 1
        p = set_protocol(state, protocol, now=_now())
        save_state(state, args.store)
        print(json.dumps({"version": p.version, "scope_string": p.scope_string}))
        return 0

    if args.command == "intent-refine":
        from living_evidence.tools.intent.refine import refine_picos
        cfg = {}
        cfg_path = Path(args.config)
        if cfg_path.exists():
            try:
                cfg = strip_placeholders(json.loads(cfg_path.read_text(encoding="utf-8")))
            except json.JSONDecodeError as exc:
                print(json.dumps({"error": f"{args.config} is not valid JSON: {exc}"}))
                return 1
        picos: dict = {}
        research_question = ""
        if args.from_path:
            try:
                raw = json.loads(Path(args.from_path).read_text(encoding="utf-8"))
            except (FileNotFoundError, json.JSONDecodeError) as exc:
                print(json.dumps({"error": f"bad draft file: {exc}"}))
                return 1
            picos = raw.get("picos") or {}
            research_question = raw.get("research_question") or ""
        else:
            from living_evidence.tools.state.io import load_state
            try:
                state = load_state(args.store)
            except FileNotFoundError:
                print(json.dumps({"error": f"no state.json in {args.store}; run "
                                           "`init`/`intent` first, or pass --from a draft"}))
                return 1
            except ValueError as exc:
                print(json.dumps({"error": f"corrupt state.json: {exc}"}))
                return 1
            if state.protocol is None:
                print(json.dumps({"error": "no protocol set; pass --from a draft protocol.json"}))
                return 1
            picos = state.protocol.picos.model_dump()
            research_question = state.protocol.research_question

        agent = None
        access = model_access(cfg, [refine_model(cfg)])
        if access:
            from living_evidence.agent.openrouter_intent import OpenRouterIntentRefiner
            agent = OpenRouterIntentRefiner(access, refine_model(cfg))
        result = refine_picos(picos, research_question, agent=agent)
        print(json.dumps(result))
        return 0

    if args.command == "status":
        from living_evidence.tools.state.ledger import next_action
        from living_evidence.tools.state.io import load_state
        try:
            state = load_state(args.store)
        except FileNotFoundError:
            print(json.dumps({"error": f"no state.json in {args.store}; run `init` first"}))
            return 1
        except ValueError as exc:
            print(json.dumps({"error": f"corrupt state.json in {args.store}: {exc}"}))
            return 1
        nxt = next_action(state, store_dir=args.store)
        # Report what the store holds, not everything its ledger remembers.
        from living_evidence.tools.state.materialized import stored_phases
        state.phases, without_results = stored_phases(state, args.store)
        if args.format == "json":
            doc = state.model_dump(mode="json")
            doc["next_action"] = nxt
            doc["phases_without_results"] = without_results
            print(json.dumps(doc))
            return 0
        query = project_query(args.store, state)
        if query is None and state.query:
            query = f"not on record ({state.query} names a fixed set of papers)"
        lines = [f"store: {state.store_path}", f"query: {query or '-'}"]
        if state.protocol:
            lines.append(f"protocol: v{state.protocol.version} - {state.protocol.scope_string}")
        else:
            lines.append("protocol: (none)")
        prog_path = Path(args.store) / ".progress.json"
        if prog_path.exists():
            try:
                pg = json.loads(prog_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                pg = None
            if pg and not pg.get("done"):
                bits = f"{pg.get('phase')} {pg.get('i')}/{pg.get('n')}"
                if pg.get("pct") is not None:
                    bits += f" ({pg['pct']}%)"
                ago = ""
                try:
                    from datetime import datetime
                    delta = datetime.fromisoformat(_now()) - datetime.fromisoformat(pg["updated"])
                    ago = f", updated {int(delta.total_seconds())}s ago"
                except (ValueError, KeyError, TypeError):
                    pass
                lines.append(f"running: {bits}{ago}")
        if state.spend_usd or state.budget_usd is not None:
            spent = sum(state.spend_usd.values())
            lines.append(f"spend: ${spent:.2f}" + (
                f" of ${state.budget_usd:.2f} budget" if state.budget_usd is not None
                else " on model calls (no budget set)"))
        lines.append("phases:")
        for name, ph in state.phases.items():
            counts = ", ".join(f"{k}={v}" for k, v in ph.counts.items())
            lines.append(f"  {phase_name(name, ph.counts)}: {ph.status.value}" + (f" ({counts})" if counts else ""))
        if without_results:
            lines.append(f"note: the ledger also lists {', '.join(map(phase_name, without_results))} from an "
                         "earlier run; this store holds no such results, so they are not shown")
        if state.decisions:
            lines.append(f"decisions: {len(state.decisions)} (latest: {state.decisions[-1].note})")
        rv = state.phases.get("review")
        if rv and rv.counts:
            lines.append("review: " + ", ".join(f"{k}={v}" for k, v in rv.counts.items()))
        lines.append(f"next: {nxt}")
        print("\n".join(lines))
        return 0

    if args.command == "decide":
        from living_evidence.tools.state.ledger import add_decision
        from living_evidence.tools.state.io import load_state, save_state
        try:
            state = load_state(args.store)
        except FileNotFoundError:
            print(json.dumps({"error": f"no state.json in {args.store}; run `init` first"}))
            return 1
        except ValueError as exc:
            print(json.dumps({"error": f"corrupt state.json in {args.store}: {exc}"}))
            return 1
        add_decision(state, note=args.note, actor=args.actor, now=_now())
        save_state(state, args.store)
        print(json.dumps({"decisions": len(state.decisions)}))
        return 0

    if args.command == "find":
        from living_evidence.tools.sources import pubmed, clinicaltrials
        from living_evidence.tools.digest.gate import (
            GateUnreachable, SubprocessGate, preflight_gate, resolve_gate)
        from living_evidence.tools.pipeline import find_digest as _find_digest

        cfg_path = Path(args.config)
        try:
            cfg = load_config(cfg_path)
        except ValueError as exc:
            print(json.dumps({"error": str(exc)}))
            return 1
        if args.query and args.query_file:
            print(json.dumps({"error": "provide either query or --query-file, not both"}))
            return 1
        if args.query_file:
            query_path = Path(args.query_file)
            if not query_path.is_file():
                print(json.dumps({"error": f"query file not found: {query_path}"}))
                return 1
            query = query_path.read_text(encoding="utf-8").strip()
        else:
            query = (args.query or "").strip()
        if not query:
            print(json.dumps({"error": "find requires query or --query-file"}))
            return 1
        if is_cohort_label(query) and not args.pmid_file:
            print(json.dumps({"error": f"{query!r} names a fixed set of papers; it is not a "
                                       "PubMed search"}))
            return 1
        if args.retmax is not None and args.retmax < 1:
            print(json.dumps({"error": "--retmax must be 1 or more"}))
            return 1
        if args.dry_run:
            from living_evidence.tools.schema.steps import find_estimate
            if args.pmid_file:
                print(json.dumps({"error": "--dry-run prices a search; it does not take --pmid-file"}))
                return 1
            try:
                if args.retmax is None:      # refuse here what the run itself would refuse
                    records_to_screen(args.store, cfg, query=query)
                estimate = find_estimate(args.store, cfg, query=query, retmax=args.retmax)
            except StepError as exc:
                print(json.dumps({"error": str(exc)}))
                return 1
            print(json.dumps({"dry_run": True, **estimate}))
            return 0

        api_key = cfg.get("ncbi_api_key")
        # The gate is mandatory and fail-closed. Check that it can start before
        # searching or paying for screening: otherwise every study would be
        # queued as unverifiable after the screening models had been paid for.
        gate_setup = resolve_gate(cfg, cfg_path)
        try:
            preflight_gate(gate_setup)
        except GateUnreachable as exc:
            print(json.dumps({"error": (
                f"citation gate cannot start: {exc}. "
                "Nothing was searched or screened.")}))
            return 1

        # Resolve screening intent: explicit --scope wins (plain string); else
        # build a full ScreeningProtocol from the persisted protocol so the
        # judge sees the WHOLE intent (PICOS + inclusion/exclusion), not just
        # the scope summary. state.json is the single source of truth.
        from living_evidence.tools.find.relevance import ScreeningProtocol
        from living_evidence.tools.state.io import state_path, load_state, save_state
        from living_evidence.tools.state.ledger import record_run
        scope: "ScreeningProtocol | str | None" = args.scope
        state = None
        if state_path(args.store).exists():
            try:
                state = load_state(args.store)
            except ValueError as exc:
                print(json.dumps({"error": f"corrupt state.json: {exc}"}))
                return 1
            if scope is None and state.protocol is not None:
                p = state.protocol
                scope = ScreeningProtocol(
                    research_question=p.research_question,
                    population=p.picos.population,
                    intervention=p.picos.intervention,
                    comparator=p.picos.comparator,
                    outcome=p.picos.outcome,
                    study_design=p.picos.study_design,
                    inclusion=list(p.inclusion),
                    exclusion=list(p.exclusion),
                    scope_string=p.scope_string,
                )

        # Design-tier screening policy is configurable; an explicit
        # excluded_tiers set wins, else the named focus preset (--focus
        # overrides config design_screen.focus), else DEFAULT_FOCUS. The
        # effective focus also decides whether to fetch the CT.gov trial
        # stream: under "rwd" trials are skipped (passed as []).
        from living_evidence.tools.sources.design import (
            resolve_excluded_tiers, resolve_focus_name)
        ds = cfg.get("design_screen", {})
        explicit = set(ds["excluded_tiers"]) if "excluded_tiers" in ds else None
        focus = args.focus or ds.get("focus")
        excluded_tiers = resolve_excluded_tiers(focus, explicit)
        fetch_trials = resolve_focus_name(focus, explicit) != "rwd"

        retrieval_audit = {}
        if args.pmid_file:
            cohort_path = Path(args.pmid_file)
            if not cohort_path.is_file():
                print(json.dumps({"error": f"PMID file not found: {cohort_path}"}))
                return 1
            try:
                cohort = json.loads(cohort_path.read_text(encoding="utf-8"))
            except json.JSONDecodeError as exc:
                print(json.dumps({"error": f"PMID file is not valid JSON: {exc}"}))
                return 1
            if not isinstance(cohort, list):
                print(json.dumps({"error": "PMID file must contain a JSON array"}))
                return 1
            raw_dir = (Path(args.raw_pubmed_dir) if args.raw_pubmed_dir
                       else Path(args.store) / "_inputs" / "pubmed_raw")
            if raw_dir.exists() and any(raw_dir.iterdir()):
                print(json.dumps({"error": f"raw PubMed directory is not empty: {raw_dir}"}))
                return 1
            try:
                records = pubmed.fetch_pubmed_ids(
                    cohort, api_key=api_key, audit=retrieval_audit,
                    raw_dir=raw_dir, batch_size=args.pubmed_batch_size,
                )
            except ValueError as exc:
                print(json.dumps({"error": str(exc)}))
                return 1
            retrieval_audit.update({
                "query": query,
                "cohort_file": str(cohort_path),
                "cohort_file_sha256": hashlib.sha256(cohort_path.read_bytes()).hexdigest(),
                "raw_pubmed_dir": str(raw_dir),
            })
            # This mode is deliberately PMID-cohort-only. Never expand it with a
            # live ClinicalTrials.gov search, even under the broader focus.
            trials = []
            retmax = len(cohort)
        else:
            try:
                retmax = args.retmax or max(1, records_to_screen(args.store, cfg, query=query))
            except StepError as exc:
                print(json.dumps({"error": str(exc)}))
                return 1
            records = pubmed.search_pubmed(query, retmax=retmax, api_key=api_key,
                                           audit=retrieval_audit)
            trials = (clinicaltrials.search_clinicaltrials(query, page_size=retmax)
                      if fetch_trials else [])
        gate = SubprocessGate(gate_setup.cmd, env=gate_setup.env)

        judge = build_screener(cfg)

        # Manual-review flagging threshold (accepted-but-uncertain); configurable.
        rf = cfg.get("review_flag", {})
        review_min_conf = rf.get("min_confidence", _find_digest.DEFAULT_REVIEW_MIN_CONFIDENCE)

        try:
            result = _find_digest.run_find_digest(
                records, trials, gate=gate, store_dir=args.store,
                judge=judge, query=query, scope=scope,
                excluded_tiers=excluded_tiers,
                review_min_confidence=review_min_conf,
                retrieval_audit=retrieval_audit, workers=workers_in(cfg, "find"))
        except GateUnreachable as exc:
            # Raised by the test lookup made before any screening call.
            print(json.dumps({"error": (
                f"citation gate cannot verify: {exc}. Nothing was screened.")}))
            return 1
        result = note_unscreened(result, retrieval_audit, retmax)

        if state is not None:
            record_run(state, result, now=_now())
            save_state(state, args.store)
            checkpoint_after(state, args.store, "find",
                             config={"retmax": retmax, "focus": focus,
                                     "retrieval_mode": ("fixed_pmids" if args.pmid_file
                                                        else "query"),
                                     "pmid_file_sha256": retrieval_audit.get("cohort_file_sha256"),
                                     "pubmed_batch_size": (args.pubmed_batch_size
                                                           if args.pmid_file else None),
                                     "relevance_judge": cfg.get("relevance_judge") if judge else None},
                             counts=result, now=_now())

        print(json.dumps(result))
        return 0

    if args.command == "acquire-fulltext":
        from living_evidence.tools.pipeline.extract_run import run_acquire_fulltext
        from living_evidence.tools.sources import doi_oa, pmc_cloud, pubmed
        from living_evidence.tools.state.io import state_path, load_state, save_state
        from living_evidence.tools.state.ledger import record_fulltext_acquisition

        cfg_path = Path(args.config)
        try:
            cfg = strip_placeholders(json.loads(cfg_path.read_text(encoding="utf-8"))) if cfg_path.exists() else {}
            state = load_state(args.store) if state_path(args.store).exists() else None
        except (ValueError, OSError) as exc:
            print(json.dumps({"error": str(exc)}))
            return 1
        result = run_acquire_fulltext(
            args.store, fetch=pubmed._default_fetch, api_key=cfg.get("ncbi_api_key"),
            oa_fetch=doi_oa._default_fetch, openalex_fetch=doi_oa._default_fetch,
            pmc_cloud_fetch=pmc_cloud._default_fetch,
            unpaywall_email=cfg.get("unpaywall_email"), study_ids=args.study_id or None)
        if state is not None:
            record_fulltext_acquisition(state, result, now=_now())
            save_state(state, args.store)
        print(json.dumps(result))
        return 1 if result.get("fulltext_errors") else 0

    if args.command == "extract":
        from living_evidence.tools.pipeline.extract_run import run_extract
        from living_evidence.tools.state.io import state_path, load_state, save_state
        from living_evidence.tools.state.ledger import record_extract
        from living_evidence.tools.sources import pubmed

        try:
            cfg = load_config(args.config)
        except ValueError as exc:
            print(json.dumps({"error": str(exc)}))
            return 1
        api_key = cfg.get("ncbi_api_key")
        try:
            access = "dry-run" if args.dry_run else extraction_access(cfg)
        except StepError as exc:
            print(json.dumps({"error": str(exc)}))
            return 1

        state = None
        scope = None
        if state_path(args.store).exists():
            try:
                state = load_state(args.store)
            except ValueError as exc:
                print(json.dumps({"error": f"corrupt state.json: {exc}"}))
                return 1
            if state.protocol is not None:
                scope = state.protocol.scope_string

        ex = cfg.get("extract", {})
        chunking = ex.get("chunking", {})
        # Verification is folded into extract (dual verifier + judge); per-key
        # fallback to the extract trio. Skipped only if explicitly disabled.
        models, verify_enabled = extraction_models(cfg)
        extractor = build_extractor(cfg, access, models)

        only = args.study_id or None
        missing = [s for s in only or () if not (Path(args.store) / "studies" / f"{s}.json").is_file()]
        if missing:
            print(json.dumps({"error": f"no such study in this project: {', '.join(missing)}"}))
            return 1
        if args.dry_run:
            # Works from what is on disk only: no model, no network, no writes.
            from living_evidence.tools.cost.prices import price_table
            from living_evidence.tools.pipeline.extract_plan import plan_extract, with_estimate
            plan = plan_extract(args.store, extractor, scope=scope, study_ids=only,
                                reextract_outdated=args.reextract_outdated,
                                numeric_claims_only=ex.get("numeric_claims_only") is True)
            print(json.dumps(with_estimate(plan, models, price_table(cfg),
                                           verify=verify_enabled)))
            return 0

        verifier = build_verifier(access, models) if verify_enabled else None

        from living_evidence.tools.progress import make_emitter, finalize_progress
        on_progress = make_emitter(args.store, quiet=args.quiet)
        from living_evidence.tools.sources import doi_oa, pmc_cloud
        result = run_extract(args.store, extractor, scope=scope,
                             fetch=pubmed._default_fetch, api_key=api_key, verifier=verifier,
                             openalex_fetch=doi_oa._default_fetch,
                             pmc_cloud_fetch=pmc_cloud._default_fetch,
                             unpaywall_email=cfg.get("unpaywall_email"),
                             on_progress=on_progress,
                             reextract_outdated=args.reextract_outdated,
                             study_ids=only, look_online=not only,
                             workers=workers_in(cfg, "extract"),
                             numeric_claims_only=ex.get("numeric_claims_only") is True)
        finalize_progress(args.store, "extract")

        if state is not None:
            record_extract(state, result, now=_now(), one_study=bool(only))
            save_state(state, args.store)
            checkpoint_after(state, args.store, "extract",
                             config={"extractor_a_model": models["extractor_a"],
                                     "extractor_b_model": models["extractor_b"],
                                     "judge_model": models["judge"],
                                     "chunking": chunking,
                                     "verify_enabled": verify_enabled},
                             counts=result, now=_now())

        if session.meter is not None:
            result = {**result, "spent_usd": round(session.meter.spent_usd, 4)}
        print(json.dumps(result))
        return 0

    if args.command == "vocab-index":
        from living_evidence.tools.synthesis.athena import (
            VocabularyMissing, build_index, open_index, vocabulary_paths)
        try:
            cfg = load_config(args.config)
            athena_dir, index_path = vocabulary_paths(cfg, args.config)
            if args.vocab_index_cmd == "build":
                info = build_index(athena_dir, index_path,
                                   on_progress=lambda message: print(message, file=sys.stderr))
                print(json.dumps({**info, "index": str(index_path)}))
            else:
                index = open_index(cfg, args.config)
                print(json.dumps({**index.meta(), "index": str(index.path),
                                  "release": index.release()}))
        except (ValueError, VocabularyMissing) as exc:
            print(json.dumps({"error": str(exc)}))
            return 1
        return 0

    if args.command == "synthesize":
        try:
            print(json.dumps(synthesize_step(args.store, load_config(args.config), args.config,
                                              profile_name=args.profile)))
        except (ValueError, StepError) as exc:
            print(json.dumps({"error": str(exc)}))
            return 1
        return 0

    if args.command == "read-figures":
        from living_evidence.tools.pipeline.figure_run import figures_step, recompare_figures
        if args.recompare:
            print(json.dumps(recompare_figures(args.store, study_ids=args.study_id or None,
                                               dry_run=args.dry_run)))
            return 0
        if args.study_id:
            print(json.dumps({"error": "--study-id works only with --recompare"}))
            return 1
        try:
            result = figures_step(args.store, load_config(args.config), dry_run=args.dry_run)
        except (ValueError, StepError) as exc:
            print(json.dumps({"error": str(exc)}))
            return 1
        if session.meter is not None and not args.dry_run:
            result = {**result, "spent_usd": round(session.meter.spent_usd, 4)}
        print(json.dumps(result))
        return 0

    if args.command == "code":
        try:
            result = code_step(args.store, load_config(args.config), args.config,
                                profile_name=args.profile, workers=args.workers,
                                dry_run=args.dry_run)
        except (ValueError, StepError) as exc:
            print(json.dumps({"error": str(exc)}))
            return 1
        if session.meter is not None and not args.dry_run:
            result = {**result, "spent_usd": round(session.meter.spent_usd, 4)}
        print(json.dumps(result))
        return 0

    if args.command == "label":
        try:
            result = label_step(args.store, load_config(args.config), workers=args.workers,
                                 dry_run=args.dry_run)
        except (ValueError, StepError) as exc:
            print(json.dumps({"error": str(exc)}))
            return 1
        if session.meter is not None and not args.dry_run:
            result = {**result, "spent_usd": round(session.meter.spent_usd, 4)}
        print(json.dumps(result))
        return 0

    if args.command == "normalize":
        from living_evidence.tools.pipeline.normalize_run import run_normalize
        from living_evidence.tools.state.io import state_path, load_state, save_state
        from living_evidence.tools.state.ledger import record_normalize
        cfg = strip_placeholders(json.loads(Path(args.config).read_text(encoding="utf-8"))) if Path(args.config).exists() else {}
        if getattr(args, "bioportal", False):
            cfg.setdefault("normalize", {})["bioportal_first"] = True
        backend, api_key = normalize_access(cfg)
        if not api_key:
            print(json.dumps({"error": normalize_refusal(cfg, backend)}))
            return 1
        normalizer = _build_normalizer(cfg, api_key)
        selected_claim_ids = {value.strip() for value in args.claim_id if value.strip()}
        if args.claim_id_file:
            claim_id_path = Path(args.claim_id_file)
            try:
                raw_claim_ids = claim_id_path.read_text(encoding="utf-8")
            except OSError as exc:
                print(json.dumps({"error": f"cannot read claim id file: {exc}"}))
                return 1
            try:
                parsed_claim_ids = json.loads(raw_claim_ids)
            except json.JSONDecodeError:
                parsed_claim_ids = [line.strip() for line in raw_claim_ids.splitlines()
                                    if line.strip()]
            if not isinstance(parsed_claim_ids, list) or not all(
                    isinstance(value, str) for value in parsed_claim_ids):
                print(json.dumps({"error": "claim id file must contain a JSON array of strings "
                                           "or one claim id per line"}))
                return 1
            selected_claim_ids.update(value.strip() for value in parsed_claim_ids
                                      if value.strip())
        from living_evidence.tools.progress import make_emitter, finalize_progress
        on_progress = make_emitter(args.store, quiet=args.quiet)
        result = run_normalize(args.store, normalizer, on_progress=on_progress,
                               run_config=cfg.get("normalize", {}),
                               vocab_root=Path(args.vocab_root) if args.vocab_root else None,
                               claim_ids=selected_claim_ids or None)
        finalize_progress(args.store, "normalize")
        if state_path(args.store).exists():
            state = load_state(args.store)
            record_normalize(state, result, now=_now())
            save_state(state, args.store)
            nz = cfg.get("normalize", {})
            checkpoint_after(state, args.store, "normalize",
                             config={"dual": bool(nz.get("dual")), "model": nz.get("model"),
                                     "a_model": nz.get("a_model"), "b_model": nz.get("b_model"),
                                     "bioportal_first": bool(nz.get("bioportal_first")),
                                     "resilience": nz.get("resilience", {})},
                             counts=result, now=_now())
        print(json.dumps(result))
        return 0

    if args.command == "remediate-claims":
        from living_evidence.tools.remediation.claims import run_claim_remediation
        cfg_path = Path(args.config)
        try:
            cfg = (strip_placeholders(json.loads(cfg_path.read_text(encoding="utf-8")))
                   if cfg_path.exists() else {})
        except json.JSONDecodeError as exc:
            print(json.dumps({"error": f"{args.config} is not valid JSON: {exc}"}))
            return 1
        models, _ = extraction_models(cfg)
        access = model_access(cfg, [models[role] for role in ("verifier_a", "verifier_b", "verify_judge")])
        verifier = build_verifier(access, models) if access else None
        result = run_claim_remediation(
            args.store, verifier=verifier,
            finalize_unresolved=args.finalize_unresolved,
            dry_run=args.dry_run,
            on_progress=(lambda event: print(
                json.dumps({
                    "remediation_progress": {
                        "processed": event["claims_processed"],
                        "total": event["claims_targeted"],
                        "claim_id": event["last_claim_id"],
                        "outcome": event["last_outcome"],
                    }
                }), file=sys.stderr, flush=True)),
        )
        print(json.dumps(result))
        return 0

    if args.command == "claim-curate":
        from living_evidence.tools.claims.curation import build_claim_curation
        from living_evidence.tools.claims.role import ROLES, parse_roles
        try:
            parsed = parse_roles(args.roles)
        except ValueError as exc:
            print(json.dumps({"error": str(exc)}))
            return 1
        roles = frozenset(ROLES if parsed is None else parsed)
        result = build_claim_curation(args.store, apply=args.apply, roles=roles)
        print(json.dumps(result))
        return 0

    if args.command == "crosswalk":
        from living_evidence.tools.normalize.vocab import Vocab
        from living_evidence.tools.normalize.crosswalk import crosswalk_vocab, DEFAULT_ONTOLOGIES
        cfg = strip_placeholders(json.loads(Path(args.config).read_text(encoding="utf-8"))) if Path(args.config).exists() else {}
        key = cfg.get("bioportal_api_key")
        if not key:
            print(json.dumps({"error": "bioportal_api_key not set in config.json "
                                       "(crosswalk needs verified ontology lookups)"}))
            return 1
        from living_evidence.agent.bioportal import (
            BioPortalCrosswalkClient, is_configured_api_key,
        )
        if not is_configured_api_key(key):
            print(json.dumps({"error": "bioportal_api_key is not configured "
                                       "(crosswalk needs verified ontology lookups)"}))
            return 1
        client = BioPortalCrosswalkClient(key)
        onts = tuple(args.ontologies.split(",")) if args.ontologies else DEFAULT_ONTOLOGIES
        vocab = Vocab.load(args.vocab)
        result = crosswalk_vocab(vocab, client, ontologies=onts, overwrite=args.overwrite)
        result["vocab"] = args.vocab
        print(json.dumps(result))
        return 0

    if args.command == "canonicalize":
        from living_evidence.tools.canonical.rollup import build_canonical_questions
        from living_evidence.tools.claims.role import parse_roles
        from living_evidence.tools.state.io import state_path, load_state, save_state
        from living_evidence.tools.state.ledger import record_aggregate
        try:
            roles = parse_roles(args.outcomes)
        except ValueError as exc:
            print(json.dumps({"error": str(exc)}))
            return 1
        try:
            result = build_canonical_questions(
                args.store, hierarchical=args.hierarchical, roles=roles,
                allow_incomplete=args.allow_incomplete,
                override_reason=args.override_reason)
        except Exception as exc:
            from living_evidence.tools.normalize.resilience import NormalizationGateError
            if isinstance(exc, NormalizationGateError):
                print(json.dumps({"error": str(exc), "stage": "normalization_completion_gate"}))
                return 2
            raise
        if state_path(args.store).exists():
            state = load_state(args.store)
            record_aggregate(state, result, now=_now())
            save_state(state, args.store)
            checkpoint_after(state, args.store, "canonicalize",
                             config={"hierarchical": args.hierarchical},
                             counts=result, now=_now())
        print(json.dumps(result))
        return 0

    if args.command == "mismatch":
        from living_evidence.tools.mismatch.compute import build_distance_map
        from living_evidence.tools.mismatch.cluster import build_clusters
        from living_evidence.tools.state.io import state_path, load_state, save_state
        from living_evidence.tools.state.ledger import record_mismatch
        dmap = build_distance_map(args.store, formal_only=True)
        clus = build_clusters(args.store, threshold=args.threshold)
        out = {"pairs": dmap["pairs"], "clusters": clus["clusters"],
               "threshold": clus["threshold"],
               "eligible_questions": clus["eligible_questions"],
               "excluded_questions": clus["excluded_questions"],
               "comparable_pairs": dmap["comparable_pairs"],
               "incomparable_pairs": dmap["incomparable_pairs"]}
        mm_dir = Path(args.store) / "mismatch"
        mm_dir.mkdir(parents=True, exist_ok=True)
        (mm_dir / "map.json").write_text(json.dumps(out, indent=2, ensure_ascii=False) + "\n",
                                         encoding="utf-8")
        conflicting = sum(1 for c in clus["clusters"]
                          if c.get("agreement", {}).get("verdict") == "conflicting")
        result = {"pairs": len(dmap["pairs"]), "clusters": len(clus["clusters"]),
                  "conflicting_clusters": conflicting,
                  "eligible_questions": clus["eligible_questions"],
                  "excluded_questions": len(clus["excluded_questions"]),
                  "comparable_pairs": dmap["comparable_pairs"],
                  "incomparable_pairs": dmap["incomparable_pairs"]}
        if state_path(args.store).exists():
            state = load_state(args.store)
            record_mismatch(state, result, now=_now())
            save_state(state, args.store)
            checkpoint_after(state, args.store, "mismatch",
                             config={"threshold": args.threshold},
                             counts=result, now=_now())
        print(json.dumps(result))
        return 0

    if args.command == "fidelity":
        from living_evidence.tools.fidelity.run import run_fidelity
        from living_evidence.tools.fidelity.judge import FakeFidelityJudge
        from living_evidence.tools.state.io import state_path, load_state, save_state
        from living_evidence.tools.state.ledger import record_fidelity
        cfg = {}
        cfg_path = Path(args.config)
        if cfg_path.exists():
            try:
                cfg = strip_placeholders(json.loads(cfg_path.read_text(encoding="utf-8")))
            except json.JSONDecodeError as exc:
                print(json.dumps({"error": f"{args.config} is not valid JSON: {exc}"}))
                return 1
        only = args.study_id or None
        missing = [s for s in only or () if not (Path(args.store) / "studies" / f"{s}.json").is_file()]
        if missing:
            print(json.dumps({"error": f"no such study in this project: {', '.join(missing)}"}))
            return 1
        if args.dry_run:
            print(json.dumps({"dry_run": True, **fidelity_estimate(args.store, cfg, study_ids=only),
                              "model": fidelity_model(cfg)}))
            return 0
        access = model_access(cfg, [fidelity_model(cfg)])
        judge_state = "on"
        judge_model = None
        if access:
            from living_evidence.agent.openrouter_fidelity import OpenRouterFidelityJudge
            judge_model = fidelity_model(cfg)
            judge = OpenRouterFidelityJudge(access, judge_model)
        else:
            judge = FakeFidelityJudge()      # what code cannot settle waits for the model
            judge_state = "off"
        from living_evidence.tools.progress import make_emitter, finalize_progress
        on_progress = make_emitter(args.store, quiet=args.quiet)
        result = run_fidelity(args.store, judge, now=_now(), on_progress=on_progress, study_ids=only,
                              workers=workers_in(cfg, "fidelity"))
        finalize_progress(args.store, "fidelity")
        if state_path(args.store).exists():
            state = load_state(args.store)
            record_fidelity(state, result, now=_now())
            save_state(state, args.store)
            if only is None:          # one study again: see fidelity_step
                checkpoint_after(state, args.store, "fidelity",
                                 config={"judge": judge_state,
                                         "model": judge_model},
                                 counts=result, now=_now())
        result["judge"] = judge_state
        print(json.dumps(result))
        return 0

    if args.command == "dashboard":
        from living_evidence.tools.dashboard.build import build_dashboard
        result = build_dashboard(args.store, out_path=args.out)
        print(json.dumps(result))
        return 0

    if args.command == "export-site":
        from living_evidence.tools.dashboard.public import ExportRefused, export_site
        store = Path(args.store) if args.store else Path("stores") / args.project
        if not store.is_dir():
            print(f"no project at {store}", file=sys.stderr)
            return 1
        cfg = (strip_placeholders(json.loads(Path(args.config).read_text(encoding="utf-8")))
               if Path(args.config).exists() else {})
        try:
            result = export_site(store, args.out, config=cfg)
        except ExportRefused as exc:
            print("The public site was not written:", file=sys.stderr)
            for problem in exc.problems[:20]:
                print(f"- {problem}", file=sys.stderr)
            if len(exc.problems) > 20:
                print(f"- and {len(exc.problems) - 20} more", file=sys.stderr)
            return 1
        print(json.dumps(result))
        return 0

    if args.command == "repeats":
        from living_evidence.tools.claims.repeats_store import (
            decide, pair_key, plan_repeats, restore_repeats, review_rows, set_aside_by_hand,
            set_repeats_aside)
        named = args.finding or []
        try:
            if args.same_as or args.mark:
                pair = args.mark is not None and len(named) == 2
                if not (pair or len(named) == 1):
                    raise ValueError("name the finding with --finding (twice for a possible pair)")
                if args.same_as:
                    result = set_aside_by_hand(args.store, named[0], args.same_as, note=args.note,
                                               conflict=args.mark == "conflict", place=args.other_place)
                else:
                    decide(args.store, pair_key(*named) if pair else named[0], args.mark, note=args.note,
                           other={"result": args.other, "place": args.other_place} if args.other else None)
                    result = {"marked": args.mark}
            elif args.undo:
                result = restore_repeats(args.store, args.finding)
            elif args.dry_run:
                result = plan_repeats(args.store)
                if not args.list:
                    result = {k: v for k, v in result.items() if k not in ("groups", "possible_pairs")}
            elif args.list:
                result = review_rows(args.store)
            else:
                result = set_repeats_aside(args.store)
        except (ValueError, OSError) as exc:
            print(json.dumps({"error": str(exc)}))
            return 1
        print(json.dumps(result, ensure_ascii=False))
        return 0

    if args.command == "term-decision":
        from living_evidence.tools.review.terms import decide_term, read_term_decisions
        from living_evidence.tools.schema import steps as shared
        try:
            if args.means is None:
                result = {"decisions": list(read_term_decisions(args.store).values())}
            elif not (args.facet and args.term):
                raise ValueError("name the term with --facet and --term")
            else:
                vocabulary = shared.open_vocabulary(load_config(args.config), args.config) if args.concept else None
                result = {"decision": decide_term(args.store, args.facet, args.term, args.means, note=args.note,
                                                  concept_ids=args.concept, vocabulary=vocabulary)}
        except (ValueError, OSError, shared.StepError) as exc:
            print(json.dumps({"error": str(exc)}))
            return 1
        print(json.dumps(result, ensure_ascii=False))
        return 0

    if args.command == "summary":
        from living_evidence.tools.step_summary import as_text, step_summary
        more = {}
        try:
            if args.step == "code":
                from living_evidence.agent.term_readings import term_effects_and_readings
                more = term_effects_and_readings(args.store, load_config(args.config), args.config)
            said = step_summary(args.store, args.step, **more)
        except (ValueError, OSError) as exc:
            print(json.dumps({"error": str(exc)}))
            return 1
        print(as_text(said) if args.format == "text" else json.dumps(said, ensure_ascii=False))
        return 0

    if args.command == "first-authors":
        from living_evidence.tools.sources.first_authors import look_up_first_authors
        try:
            result = look_up_first_authors(args.store, api_key=load_config(args.config).get("ncbi_api_key"))
        except (OSError, ValueError, SyntaxError) as exc:
            print(json.dumps({"error": f"PubMed could not be asked: {exc}"}))
            return 1
        print(json.dumps(result, ensure_ascii=False))
        return 0

    if args.command == "results":
        from living_evidence.tools.extract.results import extract_results
        from living_evidence.tools.find.results import screening_results
        from living_evidence.tools.synthesis.results import estimate_results, term_results
        read, rows = {"find": (screening_results, "records"), "extract": (extract_results, "studies"),
                      "code": (term_results, "terms"), "label": (estimate_results, "estimates")}[
                          internal_key(args.step)]
        found = read(args.store)
        if args.needs_look:
            found[rows] = [row for row in found[rows] if row.get("needs_look")]
        print(json.dumps(found, ensure_ascii=False))
        return 0

    if args.command == "screening":
        from living_evidence.tools.find.results import flow, flow_text
        from living_evidence.tools.review.screening import change_decision, record_hand_counts, undo_decision
        from living_evidence.tools.schema import steps
        try:
            if args.exclude:
                result = change_decision(args.store, args.exclude, "exclude", note=args.note)
            elif args.include:
                path = Path(args.config)
                cfg = load_config(path) if path.is_file() else {}
                result = change_decision(args.store, args.include, "include", note=args.note,
                                         gate=steps.citation_gate(cfg, path))
            elif args.undo:
                result = undo_decision(args.store, args.undo)
            elif args.counts or args.clear_counts:
                screened, included, excluded = args.counts or (0, 0, 0)
                result = record_hand_counts(args.store, screened=screened, included=included, excluded=excluded,
                                            search_date=args.search_date, sources=args.sources,
                                            clear=args.clear_counts)
            else:
                result = flow(args.store)
                result["text"] = flow_text(result)
        except (ValueError, OSError, steps.StepError) as exc:
            print(json.dumps({"error": str(exc)}))
            return 1
        print(json.dumps(result, ensure_ascii=False))
        return 0

    if args.command in ("completeness-results", "abstract-results"):
        from living_evidence.tools.fidelity.results import completeness_results
        results = completeness_results(args.store)
        if args.status:
            results["studies"] = [s for s in results["studies"] if s[args.status]]
        print(json.dumps(results, ensure_ascii=False))
        return 0

    if args.command == "added-findings":
        from living_evidence.tools.claims.added import add_finding, added_findings, remove_added
        try:
            if args.added_cmd == "list":
                result = {"findings": added_findings(args.store)}
            elif args.added_cmd == "remove":
                result = remove_added(args.store, args.claim_id)
            else:
                result = add_finding(args.store, args.study_id, **{name: getattr(args, name) for name in (
                    "passage", "effect", "value", "low", "high", "outcome", "intervention", "comparator", "population",
                    "time_frame", "analysis", "data_source", "adjustment", "note")})
        except (ValueError, OSError) as exc:
            print(json.dumps({"error": str(exc)}, ensure_ascii=False))
            return 1
        print(json.dumps(result, ensure_ascii=False))
        return 0

    if args.command == "abstract-review":
        from living_evidence.tools.review.abstract import record_abstract_review
        change = ({"reviewed": False, "flagged": False} if args.undo else
                  {"flagged": False} if args.unflag else
                  {"reviewed": True, "flagged": True if args.flag else None, "note": args.note})
        try:
            print(json.dumps(record_abstract_review(args.store, args.study_id, **change)))
        except (ValueError, OSError) as exc:
            print(json.dumps({"error": str(exc)}))
            return 1
        return 0

    if args.command == "refresh":
        from living_evidence.tools.pipeline.refresh import run_refresh
        from living_evidence.tools.fidelity.run import run_fidelity
        from living_evidence.tools.fidelity.judge import FakeFidelityJudge
        from living_evidence.tools.dashboard.build import build_dashboard
        from living_evidence.tools.digest.gate import (
            GateUnreachable, preflight_gate, resolve_gate)
        from living_evidence.tools.sources.design import resolve_excluded_tiers
        from living_evidence.tools.state.io import state_path, load_state, save_state
        from living_evidence.tools.state.ledger import (
            record_fidelity)

        cfg_path = Path(args.config)
        try:
            cfg = load_config(cfg_path)
        except ValueError as exc:
            print(json.dumps({"error": str(exc)}))
            return 1
        if not state_path(args.store).exists():
            print(json.dumps({"error": f"no state.json in {args.store}; run `init`+`intent` first"}))
            return 1
        # Same rule as `find`: no search and no paid screening unless the gate can start.
        gate_setup = resolve_gate(cfg, cfg_path)
        try:
            preflight_gate(gate_setup)
        except GateUnreachable as exc:
            print(json.dumps({"error": (
                f"citation gate cannot start: {exc}. "
                "Nothing was searched or screened.")}))
            return 1
        # Which steps can call their models; a wrong model_servers block stops here.
        can_call = {what: model_access(cfg, models) is not None
                    for what, models in models_in_use(cfg).items()}
        from living_evidence.tools.progress import make_emitter, finalize_progress
        on_progress = make_emitter(args.store, quiet=args.quiet)

        def _state():
            return load_state(args.store)

        # Find, extract and fidelity as the web app runs them (tools/schema/steps.py).
        from living_evidence.tools.schema.steps import extract_step, fidelity_step, find_step

        def find_fn(mindate):
            retmax = args.retmax or max(1, records_to_screen(args.store, cfg, mindate=mindate))
            return find_step(args.store, cfg, cfg_path, retmax=retmax, mindate=mindate,
                             on_progress=on_progress)

        def _extract():
            if not can_call["extraction"]:
                return {"skipped_all": "no openrouter_api_key"}
            return extract_step(args.store, cfg, force_extract=args.force_extract,
                                on_progress=on_progress)

        def _fidelity():
            if can_call["the completeness check"]:
                return fidelity_step(args.store, cfg, on_progress=on_progress)
            # Without a key, numbers that code cannot settle wait for the model.
            res = run_fidelity(args.store, FakeFidelityJudge(), now=_now(), on_progress=on_progress)
            st = _state(); record_fidelity(st, res, now=_now()); save_state(st, args.store)
            checkpoint_after(st, args.store, "fidelity", config={"model": None},
                             counts=res, now=_now())
            return res

        # The steps after extraction, as their own commands run them.
        # Without a model key the two paid steps are skipped, as extraction is.
        def _code():
            if not can_call["standardizing terms"]:
                return {"skipped_all": "no openrouter_api_key"}
            return code_step(args.store, cfg, cfg_path)

        def _label():
            if not can_call["classifying estimates"]:
                return {"skipped_all": "no openrouter_api_key"}
            return label_step(args.store, cfg)

        def _synthesize():
            return synthesize_step(args.store, cfg, cfg_path)

        def _dashboard():
            return build_dashboard(args.store)

        def _rescreen():
            # Eject stored studies whose class was changed since intake into a
            # focus-excluded tier (FIND's watermark would never revisit them),
            # cascading to their claims — BEFORE extract/analysis so a re-tiered
            # study is neither re-extracted nor left polluting the synthesis.
            from living_evidence.tools.pipeline.rescreen import rescreen_store
            st = _state()
            ds = cfg.get("design_screen", {})
            explicit = set(ds["excluded_tiers"]) if "excluded_tiers" in ds else None
            excluded = resolve_excluded_tiers(ds.get("focus"), explicit)
            label = (st.protocol.scope_string if st.protocol else None) or st.query or ""
            return rescreen_store(args.store, excluded, scope_label=label)

        tail = [("rescreen", _rescreen, False),
                ("extract", _extract, True), ("fidelity", _fidelity, False),
                ("code", _code, True), ("label", _label, True),
                ("synthesize", _synthesize, False), ("dashboard", _dashboard, False)]
        result = run_refresh(args.store, now=_now(), find_fn=find_fn, tail_stages=tail,
                             since=args.since, full=args.full, on_progress=on_progress)
        finalize_progress(args.store, "refresh")
        print(json.dumps(result))
        return 0

    if args.command == "rescreen":
        from living_evidence.tools.pipeline.rescreen import rescreen_store
        from living_evidence.tools.sources.design import resolve_excluded_tiers
        from living_evidence.tools.state.io import state_path, load_state
        cfg = {}
        cfg_path = Path(args.config)
        if cfg_path.exists():
            try:
                cfg = strip_placeholders(json.loads(cfg_path.read_text(encoding="utf-8")))
            except json.JSONDecodeError as exc:
                print(json.dumps({"error": f"{args.config} is not valid JSON: {exc}"}))
                return 1
        ds = cfg.get("design_screen", {})
        explicit = set(ds["excluded_tiers"]) if "excluded_tiers" in ds else None
        excluded = resolve_excluded_tiers(args.focus or ds.get("focus"), explicit)
        label = ""
        if state_path(args.store).exists():
            st = load_state(args.store)
            label = (st.protocol.scope_string if st.protocol else None) or st.query or ""
        result = rescreen_store(args.store, excluded, scope_label=label)
        print(json.dumps(result))
        return 0

    if args.command == "ingest":
        from living_evidence.tools.ingest.run import NotFiled, file_pdf, run_ingest
        from living_evidence.tools.state.io import state_path, load_state, save_state
        if args.confirm or args.study_id:
            if not (args.confirm and args.study_id) or args.dry_run:
                print(json.dumps({"error": "--confirm and --study-id go together, without --dry-run"}))
                return 1
            try:
                print(json.dumps(file_pdf(args.store, args.confirm, args.study_id)))
            except NotFiled as exc:
                print(json.dumps({"error": str(exc)}))
                return 1
            return 0
        result = run_ingest(args.store, dry_run=args.dry_run)
        if not args.dry_run and state_path(args.store).exists():
            state = load_state(args.store)
            save_state(state, args.store)
            counts = {k: len(v) for k, v in result.items() if isinstance(v, list)}
            checkpoint_after(state, args.store, "ingest",
                             config={"dry_run": args.dry_run}, counts=counts, now=_now())
        print(json.dumps(result))
        return 0

    if args.command == "review-ui":
        from living_evidence.tools.review.generate import generate_review_html
        slug = Path(args.store).name
        out = generate_review_html(args.store, slug=slug, human_only=True)
        print(json.dumps({"html": str(out), "slug": slug}))
        return 0

    if args.command == "review-queue":
        from living_evidence.tools.review.queue import build_queue
        from living_evidence.tools.claims.role import parse_roles
        slug = Path(args.store).name
        try:
            roles = parse_roles(args.outcomes)
        except ValueError as exc:
            print(json.dumps({"error": str(exc)}))
            return 1
        try:
            q = build_queue(args.store, slug=slug, roles=roles, actionable_only=True)
        except (FileNotFoundError, NotADirectoryError, ValueError, json.JSONDecodeError) as exc:
            print(json.dumps({"error": f"cannot build review queue: {exc}"}))
            return 1
        print(json.dumps(q))
        return 0

    if args.command == "vocab" and args.vocab_cmd == "promote":
        from living_evidence.tools.normalize.promote import apply_vocab_edits
        try:
            edits = json.loads(Path(args.file).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            print(json.dumps({"error": f"cannot read edits file: {exc}"}))
            return 1
        ts = _now()
        vroot = Path(args.vocab_root) if args.vocab_root else None
        result = apply_vocab_edits(edits, vocab_root=vroot, apply=args.apply, now=ts)
        result["applied"] = bool(args.apply)
        if args.apply and args.store:
            from living_evidence.tools.state.io import state_path, load_state, save_state
            from living_evidence.tools.state.ledger import record_vocab_promote
            if state_path(args.store).exists():
                state = load_state(args.store)
                record_vocab_promote(state, result, now=ts)
                save_state(state, args.store)
        print(json.dumps(result))
        return 0

    if args.command == "vocab" and args.vocab_cmd == "clear-ids":
        from living_evidence.tools.normalize.crosswalk_corrections import (
            apply_crosswalk_corrections)
        try:
            package = json.loads(Path(args.file).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            print(json.dumps({"error": f"cannot read check file: {exc}"}))
            return 1
        vroot = Path(args.vocab_root) if args.vocab_root else None
        try:
            result = apply_crosswalk_corrections(
                package, vocab_root=vroot, apply=args.apply, now=_now())
        except ValueError as exc:
            print(json.dumps({"error": str(exc)}))
            return 1
        print(json.dumps(result))
        return 0

    if args.command == "claims-view":
        from living_evidence.tools.claims.curation import active_claim_paths
        from living_evidence.tools.claims.hierarchy import view_projection
        claims = [read_node(path) for path in active_claim_paths(args.store)]
        print(json.dumps({"granularity": args.granularity,
                          "scientific_storage_mutated": False,
                          "items": view_projection(claims, args.granularity)}))
        return 0

    if args.command == "vocab" and args.vocab_cmd == "reconcile":
        from living_evidence.tools.normalize.semantic_registry import (
            build_semantic_release, graph_integrity, inventory_report,
            occurrence_migration_dry_run, write_review_package,
        )
        from living_evidence.tools.normalize.vocab import VOCAB_ROOT
        root = Path(args.vocab_root) if args.vocab_root else VOCAB_ROOT
        release = build_semantic_release(root)
        package = write_review_package(args.out, release)
        result = {
            "mode": "recommendation_only", "publication_enabled": False,
            "release_id": release.release_id,
            "inventory": inventory_report(root, args.baseline_root),
            "integrity": graph_integrity(release), "out": str(Path(args.out)),
        }
        if args.store:
            result["migration_dry_run"] = occurrence_migration_dry_run(
                args.store, release)
        # The emitted package contains full records; stdout stays concise.
        result["package_counts"] = {
            "concepts": len(package["concepts"]),
            "bindings": len(package["bindings"]),
            "relations": len(package["relations"]),
        }
        print(json.dumps(result))
        return 0

    if args.command == "reviews" and args.reviews_cmd == "import":
        from living_evidence.tools.claims.curation import active_claim_paths
        from living_evidence.tools.review.reviews_io import import_reviews, reviews_path
        from living_evidence.tools.review.overlay import Overlay
        from living_evidence.tools.state.io import state_path, load_state, save_state
        from living_evidence.tools.state.ledger import record_review
        slug = Path(args.store).name
        try:
            counts = import_reviews(args.store, args.file, slug=slug)
        except (OSError, json.JSONDecodeError) as exc:
            print(json.dumps({"error": f"cannot import reviews: {exc}"}))
            return 1
        present = set()
        for cf in active_claim_paths(args.store):
            node = read_node(cf)
            present.add(node.content_key)
            present.update((node.review_keys or {}).values())
        present.discard(None)
        ov = Overlay.load(reviews_path(args.store, slug))
        rollup = ov.rollup(present)
        if state_path(args.store).exists():
            state = load_state(args.store)
            record_review(state, rollup, now=_now())
            save_state(state, args.store)
            checkpoint_after(state, args.store, "reviews-import",
                             config={"file": args.file}, counts=rollup, now=_now())
        print(json.dumps({"imported": counts, "rollup": rollup}))
        return 0

    if args.command == "reviews" and args.reviews_cmd == "apply":
        from living_evidence.tools.review.project import apply_corrections
        print(json.dumps(apply_corrections(args.store)))
        return 0

    if args.command == "reviews" and args.reviews_cmd == "label":
        from living_evidence.tools.synthesis.labels import correct_label
        try:
            label = correct_label(args.store, args.finding, analysis_type=args.analysis_type,
                                  adjustment=args.adjustment)
        except ValueError as exc:
            print(json.dumps({"error": str(exc)}))
            return 1
        print(json.dumps({"finding": label.claim_id, "analysis_type": label.analysis_type,
                          "adjustment": label.adjustment}))
        return 0

    if args.command == "reviews" and args.reviews_cmd == "record":
        from living_evidence.tools.review.reviews_io import record_verdict, reviews_path
        from living_evidence.tools.review.overlay import Overlay
        from living_evidence.tools.state.io import state_path, load_state, save_state
        from living_evidence.tools.state.ledger import record_review
        slug = Path(args.store).name
        corrections = {}
        for item in args.correct:
            if "=" not in item:
                print(json.dumps({"error": f"--correct must be PATH=RAW, got: {item!r}"}))
                return 1
            path, raw = item.split("=", 1)
            corrections[path] = raw
        try:
            rollup = record_verdict(args.store, slug, args.content_key, args.verdict,
                                    kind=args.kind, note=args.note,
                                    corrections=corrections or None,
                                    relevance_disposition=args.relevance)
        except (ValueError, OSError, json.JSONDecodeError) as exc:
            print(json.dumps({"error": f"cannot record verdict: {exc}"}))
            return 1
        if state_path(args.store).exists():
            state = load_state(args.store)
            record_review(state, rollup, now=_now())
            save_state(state, args.store)
        print(json.dumps({"recorded": args.content_key, "rollup": rollup}))
        return 0

    if args.command in ("share", "backup"):
        from living_evidence.tools.state import saved
        try:
            if args.command == "share":
                result = saved.share_project(args.store, args.output, name=args.name)
            elif args.list:
                result = saved.list_backups(args.store)
            elif args.edit:
                result = saved.describe_backup(args.store, args.edit, name=args.name, note=args.note)
            else:
                result = saved.save_backup(args.store, name=args.name, note=args.note)
        except (RuntimeError, OSError, ValueError) as exc:
            print(json.dumps({"error": str(exc)}, ensure_ascii=False))
            return 1
        print(json.dumps(result, ensure_ascii=False))
        return 0

    if args.command == "checkpoint-create":
        from living_evidence.tools.schema.steps import create_dashboard_checkpoint
        try:
            version = create_dashboard_checkpoint(args.store)
        except StepError as exc:
            print(json.dumps({"error": str(exc)}))
            return 1
        print(json.dumps({"phase": "dashboard", "version": version,
                          "checkpoint": str(Path(args.store) / "_checkpoints" / "dashboard"
                                            / f"v{version}")}))
        return 0

    if args.command == "checkpoints":
        from living_evidence.tools.state.io import state_path, load_state
        if not state_path(args.store).exists():
            print(json.dumps({"error": f"no state.json in {args.store}; run `init` first"}))
            return 1
        state = load_state(args.store)
        cps = sorted((c for c in state.checkpoints if args.phase is None or c.phase == args.phase),
                     key=lambda c: (c.phase, c.version))
        if args.format == "json":
            print(json.dumps([c.model_dump(mode="json") for c in cps]))
            return 0
        if not cps:
            print("(no checkpoints)")
            return 0
        for c in cps:
            bits = ", ".join(f"{k}={v}" for k, v in c.config.items())
            counts = ", ".join(f"{k}={v}" for k, v in c.counts.items())
            print(f"{c.phase} v{c.version}  {c.timestamp}"
                  + (f"  [{bits}]" if bits else "") + (f"  ({counts})" if counts else ""))
        return 0

    if args.command == "checkpoint-export":
        from living_evidence.tools.state.bundle import (
            CheckpointBundleError, CheckpointExportError, export_checkpoint,
        )
        try:
            report = export_checkpoint(
                args.store, args.phase, args.version, output=args.output,
                owner=args.owner)
        except (CheckpointExportError, CheckpointBundleError, FileNotFoundError,
                OSError, ValueError) as exc:
            result = {"error": str(exc)}
            issues = getattr(exc, "issues", None)
            if issues is None and getattr(exc, "inspection", None) is not None:
                issues = exc.inspection.issues
            if issues:
                result["issues"] = [item.model_dump(mode="json") for item in issues]
            print(json.dumps(result, ensure_ascii=False))
            return 1
        if args.format == "json":
            print(report.model_dump_json())
        else:
            manifest = report.manifest
            print(f"Exported {manifest.source_phase} v{manifest.source_version}")
            print(f"Bundle: {report.bundle_path}")
            print(f"SHA-256: {report.bundle_sha256}")
            if manifest.instruction:
                print(f"Instruction: {manifest.instruction.path}")
            print(f"Files: {manifest.file_count}; bytes: {manifest.total_bytes}")
            print(f"Next step: {command_name(current_step(manifest.next_stage)) or 'complete'}")
        return 0

    if args.command == "checkpoint-bundles":
        from living_evidence.tools.state.bundle import list_bundle_paths
        bundles = list_bundle_paths(args.root)
        if args.format == "json":
            print(json.dumps([str(path) for path in bundles], ensure_ascii=False))
        elif bundles:
            for path in bundles:
                print(path)
        else:
            print("(no checkpoint bundles)")
        return 0

    if args.command == "checkpoint-bundle-inspect":
        from living_evidence.tools.state.bundle import inspect_bundle
        from living_evidence.tools.state.importer import inspect_checkpoint_bundle
        if args.target_store:
            report = inspect_checkpoint_bundle(args.bundle, args.target_store)
        else:
            report = inspect_bundle(args.bundle)
        if args.format == "json":
            print(report.model_dump_json())
        else:
            print(f"Bundle: {report.bundle_path}")
            print(f"Compatible: {report.compatible}")
            manifest = getattr(report, "manifest", None)
            if manifest is not None and hasattr(manifest, "source_phase"):
                print(f"Checkpoint: {manifest.source_phase} v{manifest.source_version}")
                print(f"Files: {manifest.file_count}; bytes: {manifest.total_bytes}")
                print(f"Next step: {command_name(current_step(manifest.next_stage)) or 'complete'}")
            elif getattr(report, "source_phase", None):
                print(f"Checkpoint: {report.source_phase} v{report.source_version}")
                print(f"Files: {report.file_count}; bytes: {report.total_bytes}")
                print(f"Next step: {command_name(current_step(report.next_stage)) or 'complete'}")
            for issue in report.issues:
                print(f"{issue.severity.upper()} {issue.code}: {issue.message}")
        return 0 if report.compatible else 1

    if args.command == "checkpoint-bundle-import":
        from living_evidence.tools.state.importer import (
            CheckpointImportError, import_checkpoint_bundle,
        )
        try:
            report = import_checkpoint_bundle(
                args.bundle, args.target_store, project_name=args.project_name,
                dry_run=args.dry_run)
        except (CheckpointImportError, FileExistsError, FileNotFoundError,
                OSError, ValueError) as exc:
            result = {"error": str(exc)}
            inspection = getattr(exc, "inspection", None)
            if inspection is not None:
                result["inspection"] = inspection.model_dump(mode="json")
            print(json.dumps(result, ensure_ascii=False))
            return 1
        if args.format == "json":
            print(report.model_dump_json())
        else:
            mode = "Dry run passed" if report.dry_run else "Imported"
            print(f"{mode}: {report.inspection.bundle_path}")
            print(f"Target: {report.inspection.target_store}")
            print(f"Checkpoint: {report.inspection.source_phase} "
                  f"v{report.inspection.source_version}")
            print(f"Next step: {command_name(current_step(report.inspection.next_stage)) or 'complete'}")
            if report.audit_report:
                print(f"Audit: {report.audit_report}")
        return 0

    if args.command == "checkpoint-restore":
        from living_evidence.tools.state.io import state_path, load_state, save_state
        from living_evidence.tools.state.ledger import next_checkpoint_version, record_checkpoint
        from living_evidence.tools.state.checkpoint import (
            checkpoint_dir, snapshot_store, restore_checkpoint, next_safe_version)
        if not state_path(args.store).exists():
            print(json.dumps({"error": f"no state.json in {args.store}; run `init` first"}))
            return 1
        state = load_state(args.store)
        src = checkpoint_dir(args.store, args.phase, args.version)
        if not src.is_dir():
            print(json.dumps({"error": f"no checkpoint {args.phase} v{args.version} in {args.store}"}))
            return 1
        warning = None
        try:
            snap_state = load_state(src)
            if (state.protocol and snap_state.protocol
                    and snap_state.protocol.version < state.protocol.version):
                warning = (f"restoring will roll back protocol v{state.protocol.version} "
                          f"to v{snap_state.protocol.version}")
        except (FileNotFoundError, ValueError):
            pass
        now = _now()
        # Safety net: always snapshot the live store under the SAME phase
        # before overwriting it, so an accidental restore is itself
        # recoverable via `checkpoint-restore --phase <phase> --version <this one>`.
        safety_version = next_safe_version(args.store, args.phase,
                                           next_checkpoint_version(state, args.phase))
        snapshot_store(args.store, args.phase, safety_version)
        prior_counts = dict(state.phases[args.phase].counts) if args.phase in state.phases else {}
        record_checkpoint(state, args.phase,
                          config={"reason": "pre-restore-safety-net", "restoring_to": args.version},
                          counts=prior_counts, now=now, version=safety_version)
        save_state(state, args.store)
        restore_checkpoint(args.store, args.phase, args.version)
        result = {"restored": {"phase": args.phase, "version": args.version},
                  "safety_checkpoint": {"phase": args.phase, "version": safety_version}}
        if warning:
            result["warning"] = warning
        print(json.dumps(result))
        return 0

    return 2


if __name__ == "__main__":
    sys.exit(main())
