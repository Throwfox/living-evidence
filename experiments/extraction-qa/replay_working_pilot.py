"""Replay the final working code on fresh stores using completed candidate cache only.

Requires --run explicitly. No real key is read, no provider call is permitted,
and any cache miss stops the replay immediately. The original pilot stays read-only.
"""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import ExitStack, contextmanager
import json
from pathlib import Path
import shutil
import sys
from unittest.mock import patch

from full_pipeline_pilot import (
    CachedPost, CANDIDATE, DEFAULT_OUT, PMIDS, PilotStop, code_manifest,
    diagnose_worker, digest, forbid_source_network, now, read_json, write_json,
)


class CacheMiss(PilotStop):
    pass


class NetworkForbidden(PilotStop):
    pass


@contextmanager
def network_disabled():
    def deny(*args, **kwargs):
        raise NetworkForbidden("Network access is forbidden in a cache-only replay.")
    with ExitStack() as stack:
        for target in ("urllib.request.urlopen", "socket.create_connection", "socket.getaddrinfo",
                       "socket.socket.connect", "socket.socket.connect_ex"):
            stack.enter_context(patch(target, deny))
        yield


class CacheOnlyPost(CachedPost):
    def __init__(self, directory, config, cache_directory):
        super().__init__(directory, config, budget_usd=0, execute=False,
                         cache_directory=cache_directory)
        sequence_path = self.directory / "replay_response_order.json"
        self.fixture_sequences = read_json(sequence_path) if sequence_path.exists() else {}
        self.fixture_positions = Counter()
        self.fixture_context = None

    def log(self, record):
        if self.fixture_context is not None:
            record.update(replay_fixture_kind="rejected_response_fixture", response_accepted=False,
                          failure_fixture_path=str(self.fixture_context))
        super().log(record)

    def _request_locked(self, role, url, headers, request, key, cached_path):
        sequence_key = f"{role}:{key}"
        sequence = self.fixture_sequences.get(sequence_key, [])
        position = self.fixture_positions[sequence_key]
        if position < len(sequence):
            self.fixture_positions[sequence_key] += 1
            entry = sequence[position]
            if entry["kind"] == "rejected_response_fixture":
                fixture_path = self.directory / entry["path"]
                fixture = read_json(fixture_path)
                original_request = fixture["original_request"]
                expected_key = digest(json.dumps(original_request, sort_keys=True, ensure_ascii=False,
                                                separators=(",", ":")).encode())
                raw_path = self.directory / fixture["raw_response_path"]
                raw = raw_path.read_bytes()
                response = json.loads(raw)
                finish = (response.get("choices") or [{}])[0].get("finish_reason")
                if (fixture.get("kind") != "rejected_response_fixture" or expected_key != key or
                        fixture.get("request_sha256") != key or digest(raw) != fixture["raw_response_sha256"] or
                        response != fixture["response"] or finish != fixture["finish_reason"] or
                        finish not in {"length", "max_tokens", "content_filter", "error"}):
                    raise PilotStop("Rejected-response fixture failed request/response hash validation.")
                self.fixture_context = fixture_path
                try:
                    # The same transport reads the original finish_reason and raises its
                    # normal incomplete-response ValueError. The production reconciler
                    # then exercises its original fallback; this is never accepted output.
                    return super()._request_locked(role, url, headers, request, key, fixture_path)
                finally:
                    self.fixture_context = None
        if not cached_path.is_file():
            write_json(self.directory / "cache_miss.json", {
                "at": now(), "role": role, "model": request.get("model"),
                "request_sha256": key, "request": request, "url": url,
                "network_attempted": False,
            })
            raise CacheMiss(f"Cache miss in {role}: {key}; replay stopped without network.")
        return super()._request_locked(role, url, headers, request, key, cached_path)


