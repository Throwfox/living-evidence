#!/usr/bin/env python3
"""cli.py - single stable entry point over lit_search for the literature-search skill.

Subcommands:
    search      Run one query against one source, write matching records to a JSON file.
                API-backed sources (embase, wos) exit 2 with an AUTH_FAIL hint when the
                key is missing or rejected - switch that source to its manual export -
                and exit 1 with QUERY_ERROR (the API's own message) on a bad query.
    embase-parse  Parse an embase.com RIS export (the no-API fallback for Embase).
    wos-parse   Parse a webofscience.com export (RIS/JSON) - the no-API fallback for WoS.
    backfill-abstracts  Fill missing abstracts from PubMed (by PMID, else DOI lookup).
                Required after a WoS API search: the Starter API returns no abstracts.
    sources-check  Print per-source availability JSON (keys present? manual export?);
                with --state, also record it in search_state.json.
    db-search   Search a CSV/Excel database by PICO keywords.
    dedup       Cross-source dedup a set of record files into all_records_dedup.json.
    screen      LLM pre-screen deduped records, resuming from an existing
                screening_results.jsonl.
    protocol-ui Generate protocol-<slug>.html - a static, self-contained form for
                PICO/study type/study period/inclusion-exclusion with a live
                per-source query-draft preview. No server; the user fills it in
                and exports a JSON file (mirrors living-evidence's review-ui and
                dashboard: a committed template + CLI-injected data, nothing live).
                --shell-brand also generates search-<slug>.html, a branded shell
                page with an <iframe> embedding protocol-<slug>.html - how a host
                project (e.g. living-evidence) surfaces this form as its own page.
                --narrow-result bakes an AI-narrow result (see protocol-narrow)
                into the form as a suggestions panel. --term-expansion bakes
                an AI-expanded query-term result (see protocol-draft-queries)
                that the form's query-draft builder uses in place of raw
                comma-split field text. --scope-baseline (JSON list) is the
                research question + PICO the criteria/query drafts were last
                drafted from; when the form's fields differ and those drafts
                exist, it asks whether to regenerate them.
    protocol-save  Persist a browser-exported protocol-<slug>.json into protocol.json
                + pico.md (standalone mode) or le-protocol.json (structured-backend
                mode, ready for `LE intent --from`).
    protocol-narrow  Call an LLM to propose up to 3 wording alternatives (+
                rationale) per targeted PICOS field, plus clarifying questions.
                Real network call (OpenRouter) - not unit-tested through this
                subcommand, only through lit_search.narrow directly.
    protocol-draft-picos  Call an LLM to draft all 7 PICO/design/period/type
                fields from just a research objective. Same network caveat.
    protocol-draft  Call an LLM to draft inclusion/exclusion criteria + a
                scope_string from a confirmed PICOS. Same network caveat as
                protocol-narrow.
    protocol-draft-queries  Call an LLM to expand P/I/O/study_type into
                complete term lists (existing text + terms implied by
                inclusion/exclusion) for the deterministic query builder to
                use. Same network caveat.

Per-source heterogeneity is real, not glossed over: pubmed/medline/web/embase/wos/scopus
take a query string ("search"), with Embase and WoS also accepting a manual RIS
export ("embase-parse" / "wos-parse"); the
CSV/Excel database takes PICO keyword lists, not a query string ("db-search");
Paperclip has no deterministic search call at all (see
lit_search/sources/paperclip.py) and isn't wired into this CLI.

API keys come from the environment, else from this skill's own .env
(skills/literature-search/.env - see .env.example); the real environment wins.
"""
from __future__ import annotations