def copy_rejected_fixture(frozen_worker, replay_worker, record, sequence_number):
    """Keep rejected responses outside the success cache, retaining original bytes."""
    key = record["request_sha256"]
    request = read_json(frozen_worker / "requests" / f"{key}.json")
    expected = digest(json.dumps(request, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode())
    if expected != key:
        raise PilotStop("Original rejected request does not match its full request hash.")
    source = Path(record["response_path"]).resolve()
    if not source.is_relative_to(frozen_worker.resolve()):
        raise PilotStop("Rejected response is not inside its original worker directory.")
    raw = source.read_bytes()
    response = json.loads(raw)
    finish = (response.get("choices") or [{}])[0].get("finish_reason")
    if finish != record.get("finish_reason") or finish not in {"length", "max_tokens", "content_filter", "error"}:
        raise PilotStop("Response fixture is not an explicitly rejected finish_reason.")
    stem = f"{key}-{sequence_number}"
    directory = replay_worker / "rejected-fixtures"
    directory.mkdir(parents=True, exist_ok=True)
    raw_path = directory / f"{stem}.raw.json"
    raw_path.write_bytes(raw)
    fixture_path = directory / f"{stem}.json"
    write_json(fixture_path, {"kind": "rejected_response_fixture", "request_sha256": key,
        "original_request": request, "original_response_path": str(source),
        "original_actual_cost_usd": record.get("actual_cost_usd"), "finish_reason": finish,
        "raw_response_path": str(raw_path.relative_to(replay_worker)), "raw_response_sha256": digest(raw),
        "response": response, "replay_network_cost_usd": 0, "accepted_output": False})
    return {"kind": "rejected_response_fixture", "path": str(fixture_path.relative_to(replay_worker))}


SCIENTIFIC_FIELDS = (
    "study_id", "frame", "population", "intervention", "comparator", "outcome",
    "finding", "estimate_attributes", "estimand", "rwe", "rct", "data_asset",
    "rob_tool", "rob_rating", "grade_certainty", "grade", "content_assessment",
    "evidence", "needs_review", "review_reasons", "outcome_components",
)
RELEVANCE_FIELDS = ("disposition", "reason", "judged_against", "method", "backend",
                    "model", "prompt_version", "human_adjudicated")
VERIFICATION_FIELDS = ("status", "cause", "note", "backend", "model",
                       "failure_type", "prompt_version")


def semantic_claim(claim):
    """Scientific content plus final scope/verification decisions; omit run metadata."""
    value = {k: claim.get(k) for k in SCIENTIFIC_FIELDS}
    value["relevance"] = {k: (claim.get("relevance") or {}).get(k) for k in RELEVANCE_FIELDS}
    value["extraction_check"] = {k: (claim.get("extraction_check") or {}).get(k) for k in VERIFICATION_FIELDS}
    return value


def semantic_inventory(store, folder):
    by_id = {}
    for path in sorted((store / folder).glob("*.json")):
        claim = read_json(path)
        value = semantic_claim(claim)
        encoded = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        by_id[claim["claim_id"]] = {"sha256": digest(encoded.encode()), "value": value}
    # Preserve multiplicity but do not equate changed generated IDs with scientific changes.
    hashes = sorted(x["sha256"] for x in by_id.values())
    return {"count": len(by_id), "semantic_multiset_sha256": digest(json.dumps(hashes).encode()),
            "claim_hashes": {k: v["sha256"] for k, v in by_id.items()}, "claims": by_id}


def compare_semantics(frozen_store, replay_store, folder):
    old, new = semantic_inventory(frozen_store, folder), semantic_inventory(replay_store, folder)
    old_ids, new_ids = set(old["claims"]), set(new["claims"])
    differences = []
    for cid in sorted(old_ids & new_ids):
        a, b = old["claims"][cid]["value"], new["claims"][cid]["value"]
        changed = [key for key in a if a[key] != b[key]]
        if changed:
            differences.append({"claim_id": cid, "changed_fields": changed})
    return {"folder": folder, "frozen_count": old["count"], "replay_count": new["count"],
            "frozen_semantic_sha256": old["semantic_multiset_sha256"],
            "replay_semantic_sha256": new["semantic_multiset_sha256"],
            "semantic_equal": old["semantic_multiset_sha256"] == new["semantic_multiset_sha256"],
            "claim_ids_equal": old_ids == new_ids, "missing_claim_ids": sorted(old_ids-new_ids),
            "added_claim_ids": sorted(new_ids-old_ids), "changed_claim_fields": differences,
            "frozen_claim_hashes": old["claim_hashes"], "replay_claim_hashes": new["claim_hashes"]}


def _curation_semantics(receipt):
    fields = ("raw_claim_id", "active_claim_id", "disposition", "reason", "analysis_role", "human_verdict")
    return sorted(({key: entry.get(key) for key in fields} for entry in receipt.get("lineage", [])),
                  key=lambda row: row["raw_claim_id"])


def prepare_replay(pilot, out, working, pmids):
    manifest = read_json(pilot / "manifest.json")
    # Refuse in-progress candidate data before creating or modifying any replay files.
    for pmid in pmids:
        worker = pilot / "candidate" / pmid
        status = read_json(worker / "status.json")
        if status.get("status") not in {"completed", "completed_with_issues"}:
            raise PilotStop(f"Candidate {pmid} has not completed; replay not started.")
        if not (worker / "extract_result.json").is_file() or not (worker / "curation_result.json").is_file():
            raise PilotStop(f"Candidate {pmid} lacks final pipeline artifacts.")
    if out.exists():
        raise PilotStop("Replay output must be a fresh directory; choose a new --out.")
    out.mkdir(parents=True)
    code = code_manifest(working)
    write_json(out / "working_code_manifest.json", code)
    original = read_json(Path(manifest["payload"]) / "state.json")
    if (original.get("protocol") or {}).get("scope_string") != manifest["scope"]:
        raise PilotStop("Original scope differs from the frozen pilot scope.")
    cache = out / "api-cache"
    cache.mkdir()
    copied = set()
    rejected_fixture_count = 0
    for pmid in pmids:
        frozen = pilot / "candidate" / pmid
        replay_worker = out / "working" / pmid
        records = [json.loads(line) for line in (frozen / "api_calls.jsonl").read_text().splitlines()]
        response_order = {}
        for sequence_number, record in enumerate(records):
            key = record["request_sha256"]
            sequence_key = f"{record['role']}:{key}"
            if record.get("finish_reason") in {"length", "max_tokens", "content_filter", "error"}:
                entry = copy_rejected_fixture(frozen, replay_worker, record, sequence_number)
                response_order.setdefault(sequence_key, []).append(entry)
                rejected_fixture_count += 1
                continue
            source = pilot / "api-cache" / f"{key}.json"
            if source.is_file() and key not in copied:
                shutil.copy2(source, cache / source.name)
                copied.add(key)
            if source.is_file():
                response_order.setdefault(sequence_key, []).append({"kind": "cached_response"})
        write_json(replay_worker / "replay_response_order.json", response_order)
        source = manifest["sources"][pmid]
        sid = source["study_id"]
        source_file = Path(source["path"])
        if digest(source_file.read_bytes()) != source["sha256"]:
            raise PilotStop(f"Original source changed for {pmid}.")
        study_file = Path(manifest["payload"]) / "studies" / f"{sid}.json"
        if digest(study_file.read_bytes()) != source["study_json_sha256"]:
            raise PilotStop(f"Original study snapshot changed for {pmid}.")
        store = out / "working" / pmid / "store"
        study = read_json(study_file)
        study.update(claims=[], extracted_schema_version=None, extraction_coverage=None,
                     metadata_source_references=[], synthesis=None, transparency=None,
                     needs_review=False, review_reasons=[])
        write_json(store / "studies" / f"{sid}.json", study)
        target = store / "fulltext" / source["active_path"]
        target.parent.mkdir(parents=True)
        shutil.copy2(source_file, target)
        index = read_json(Path(manifest["payload"]) / "fulltext/index.json")
        entry = {**index[sid], "extraction_pending": True}
        entry.pop("extracted_run_id", None)
        write_json(store / "fulltext/index.json", {sid: entry})
        write_json(store / "state.json", {"store_path": str(store), "project_name": f"replay-working-{pmid}",
            "query": original.get("query"), "created": now(), "updated": now(),
            "protocol": original.get("protocol"), "phases": {}})
        write_json(out / "working" / pmid / "run_recipe.json", {
            "config": manifest["config"], "scope": manifest["scope"], "source": source})
        write_json(out / "working" / pmid / "code_manifest.json", code)
    write_json(out / "replay_manifest.json", {"created_at": now(), "pilot": str(pilot), "working": str(working),
        "working_code_sha256": code["sha256"], "pmids": pmids, "copied_cache_entries": len(copied),
        "rejected_response_fixture_count": rejected_fixture_count,
        "frozen_manifest": manifest, "network_policy": "Disabled; cache miss stops immediately; dummy API key only.",
        "semantic_comparison_fields": list(SCIENTIFIC_FIELDS), "relevance_fields": list(RELEVANCE_FIELDS),
        "verification_fields": list(VERIFICATION_FIELDS),
        "excluded_metadata": ["generated node IDs (compared separately)", "timestamps", "run IDs", "input file paths",
                              "API call traces/latency/retry counts", "provenance bookkeeping", "extraction signature bookkeeping"]})
    return manifest, code


def replay_paper(pilot, out, pmid, manifest):
    from living_evidence.agent.dual_extractor import DualExtractorReconciler
    from living_evidence.agent.dual_verifier import DualVerifier
    from living_evidence.tools.pipeline.extract_run import run_extract
    from living_evidence.tools.claims.curation import build_claim_curation
    from living_evidence.tools.state.io import load_state, save_state
    from living_evidence.tools.state.ledger import record_extract

    worker, cfg = out / "working" / pmid, manifest["config"]
    store = worker / "store"
    post = CacheOnlyPost(worker, cfg, out / "api-cache")
    dummy = "cache-only-dummy-key-never-sent"
    extractor = DualExtractorReconciler(api_key=dummy, a_model=cfg["extractor_a_model"],
        b_model=cfg["extractor_b_model"], judge_model=cfg["judge_model"],
        post=post.role("reconciliation"), max_chunk_chars=cfg["max_chunk_chars"],
        overlap_chars=cfg["overlap_chars"], max_chunks=cfg["max_chunks"], max_attempts=cfg["max_attempts"])
    extractor._a._post, extractor._b._post = post.role("extractor_a"), post.role("extractor_b")
    verifier = DualVerifier(api_key=dummy, verifier_a_model=cfg["extractor_a_model"],
        verifier_b_model=cfg["extractor_b_model"], judge_model=cfg["judge_model"],
        post=post.role("verification_judge"), max_attempts=cfg["max_attempts"])
    verifier._a._post, verifier._b._post = post.role("verifier_a"), post.role("verifier_b")
    status = {"status": "running", "started_at": now(), "pmid": pmid, "network_calls": 0}
    write_json(worker / "status.json", status)
    try:
        with network_disabled():
            result = run_extract(store, extractor, scope=manifest["scope"], verifier=verifier,
                fetch=forbid_source_network, oa_fetch=forbid_source_network,
                openalex_fetch=forbid_source_network, pmc_cloud_fetch=forbid_source_network,
                force_extract=False)
            write_json(worker / "extract_result.json", result)
            state = load_state(store)
            record_extract(state, result, now())
            save_state(state, store)
            curation = build_claim_curation(store, apply=True, roles=frozenset(cfg["curation_roles"]))
            write_json(worker / "curation_result.json", curation)
        frozen_store = pilot / "candidate" / pmid / "store"
        comparisons = [compare_semantics(frozen_store, store, folder) for folder in ("claims", "curated_claims")]
        frozen_curation = read_json(pilot / "candidate" / pmid / "curation_result.json")
        curation_equal = _curation_semantics(frozen_curation) == _curation_semantics(curation)
        stage_keys = ("studies_extracted", "studies_partially_extracted", "claims", "verification_attempted",
                      "verification_evaluable", "verification_status_counts", "verifier_technical_failures",
                      "chunks_planned", "chunks_successful", "chunks_failed", "invalid_source_evidence_spans")
        frozen_result = read_json(pilot / "candidate" / pmid / "extract_result.json")
        stage_diff = {k: {"frozen": frozen_result.get(k), "working": result.get(k)} for k in stage_keys
                      if frozen_result.get(k) != result.get(k)}
        source = manifest["sources"][pmid]
        source_hash = digest((store / "fulltext" / source["active_path"]).read_bytes())
        equal = all(c["semantic_equal"] for c in comparisons) and curation_equal and not stage_diff
        status.update(status="matched" if equal else "differences", finished_at=now(), actual_api_cost_usd=post.spent)
        receipt = {"pmid": pmid, "status": status["status"], "source_sha256": source_hash,
            "source_hash_equal": source_hash == source["sha256"], "comparisons": comparisons,
            "curation_decisions_equal": curation_equal, "stage_count_differences": stage_diff,
            "replay_call_count": len(post.records), "all_calls_cached": all(r.get("cached") is True for r in post.records),
            "rejected_response_fixture_calls": sum(r.get("replay_fixture_kind") == "rejected_response_fixture" for r in post.records),
            "actual_api_cost_usd": post.spent, "network_calls": 0,
            "frozen_state_phases": read_json(frozen_store / "state.json").get("phases"),
            "working_state_phases": read_json(store / "state.json").get("phases")}
        write_json(worker / "semantic_comparison.json", receipt)
        return receipt
    except Exception as exc:
        status.update(status="stopped", finished_at=now(), error_type=type(exc).__name__, error=str(exc)[:600],
                      actual_api_cost_usd=post.spent)
        raise
    finally:
        write_json(worker / "status.json", status)
        write_json(worker / "diagnostics.json", diagnose_worker(worker))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pilot", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--working", type=Path, default=CANDIDATE)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--pmid", action="append", choices=PMIDS, help="Repeat to select papers; default all three.")
    parser.add_argument("--run", action="store_true", help="Explicitly authorize local cache-only replay; never enables network.")
    args = parser.parse_args()
    if not args.run:
        parser.error("Pass --run only after final source edits and candidate workers are complete.")
    pilot, out, working = args.pilot.resolve(), args.out.resolve(), args.working.resolve()
    pmids = list(dict.fromkeys(args.pmid or PMIDS))
    receipts = []
    try:
        manifest, code = prepare_replay(pilot, out, working, pmids)
        sys.dont_write_bytecode = True
        sys.path.insert(0, str(working / "src"))
        for pmid in pmids:
            receipts.append(replay_paper(pilot, out, pmid, manifest))
        unchanged = code_manifest(working)["sha256"] == code["sha256"]
        summary = {"finished_at": now(), "working_code_sha256": code["sha256"], "working_code_unchanged": unchanged,
            "all_semantics_equal": unchanged and all(r["status"] == "matched" for r in receipts),
            "actual_api_cost_usd": sum(r["actual_api_cost_usd"] for r in receipts),
            "network_calls": 0, "papers": receipts}
        write_json(out / "replay_summary.json", summary)
        lines = ["# Final working-code cache replay", "", "All stores were fresh. Only frozen candidate API responses were used; no network or real key was used. "
                 "Rejected responses remain explicit failure fixtures outside the success cache and are rejected again by the same transport before the native fallback runs.", "",
                 "| PMID | Result | Raw semantic digest equal | Curated semantic digest equal | Cache replays |", "|---|---|---|---|---:|"]
        for row in receipts:
            lines.append(f"| {row['pmid']} | {row['status']} | {row['comparisons'][0]['semantic_equal']} | {row['comparisons'][1]['semantic_equal']} | {row['replay_call_count']} |")
        lines += ["", f"Working code remained unchanged: {unchanged}. Actual API cost: $0. "
                  "This checks implementation consistency, not scientific correctness or gold recall/precision.", ""]
        (out / "replay_summary.md").write_text("\n".join(lines))
        print(json.dumps({"out": str(out), "all_semantics_equal": summary["all_semantics_equal"], "network_calls": 0}))
        return 0 if summary["all_semantics_equal"] else 1
    except Exception as exc:
        if out.exists():
            write_json(out / "replay_stop.json", {"at": now(), "error_type": type(exc).__name__, "error": str(exc),
                                                   "completed_papers": receipts, "network_calls": 0})
        print(f"Replay stopped: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