import argparse
import dataclasses
import json
import os
import sys
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from lit_search import abstracts as _abstracts
from lit_search import availability as _availability
from lit_search import dedup as _dedup
from lit_search import env as _env
from lit_search import http as _http
from lit_search import narrow as _narrow
from lit_search import openrouter as _openrouter
from lit_search import protocol as _protocol
from lit_search import protocol_ui as _protocol_ui
from lit_search import screen as _screen
from lit_search import state as _state
from lit_search.sources import database as _database
from lit_search.sources import embase as _embase
from lit_search.sources import medline as _medline
from lit_search.sources import paperclip as _paperclip
from lit_search.sources import pubmed as _pubmed
from lit_search.sources import scopus as _scopus
from lit_search.sources import web as _web
from lit_search.sources import wos as _wos

QUERY_SOURCES = {
    "pubmed": _pubmed,
    "medline": _medline,
    "web": _web,
}


def _http_get_json(url: str, params: dict) -> dict:
    full_url = f"{url}?{urllib.parse.urlencode(params)}"
    with urllib.request.urlopen(full_url, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _http_get_text(url: str, params: dict) -> str:
    full_url = f"{url}?{urllib.parse.urlencode(params)}"
    with urllib.request.urlopen(full_url, timeout=60) as resp:
        return resp.read().decode("utf-8")


def _write_records(path: str, records: list[dict]) -> None:
    Path(path).write_text(json.dumps(records, indent=2, ensure_ascii=False), encoding="utf-8")


def _read_records(path: str) -> list[dict]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


_AUTH_FALLBACK = {
    "embase": "export RIS from embase.com, then "
              "`cli.py embase-parse --input <file.ris> --output embase_manual.json`",
    "wos": "export RIS from webofscience.com, then "
           "`cli.py wos-parse --input <savedrecs.ris> --output wos_manual.json`",
}


def cmd_search(args: argparse.Namespace) -> None:
    try:
        if args.source in QUERY_SOURCES:
            mod = QUERY_SOURCES[args.source]
            pmids = mod.search(args.query, _http_get_json, retmax=args.max_results)
            records = mod.fetch(pmids, _http_get_text, round_=args.round) if pmids else []
        elif args.source == "embase":
            # _http.urllib_get_text looked up at call time so tests can monkeypatch it.
            records = _embase.search(args.query, _http.urllib_get_text,
                                     api_key=os.environ.get("ELSEVIER_API_KEY", ""),
                                     insttoken=os.environ.get("ELSEVIER_INSTTOKEN"),
                                     max_results=args.max_results, round_=args.round)
        elif args.source == "wos":
            records = _wos.search(args.query, _http.urllib_get_json,
                                  api_key=os.environ.get("WOS_STARTER_API_KEY", ""),
                                  db=args.wos_db, max_results=args.max_results, round_=args.round)
        elif args.source == "scopus":
            records = _scopus.search(args.query, max_results=args.max_results)
        else:
            raise SystemExit(
                f"'{args.source}' is not a query-based source for this command - "
                f"use db-search instead (see this file's module docstring)."
            )
    except _http.AuthError as e:
        print(f"AUTH_FAIL ({args.source}): {e}. Fallback: {_AUTH_FALLBACK.get(args.source, 'none')}",
              file=sys.stderr)
        raise SystemExit(2)
    except _http.HttpError as e:
        # Non-auth, non-retryable (e.g. 400 bad query syntax) or retries exhausted - the
        # API's own message says what to fix; no traceback.
        print(f"QUERY_ERROR ({args.source}): {e}", file=sys.stderr)
        raise SystemExit(1)
    _write_records(args.output, records)
    print(f"Retrieved {len(records)} records -> {args.output}", file=sys.stderr)


def cmd_embase_parse(args: argparse.Namespace) -> None:
    records = _embase.parse_ris(args.input, round_=args.round)
    _write_records(args.output, records)
    print(f"Parsed {len(records)} records -> {args.output}", file=sys.stderr)


def cmd_wos_parse(args: argparse.Namespace) -> None:
    records = _wos.parse_export(args.input, round_=args.round)
    _write_records(args.output, records)
    print(f"Parsed {len(records)} records -> {args.output}", file=sys.stderr)


def cmd_backfill_abstracts(args: argparse.Namespace) -> None:
    records = _read_records(args.records)
    # pubmed.search/fetch add api_key to params themselves
    filled = _abstracts.backfill_abstracts(records, _http_get_json, _http_get_text, api_key=args.ncbi_api_key)
    _write_records(args.output or args.records, records)
    still = sum(1 for r in records if not r.get("abstract"))
    print(f"Filled {filled} abstracts; {still} still missing (-> human review)", file=sys.stderr)


def cmd_sources_check(args: argparse.Namespace) -> None:
    report = _availability.check_sources(os.environ, paperclip_authenticated=_paperclip.is_authenticated())
    print(json.dumps(report, indent=2))
    if args.state:
        st = _state.SearchState.load(args.state)
        _availability.apply_to_state(st, report)
        st.save(args.state)


def cmd_db_search(args: argparse.Namespace) -> None:
    pico = {
        "P": [k.strip() for k in (args.P or "").split(",") if k.strip()],
        "I": [k.strip() for k in (args.I or "").split(",") if k.strip()],
        "C": [k.strip() for k in (args.C or "").split(",") if k.strip()],
        "O": [k.strip() for k in (args.O or "").split(",") if k.strip()],
        "DS": [k.strip() for k in (args.DS or "").split(",") if k.strip()],
    }
    records = _database.search(args.db, pico, min_combined=args.min_combined)
    _write_records(args.output, records)
    print(f"Matched {len(records)} records -> {args.output}", file=sys.stderr)


def cmd_dedup(args: argparse.Namespace) -> None:
    records: list[dict] = []
    for path in args.records:
        records.extend(_read_records(path))

    deduped, flagged = _dedup.dedup(records)
    _write_records(args.output, deduped)
    flagged_path = str(Path(args.output).with_name(Path(args.output).stem + "_flagged.json"))
    _write_records(flagged_path, flagged)

    if args.state:
        st = _state.SearchState.load(args.state)
        st.phase_counts["retrieved"] = len(records)
        st.phase_counts["deduped"] = len(deduped)
        for rec in records:
            src = rec.get("source", "unknown")
            st.retrieved_by_source[src] = st.retrieved_by_source.get(src, 0) + 1
        st.save(args.state)

    print(
        f"{len(records)} records -> {len(deduped)} deduped "
        f"({len(flagged)} flagged for fuzzy-title review) -> {args.output}",
        file=sys.stderr,
    )


def cmd_screen(args: argparse.Namespace) -> None:
    protocol = _protocol.Protocol.load(args.protocol_file)
    exclude_keywords = [k.strip() for k in (args.exclude_keywords or "").split(",") if k.strip()]
    records = _read_records(args.records)
    already_seen = _state.seen_paper_ids(args.results)

    def complete_json(prompt: str) -> dict:
        return _openrouter.complete_json(prompt, args.api_key, args.model)

    screened = 0
    for record in records:
        if record.get("paper_id") in already_seen:
            continue
        entry = _screen.screen_record(record, dataclasses.asdict(protocol), exclude_keywords, complete_json)
        _state.append_screening_result(args.results, entry)
        screened += 1

    print(f"Screened {screened} new records ({len(already_seen)} already done) -> {args.results}", file=sys.stderr)


def cmd_protocol_ui(args: argparse.Namespace) -> None:
    prefill = _protocol.Protocol.load(args.prefill) if args.prefill else None
    resource_paths = [r.strip() for r in (args.resource_paths or "").split(",") if r.strip()]
    narrow_result = json.loads(Path(args.narrow_result).read_text(encoding="utf-8")) if args.narrow_result else None
    term_expansion = (json.loads(Path(args.term_expansion).read_text(encoding="utf-8"))
                      if args.term_expansion else None)
    scope_baseline = (json.loads(Path(args.scope_baseline).read_text(encoding="utf-8"))
                      if args.scope_baseline else None)
    out = _protocol_ui.generate_protocol_html(
        args.output_dir, args.slug, mode=args.mode, prefill=prefill, resource_paths=resource_paths,
        narrow=narrow_result, term_expansion=term_expansion, scope_baseline=scope_baseline,
    )
    print(f"Generated {out}", file=sys.stderr)

    if args.shell_brand:
        shell = _protocol_ui.generate_search_shell_html(args.output_dir, args.slug, brand=args.shell_brand)
        print(f"Generated {shell} (iframes {out.name})", file=sys.stderr)


def cmd_protocol_narrow(args: argparse.Namespace) -> None:
    protocol = json.loads(Path(args.input).read_text(encoding="utf-8"))
    existing = json.loads(Path(args.existing).read_text(encoding="utf-8")) if args.existing else None

    def complete_json(prompt: str) -> dict:
        return _openrouter.complete_json(prompt, args.api_key, args.model)

    result = _narrow.narrow_picos(protocol, complete_json, field=args.field)
    if existing and args.field:
        merged_options = dict(existing.get("options", {}))
        if args.field in result["options"]:
            merged_options[args.field] = result["options"][args.field]
        else:
            merged_options.pop(args.field, None)
        merged_questions = list(existing.get("clarifying_questions", []))
        for q in result["clarifying_questions"]:
            if q not in merged_questions:
                merged_questions.append(q)
        result = {"clarifying_questions": merged_questions, "options": merged_options, "note": result["note"]}
    Path(args.output).write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(f"Narrowed -> {args.output}", file=sys.stderr)


def cmd_protocol_draft_picos(args: argparse.Namespace) -> None:
    protocol = json.loads(Path(args.input).read_text(encoding="utf-8"))

    def complete_json(prompt: str) -> dict:
        return _openrouter.complete_json(prompt, args.api_key, args.model)

    result = _narrow.draft_picos(protocol.get("research_objective", ""), complete_json)
    Path(args.output).write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(f"Drafted -> {args.output}", file=sys.stderr)


def cmd_protocol_draft(args: argparse.Namespace) -> None:
    protocol = json.loads(Path(args.input).read_text(encoding="utf-8"))

    def complete_json(prompt: str) -> dict:
        return _openrouter.complete_json(prompt, args.api_key, args.model)

    result = _narrow.draft_criteria(protocol, complete_json)
    Path(args.output).write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(f"Drafted -> {args.output}", file=sys.stderr)


def cmd_protocol_draft_queries(args: argparse.Namespace) -> None:
    protocol = json.loads(Path(args.input).read_text(encoding="utf-8"))

    def complete_json(prompt: str) -> dict:
        return _openrouter.complete_json(prompt, args.api_key, args.model)

    result = _narrow.draft_queries(protocol, complete_json)
    Path(args.output).write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(f"Drafted -> {args.output}", file=sys.stderr)


def cmd_protocol_save(args: argparse.Namespace) -> None:
    protocol = _protocol.Protocol.load(args.input)
    out_dir = Path(args.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    if args.mode == "standalone":
        protocol.save(out_dir / "protocol.json")
        resource_paths = [r.strip() for r in (args.resource_paths or "").split(",") if r.strip()]
        (out_dir / "pico.md").write_text(
            protocol.to_markdown(args.slug, resource_paths), encoding="utf-8"
        )
        print(f"Saved {out_dir / 'protocol.json'} and {out_dir / 'pico.md'}", file=sys.stderr)
    else:
        le_intent = protocol.to_le_intent_json(args.research_question)
        (out_dir / "le-protocol.json").write_text(json.dumps(le_intent, indent=2), encoding="utf-8")
        print(f"Saved {out_dir / 'le-protocol.json'} - pass it to `LE intent --from`", file=sys.stderr)


def main() -> None:
    parser = argparse.ArgumentParser(description="literature-search's lit_search CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    p_search = sub.add_parser("search", help="Run one query against one source")
    p_search.add_argument("--source", required=True,
                          choices=sorted(list(QUERY_SOURCES) + ["embase", "scopus", "wos"]))
    p_search.add_argument("--query", required=True)
    p_search.add_argument("--output", required=True)
    p_search.add_argument("--max-results", type=int, default=500)
    p_search.add_argument("--round", type=int, default=1, help="Search round recorded on each record")
    p_search.add_argument("--wos-db", default="WOS", help="WoS Starter `db` (WOS = Core Collection)")
    p_search.set_defaults(func=cmd_search)

    p_embase = sub.add_parser("embase-parse", help="Parse an embase.com RIS export (no-API fallback)")
    p_embase.add_argument("--input", required=True, help="RIS file exported from embase.com")
    p_embase.add_argument("--output", required=True)
    p_embase.add_argument("--round", type=int, default=1)
    p_embase.set_defaults(func=cmd_embase_parse)

    p_wos = sub.add_parser("wos-parse", help="Parse a webofscience.com export (RIS/JSON; no-API fallback)")
    p_wos.add_argument("--input", required=True)
    p_wos.add_argument("--output", required=True)
    p_wos.add_argument("--round", type=int, default=1)
    p_wos.set_defaults(func=cmd_wos_parse)

    p_backfill = sub.add_parser("backfill-abstracts", help="Fill missing abstracts from PubMed (PMID, then DOI)")
    p_backfill.add_argument("--records", required=True, help="all_records_dedup.json")
    p_backfill.add_argument("--output", help="Defaults to rewriting --records in place")
    p_backfill.add_argument("--ncbi-api-key")
    p_backfill.set_defaults(func=cmd_backfill_abstracts)

    p_check = sub.add_parser("sources-check", help="Print source availability JSON; update search_state.json")
    p_check.add_argument("--state", help="search_state.json to record embase_config/wos_config in")
    p_check.set_defaults(func=cmd_sources_check)

    p_db = sub.add_parser("db-search", help="Search a CSV/Excel database by PICO keywords")
    p_db.add_argument("--db", required=True)
    p_db.add_argument("--P", default="")
    p_db.add_argument("--I", default="")
    p_db.add_argument("--C", default="")
    p_db.add_argument("--O", default="")
    p_db.add_argument("--DS", default="")
    p_db.add_argument("--output", required=True)
    p_db.add_argument("--min-combined", type=float, default=8.0)
    p_db.set_defaults(func=cmd_db_search)

    p_dedup = sub.add_parser("dedup", help="Cross-source dedup a set of record files")
    p_dedup.add_argument("--records", nargs="+", required=True, help="One or more record JSON files")
    p_dedup.add_argument("--output", required=True, help="Path for all_records_dedup.json")
    p_dedup.add_argument("--state", help="search_state.json path - updates phase_counts if given")
    p_dedup.set_defaults(func=cmd_dedup)

    p_screen = sub.add_parser("screen", help="LLM pre-screen deduped records (resumable)")
    p_screen.add_argument("--records", required=True, help="all_records_dedup.json")
    p_screen.add_argument("--results", required=True, help="screening_results.jsonl (appended to)")
    p_screen.add_argument("--protocol-file", required=True, help="protocol.json (lit_search.protocol.Protocol shape)")
    p_screen.add_argument("--exclude-keywords", default="", help="Comma-separated ongoing-refinement keywords (distinct from the protocol's exclusion criteria)")
    p_screen.add_argument("--api-key", required=True)
    p_screen.add_argument("--model", required=True)
    p_screen.set_defaults(func=cmd_screen)

    p_protocol_ui = sub.add_parser("protocol-ui", help="Generate protocol-<slug>.html (fillable PICO/query-draft form)")
    p_protocol_ui.add_argument("--slug", required=True)
    p_protocol_ui.add_argument("--output-dir", required=True)
    p_protocol_ui.add_argument("--mode", choices=["standalone", "structured-backend"], default="standalone")
    p_protocol_ui.add_argument("--prefill", help="Existing protocol.json to seed the form from")
    p_protocol_ui.add_argument("--resource-paths", default="", help="Comma-separated sources (standalone mode)")
    p_protocol_ui.add_argument("--shell-brand", help="Also generate search-<slug>.html: a branded shell page with an <iframe> embedding protocol-<slug>.html (for a host project, e.g. living-evidence, to surface as its own web page)")
    p_protocol_ui.add_argument("--narrow-result", help="A protocol-narrow output JSON to bake in as a suggestions panel")
    p_protocol_ui.add_argument("--term-expansion", help="A protocol-draft-queries output JSON for the query-draft builder to use")
    p_protocol_ui.add_argument("--scope-baseline", help="JSON list: the research question + PICO the form's criteria/query drafts were last drafted from (the form flags a changed scope against it; default: the prefill itself)")
    p_protocol_ui.set_defaults(func=cmd_protocol_ui)

    p_protocol_save = sub.add_parser("protocol-save", help="Persist a browser-exported protocol-<slug>.json")
    p_protocol_save.add_argument("--input", required=True, help="Exported protocol JSON (Protocol dataclass shape)")
    p_protocol_save.add_argument("--slug", required=True)
    p_protocol_save.add_argument("--output-dir", required=True)
    p_protocol_save.add_argument("--mode", choices=["standalone", "structured-backend"], default="standalone")
    p_protocol_save.add_argument("--resource-paths", default="", help="Comma-separated sources (standalone mode; written into pico.md)")
    p_protocol_save.add_argument("--research-question", help="Override research_question in le-protocol.json (structured-backend mode)")
    p_protocol_save.set_defaults(func=cmd_protocol_save)

    p_protocol_narrow = sub.add_parser("protocol-narrow", help="AI-narrow vague PICOS fields into wording options")
    p_protocol_narrow.add_argument("--input", required=True, help="protocol.json (lit_search.protocol.Protocol shape)")
    p_protocol_narrow.add_argument("--output", required=True)
    p_protocol_narrow.add_argument("--field", help="Scope to one PICOS field (bypasses the vagueness gate)")
    p_protocol_narrow.add_argument("--existing", help="Prior protocol-narrow output to merge a scoped re-narrow into")
    p_protocol_narrow.add_argument("--api-key", required=True)
    p_protocol_narrow.add_argument("--model", required=True)
    p_protocol_narrow.set_defaults(func=cmd_protocol_narrow)

    p_protocol_draft_picos = sub.add_parser("protocol-draft-picos", help="AI-draft all 7 PICO/design/period/type fields from a research objective")
    p_protocol_draft_picos.add_argument("--input", required=True, help="protocol.json (research_objective read from it; other fields ignored)")
    p_protocol_draft_picos.add_argument("--output", required=True)
    p_protocol_draft_picos.add_argument("--api-key", required=True)
    p_protocol_draft_picos.add_argument("--model", required=True)
    p_protocol_draft_picos.set_defaults(func=cmd_protocol_draft_picos)

    p_protocol_draft = sub.add_parser("protocol-draft", help="AI-draft inclusion/exclusion/scope_string from PICOS")
    p_protocol_draft.add_argument("--input", required=True, help="protocol.json (lit_search.protocol.Protocol shape)")
    p_protocol_draft.add_argument("--output", required=True)
    p_protocol_draft.add_argument("--api-key", required=True)
    p_protocol_draft.add_argument("--model", required=True)
    p_protocol_draft.set_defaults(func=cmd_protocol_draft)

    p_protocol_draft_queries = sub.add_parser("protocol-draft-queries", help="AI-expand P/I/O/study_type into term lists from the PICOS alone")
    p_protocol_draft_queries.add_argument("--input", required=True, help="protocol.json (lit_search.protocol.Protocol shape)")
    p_protocol_draft_queries.add_argument("--output", required=True)
    p_protocol_draft_queries.add_argument("--api-key", required=True)
    p_protocol_draft_queries.add_argument("--model", required=True)
    p_protocol_draft_queries.set_defaults(func=cmd_protocol_draft_queries)

    args = parser.parse_args()
    _env.load_env_file(_env.SKILL_ENV_PATH)  # attribute lookup so tests can redirect it
    args.func(args)


if __name__ == "__main__":
    main()
