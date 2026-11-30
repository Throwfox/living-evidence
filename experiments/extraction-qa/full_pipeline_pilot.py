"""Isolated, resumable three-paper comparison through the production extraction API.

prepare is offline. run requires --execute and a per-worker spending threshold.
Run each (arm, PMID) in a separate process/store; report aggregates their ledgers.
No credentials are copied: the OpenRouter key is read only when run starts.
"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
import fcntl
import hashlib
import json
from pathlib import Path
import shutil
import sys
import time
import urllib.error
import urllib.request
import uuid

ROOT = Path(__file__).resolve().parent.parent
BASELINE = Path.home() / "living-evidence-work/code-unified-20261027/living-evidence-extract-review-unified-workspace-20261027"
CANDIDATE = ROOT / "living-evidence-next"
PAYLOAD = Path.home() / "living-evidence-work/fidelity-v3-20261027/payload"
DEFAULT_OUT = ROOT / "extraction-qa/results/full_pipeline_20261127"
PMIDS = ("42389160", "39796706", "41257737")
ARMS = ("baseline", "candidate")
CONFIG = {
    "extractor_a_model": "anthropic/claude-haiku-4.5",
    "extractor_b_model": "google/gemini-3-flash-preview",
    "judge_model": "anthropic/claude-sonnet-4.6",
    "max_chunk_chars": 12000, "overlap_chars": 1200, "max_chunks": 64,
    "max_attempts": 2, "extract_max_tokens": None,
    "reconcile_max_tokens": None, "verify_max_tokens": 2000,
    "timeout_seconds": 600,
    "curation_roles": ["primary", "secondary", "subgroup"],
}


def now():
    return datetime.now(timezone.utc).isoformat()


def digest(data):
    return hashlib.sha256(data).hexdigest()


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def code_manifest(repo):
    files = {str(p.relative_to(repo)): digest(p.read_bytes())
             for p in sorted((repo / "src").rglob("*.py"))}
    return {"root": str(repo), "sha256": digest(json.dumps(files, sort_keys=True).encode()), "files": files}


def prepare(args):
    out, payload = args.out.resolve(), args.payload.resolve()
    out.mkdir(parents=True, exist_ok=True)
    if (out / "manifest.json").exists():
        raise SystemExit("Already prepared; use run/report to resume, or choose a new --out.")
    state = read_json(payload / "state.json")
    index = read_json(payload / "fulltext/index.json")
    studies = {str(s["identifiers"]["pmid"]): s for s in
               (read_json(p) for p in (payload / "studies").glob("*.json"))}
    config = {**CONFIG, "max_chunk_chars": args.max_chunk_chars,
              "extract_max_tokens": args.extract_max_tokens,
              "reconcile_max_tokens": args.reconcile_max_tokens}
    manifest = {"schema_version": 1, "prepared_at": now(), "payload": str(payload),
                "scope": (state.get("protocol") or {}).get("scope_string"),
                "config": config, "arms": {"baseline": str(args.baseline.resolve()),
                                             "candidate": str(args.candidate.resolve())},
                "pmids": list(PMIDS), "sources": {},
                "comparison": "Complete baseline versus candidate bundle; renderer and prompt changes are not isolated.",
                "output_limit_policy": "Identical per-stage limits in both arms. Null preserves the production request/provider default; explicit CLI values override both arms.",
                "evaluation": "Engineering pilot on previously inspected development papers; no strict recall or precision claim."}
    for pmid in PMIDS:
        original = studies[pmid]
        sid = original["study_id"]
        source_entry = index[sid]
        source = payload / "fulltext" / source_entry["active_path"]
        source_hash = digest(source.read_bytes())
        if source_hash != source_entry["sha256"]:
            raise ValueError(f"Source checksum mismatch: {pmid}")
        manifest["sources"][pmid] = {"study_id": sid, "path": str(source),
            "sha256": source_hash, "study_json_sha256": digest((payload / "studies" / f"{sid}.json").read_bytes()),
            "active_path": source_entry["active_path"]}
        for arm in ARMS:
            store = out / arm / pmid / "store"
            study = json.loads(json.dumps(original))
            # Retain source provenance/version and identity; reset derived extraction fields only.
            study.update(claims=[], extracted_schema_version=None, extraction_coverage=None,
                         metadata_source_references=[], synthesis=None, transparency=None,
                         needs_review=False, review_reasons=[])
            write_json(store / "studies" / f"{sid}.json", study)
            target = store / "fulltext" / source_entry["active_path"]
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
            entry = {**source_entry, "extraction_pending": True}
            entry.pop("extracted_run_id", None)
            write_json(store / "fulltext/index.json", {sid: entry})
            fresh = {"store_path": str(store), "project_name": f"pilot-{arm}-{pmid}",
                     "query": state.get("query"), "created": now(), "updated": now(),
                     "protocol": state.get("protocol"), "phases": {}}
            write_json(store / "state.json", fresh)
    write_json(out / "manifest.json", manifest)
    print(json.dumps({"prepared": str(out), "workers": len(PMIDS) * len(ARMS), "network_calls": 0}))


class PilotStop(RuntimeError):
    """Stop the entire worker; never downgrade a budget/unknown-cost stop to a claim verdict."""


class CachedPost:
    def __init__(self, directory, config, budget_usd, execute=False, timeout=None, sender=None,
                 cache_directory=None, total_root=None, total_budget_usd=None):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.config, self.budget_usd, self.execute = config, budget_usd, execute
        self.timeout = timeout or config["timeout_seconds"]
        self.sender = sender
        self.total_root, self.total_budget_usd = total_root, total_budget_usd
        self.ledger = self.directory / "api_calls.jsonl"
        self.cache = Path(cache_directory) if cache_directory else self.directory / "cache"
        self.cache.mkdir(parents=True, exist_ok=True)
        self.records = [json.loads(line) for line in self.ledger.read_text().splitlines()] if self.ledger.exists() else []

    @property
    def spent(self):
        return sum(float(r.get("actual_cost_usd") or 0) for r in self.records)

    def log(self, record):
        self.records.append(record)
        with self.ledger.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
            handle.flush()

    def role(self, name):
        return lambda url, headers, body: self.post(name, url, headers, body)

    def post(self, role, url, headers, body):
        request = json.loads(body)
        if role.startswith("extractor"):
            max_tokens = self.config["extract_max_tokens"]
        elif role == "reconciliation":
            max_tokens = self.config["reconcile_max_tokens"]
        else:
            max_tokens = self.config["verify_max_tokens"]
        if max_tokens is not None:
            request["max_tokens"] = max_tokens
        request["usage"] = {"include": True}
        canonical = json.dumps({"url": url, "body": request}, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
        key = digest(canonical)
        cached_path = self.cache / f"{key}.json"
        # Cross-arm identical requests share responses. Lock per complete request body,
        # so unrelated papers may run concurrently without duplicate paid requests.
        with (self.cache / f"{key}.lock").open("a") as key_lock:
            fcntl.flock(key_lock, fcntl.LOCK_EX)
            return self._request_locked(role, url, headers, request, key, cached_path)

    def _request_locked(self, role, url, headers, request, key, cached_path):
        rec = {"at": now(), "role": role, "request_sha256": key,
               "model": request.get("model"), "max_tokens": request.get("max_tokens"),
               "actual_cost_usd": 0.0}
        started = time.perf_counter()
        write_json(self.directory / "requests" / f"{key}.json", {"url": url, "body": request})
        if cached_path.exists():
            cached = read_json(cached_path)
            response = cached["response"]
            rec.update(cached=True, usage=response.get("usage"),
                       finish_reason=(response.get("choices") or [{}])[0].get("finish_reason"))
        else:
            if not self.execute:
                raise PilotStop("Network disabled; --execute is required.")
            if any(r.get("cost_unknown") for r in self.records):
                raise PilotStop("A prior API call has unknown cost; reconcile its usage before resuming.")
            if self.spent >= self.budget_usd:
                raise PilotStop(f"Worker spending threshold reached: {self.spent:.4f} >= {self.budget_usd:.4f}")
            if self.total_root is not None and self.total_budget_usd is not None:
                total = 0.0
                for ledger in Path(self.total_root).glob("*/*/api_calls.jsonl"):
                    for line in ledger.read_text().splitlines():
                        try:
                            row = json.loads(line)
                        except json.JSONDecodeError:
                            raise PilotStop("Another worker is updating its ledger; resume this worker once the ledger is complete.")
                        total += float(row.get("actual_cost_usd") or 0)
                if total >= self.total_budget_usd:
                    raise PilotStop(f"Total spending threshold reached: {total:.4f} >= {self.total_budget_usd:.4f}")
            # Secrets remain solely in the in-memory HTTP headers, never in request artifacts.
            try:
                encoded = json.dumps(request).encode()
                if self.sender is not None:
                    raw = self.sender(url, headers, encoded)
                else:
                    req = urllib.request.Request(url, data=encoded, headers=headers, method="POST")
                    with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                        raw = resp.read()
                # Retain full bytes even when JSON/finish_reason is invalid; never salvage truncation.
                response_path = self.directory / "responses" / f"{key}-{uuid.uuid4().hex[:8]}.json"
                response_path.parent.mkdir(exist_ok=True)
                response_path.write_bytes(raw)
                response = json.loads(raw)
                usage = response.get("usage") or {}
                cost = usage.get("cost")
                rec.update(cached=False, usage=usage, actual_cost_usd=cost,
                           cost_unknown=cost is None, response_path=str(response_path),
                           finish_reason=(response.get("choices") or [{}])[0].get("finish_reason"))
                if cost is None:
                    rec["error"] = "API response omitted cost; no further paid calls allowed."
                if cost is not None and rec["finish_reason"] not in {"length", "max_tokens", "content_filter", "error"}:
                    write_json(cached_path, {"response": response, "request_sha256": key})
            except (OSError, ValueError) as exc:
                rec.update(cached=False, error=f"{type(exc).__name__}: transport failed", actual_cost_usd=None,
                           cost_unknown=not isinstance(exc, urllib.error.HTTPError))
                rec["latency_ms"] = round((time.perf_counter() - started) * 1000)
                self.log(rec)
                raise
        rec["latency_ms"] = round((time.perf_counter() - started) * 1000)
        self.log(rec)
        print(json.dumps({"stage": role, "model": rec["model"], "cached": rec["cached"],
                          "finish_reason": rec.get("finish_reason"), "spent_usd": round(self.spent, 5)}, ensure_ascii=False), flush=True)
        if rec.get("cost_unknown"):
            raise PilotStop("API cost missing; raw response retained for reconciliation.")
        if rec.get("finish_reason") in {"length", "max_tokens", "content_filter", "error"}:
            raise ValueError(f"Incomplete API response: finish_reason={rec['finish_reason']}; raw response retained")
        return json.dumps(response).encode()


def forbid_source_network(*args, **kwargs):
    raise PilotStop("Source network request forbidden: this pilot must use its frozen local full text.")


def run(args):
    if not args.execute:
        raise SystemExit("run requires --execute; prepare and report never call the API.")
    manifest = read_json(args.out / "manifest.json")
    worker = args.out / args.arm / args.pmid
    lock_path = worker / "worker.lock"
    with lock_path.open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit("This arm/paper worker is already running.")
        return run_locked(args, manifest, worker)


def run_locked(args, manifest, worker):
    repo = Path(manifest["arms"][args.arm])
    code = code_manifest(repo)
    pinned = worker / "code_manifest.json"
    if pinned.exists() and read_json(pinned)["sha256"] != code["sha256"]:
        raise SystemExit("Source code changed since this worker began; prepare a new output directory.")
    write_json(pinned, code)
    recipe = {"config": manifest["config"], "scope": manifest["scope"],
              "source": manifest["sources"][args.pmid]}
    recipe_path = worker / "run_recipe.json"
    if recipe_path.exists() and read_json(recipe_path) != recipe:
        raise SystemExit("Frozen configuration/source changed; prepare a new output directory to avoid stale chunk checkpoints.")
    write_json(recipe_path, recipe)
    store = worker / "store"
    source = manifest["sources"][args.pmid]
    local_source = store / "fulltext" / source["active_path"]
    if digest(local_source.read_bytes()) != source["sha256"]:
        raise SystemExit("Frozen source changed.")
    sys.path.insert(0, str(repo / "src"))
    from living_evidence.agent.dual_extractor import DualExtractorReconciler
    from living_evidence.agent.dual_verifier import DualVerifier
    from living_evidence.tools.pipeline.extract_run import run_extract
    from living_evidence.tools.claims.curation import build_claim_curation
    from living_evidence.tools.state.io import load_state, save_state
    from living_evidence.tools.state.ledger import record_extract
    cfg = manifest["config"]
    key = read_json(args.key_config).get("openrouter_api_key")
    if not key or key == "REPLACE_ME":
        raise SystemExit("OpenRouter key unavailable in the runtime config.")
    transport = CachedPost(worker, cfg, args.budget_usd, execute=True,
        cache_directory=args.out / "api-cache", total_root=args.out,
        total_budget_usd=args.total_budget_usd)
    extractor = DualExtractorReconciler(api_key=key, a_model=cfg["extractor_a_model"],
        b_model=cfg["extractor_b_model"], judge_model=cfg["judge_model"],
        post=transport.role("reconciliation"), max_chunk_chars=cfg["max_chunk_chars"],
        overlap_chars=cfg["overlap_chars"], max_chunks=cfg["max_chunks"], max_attempts=cfg["max_attempts"])
    extractor._a._post = transport.role("extractor_a")
    extractor._b._post = transport.role("extractor_b")
    verifier = DualVerifier(api_key=key, verifier_a_model=cfg["extractor_a_model"],
        verifier_b_model=cfg["extractor_b_model"], judge_model=cfg["judge_model"],
        post=transport.role("verification_judge"), max_attempts=cfg["max_attempts"])
    verifier._a._post = transport.role("verifier_a")
    verifier._b._post = transport.role("verifier_b")
    started = time.perf_counter()
    status = {"started_at": now(), "arm": args.arm, "pmid": args.pmid,
              "budget_threshold_usd": args.budget_usd, "status": "running"}
    write_json(worker / "status.json", status)
    exit_code = 0
    try:
        result = run_extract(store, extractor, scope=manifest["scope"], fetch=forbid_source_network,
            oa_fetch=forbid_source_network, openalex_fetch=forbid_source_network,
            pmc_cloud_fetch=forbid_source_network, verifier=verifier, force_extract=False,
            on_progress=lambda event: print(json.dumps({"progress": event}), flush=True))
        write_json(worker / "extract_result.json", result)
        state = load_state(store)
        record_extract(state, result, now())
        save_state(state, store)
        curation = build_claim_curation(store, apply=True, roles=frozenset(cfg["curation_roles"]))
        write_json(worker / "curation_result.json", curation)
        bad = any(result.get(k) for k in ("extractor_unreachable", "studies_partially_extracted", "chunks_failed", "verifier_technical_failures", "store_integrity_errors", "fulltext_errors", "needs_fulltext"))
        bad = bad or any(entry.get("error") for entry in getattr(extractor, "last_trace", []))
        status["status"] = "completed_with_issues" if bad else "completed"
    except Exception as exc:
        # Do not serialize exception objects/headers: credentials never enter the artifacts.
        status.update(status="stopped", error_type=type(exc).__name__,
                      error=str(exc)[:500] if isinstance(exc, PilotStop) else "See pipeline call artifacts and API ledger.")
        exit_code = 2
    finally:
        status.update(finished_at=now(), elapsed_seconds=round(time.perf_counter()-started, 2),
                      actual_cost_usd=round(transport.spent, 6))
        write_json(worker / "status.json", status)
        write_json(worker / "diagnostics.json", diagnose_worker(worker))
    print(json.dumps(status, ensure_ascii=False), flush=True)
    return exit_code


def _diagnostic_json(path, issues):
    """Read an artifact without changing live workers; surface concurrent/incomplete writes."""
    path = Path(path)
    if not path.exists():
        return None
    try:
        return read_json(path)
    except (OSError, ValueError) as exc:
        issues.append({"path": str(path), "error_type": type(exc).__name__})
        return None


def _diagnostic_ledger(path, issues):
    if not path.exists():
        return []
    records = []
    for number, line in enumerate(path.read_text().splitlines(), 1):
        try:
            records.append(json.loads(line))
        except ValueError:
            issues.append({"path": str(path), "line": number, "error_type": "incomplete_or_invalid_jsonl"})
    return records


def _native_parse_failures(value):
    """Count explicit failed parse attempts, not heuristics about model prose."""
    if isinstance(value, list):
        return sum(_native_parse_failures(x) for x in value)
    if not isinstance(value, dict):
        return 0
    outcome = value.get("outcome")
    own = int(isinstance(outcome, str) and outcome in {"parse_error", "parse_failure"})
    # Reconciliation's native parser records raw output + error instead of outcome.
    if value.get("role") == "judge" and value.get("error") and value.get("output") is not None:
        own += 1
    return own + sum(_native_parse_failures(value[k]) for k in ("call_trace", "attempt_history") if k in value)


def diagnose_worker(worker):
    worker = Path(worker)
    issues = []
    records = _diagnostic_ledger(worker / "api_calls.jsonl", issues)
    claims = [c for p in sorted((worker / "store/claims").glob("*.json"))
              if (c := _diagnostic_json(p, issues)) is not None]
    curated = [c for p in sorted((worker / "store/curated_claims").glob("*.json"))
               if (c := _diagnostic_json(p, issues)) is not None]
    statuses = Counter((c.get("extraction_check") or {}).get("status") or "missing" for c in claims)
    effects = Counter((c.get("finding") or {}).get("effect") or "missing" for c in claims)
    raw_relevance = Counter((c.get("relevance") or {}).get("disposition") or "missing" for c in claims)
    curated_relevance = Counter((c.get("relevance") or {}).get("disposition") or "missing" for c in curated)
    stages = {}
    all_roles = ("extractor_a", "extractor_b", "reconciliation", "verifier_a", "verifier_b", "verification_judge")
    for role in all_roles:
        rows = [r for r in records if r.get("role") == role]
        paid = [r for r in rows if not r.get("cached")]
        replayed = [r for r in rows if r.get("cached")]
        unique = {}
        for row in rows:
            key = row.get("request_sha256")
            cost = (row.get("usage") or {}).get("cost")
            if key and cost is not None:
                unique.setdefault(key, float(cost))
        stages[role] = {"api_attempts": len(paid), "cache_replays": len(replayed),
            "cost_usd": round(sum(r.get("actual_cost_usd") or 0 for r in paid), 6),
            "cached_replay_reference_cost_usd": round(sum((r.get("usage") or {}).get("cost") or 0 for r in replayed), 6),
            "unique_request_reference_cost_usd": round(sum(unique.values()), 6),
            "cost_unknown": sum(bool(r.get("cost_unknown")) for r in paid),
            "cached_reference_cost_unknown": sum((r.get("usage") or {}).get("cost") is None for r in replayed),
            "prompt_tokens": sum((r.get("usage") or {}).get("prompt_tokens") or 0 for r in paid),
            "completion_tokens": sum((r.get("usage") or {}).get("completion_tokens") or 0 for r in paid),
            "cached_replay_prompt_tokens": sum((r.get("usage") or {}).get("prompt_tokens") or 0 for r in replayed),
            "cached_replay_completion_tokens": sum((r.get("usage") or {}).get("completion_tokens") or 0 for r in replayed),
            "finish_reasons": dict(Counter(r.get("finish_reason") or "missing" for r in rows)),
            "observed_max_tokens": sorted({str(r.get("max_tokens", "provider default")) for r in rows}),
            "truncated_responses": sum(r.get("finish_reason") in {"length", "max_tokens"} for r in rows),
            "errors": sum(bool(r.get("error")) for r in rows)}
    audit = worker / "store/_audit/runs"
    extraction_paths = sorted(audit.glob("extract-*/calls/extractor-*.json"))
    extractions = [c for p in extraction_paths if (c := _diagnostic_json(p, issues)) is not None]
    latest = extractions[-1] if extractions else {}
    plan_paths = sorted(audit.glob("extract-*/chunk-plans/*.json"))
    plan = _diagnostic_json(plan_paths[-1], issues) if plan_paths else None
    verifier_paths = sorted(audit.glob("extract-*/calls/verifier-*.json"))
    verifier_artifacts = {}
    for path in verifier_paths:
        data = _diagnostic_json(path, issues)
        if data is not None:
            verifier_artifacts[data.get("claim_id") or path.stem] = data
    checkpoints = [c for p in sorted((worker / "store/_audit/chunk-checkpoints").rglob("*.json"))
                   if (c := _diagnostic_json(p, issues)) is not None]
    # Durable checkpoints retain stage traces even when the resumed run reuses a chunk.
    trace = [entry for c in checkpoints for entry in c.get("call_trace", [])]
    if not trace:
        trace = latest.get("call_trace", [])
    trace_counts, trace_errors = Counter(), []
    prompt_versions = Counter()
    for entry in trace:
        output = entry.get("output")
        if isinstance(output, list):
            trace_counts[entry.get("role") or "unknown"] += len(output)
        if entry.get("prompt_version"):
            prompt_versions[entry["prompt_version"]] += 1
        if entry.get("error"):
            trace_errors.append({"role": entry.get("role"), "error": entry.get("error"), "chunk": entry.get("chunk")})
    study_files = list((worker / "store/studies").glob("*.json"))
    study = _diagnostic_json(study_files[0], issues) if study_files else None
    coverage = (study or {}).get("extraction_coverage")
    result = _diagnostic_json(worker / "extract_result.json", issues)
    curation = _diagnostic_json(worker / "curation_result.json", issues)
    status = _diagnostic_json(worker / "status.json", issues) or {"status": "prepared"}
    expected_claims = len(latest["final_node_links"]) if isinstance(latest.get("final_node_links"), list) else None
    if expected_claims is not None:
        current_claim_ids = {Path(link).stem for link in latest["final_node_links"]}
        verifier_artifacts = {key: value for key, value in verifier_artifacts.items() if key in current_claim_ids}
    expected_chunks = (coverage or {}).get("total_chunks")
    if expected_chunks is None:
        expected_chunks = (plan or {}).get("chunk_count")
    if expected_chunks is None and result is not None:
        expected_chunks = result.get("chunks_planned")
    chunk_success = sum(c.get("status") == "success" for c in checkpoints)
    chunk_failure = sum(c.get("status") == "failure" for c in checkpoints)
    verifier_statuses = Counter((a.get("output") or {}).get("status") or "missing" for a in verifier_artifacts.values())
    verifier_technical = sum(bool(a.get("error")) for a in verifier_artifacts.values())
    active = status.get("status") == "running"
    completed_chunk_plan = expected_chunks is not None and expected_chunks > 0 and chunk_success == expected_chunks and not chunk_failure
    extraction_state = ("complete" if (coverage or {}).get("coverage_status") == "complete" or completed_chunk_plan else
                        "partial" if (coverage or {}).get("coverage_status") == "partial" else
                        "failed" if (coverage or {}).get("coverage_status") == "failed" else
                        "running" if active else "not_completed")
    reconcile_failed = [e for e in trace_errors if e.get("role") == "judge"]
    reconcile_state = ("fallback_or_error" if reconcile_failed else
                       "complete" if extraction_state == "complete" and latest else
                       "running" if active else "not_completed")
    verified_count = len(verifier_artifacts)
    verification_state = ("complete_with_technical_failures" if expected_claims is not None and verified_count == expected_claims and verifier_technical else
                          "complete" if expected_claims is not None and verified_count == expected_claims else
                          "running" if active and expected_claims is not None else
                          "not_started" if expected_claims is None else "partial")
    curation_state = ("complete" if curation is not None and curation.get("applied") else "not_started")
    completion = {
        "extraction": {"state": extraction_state, "expected_chunks": expected_chunks,
                       "successful_checkpoint_chunks": chunk_success, "failed_checkpoint_chunks": chunk_failure},
        "reconciliation": {"state": reconcile_state, "fallback_or_error_count": len(reconcile_failed)},
        "verification": {"state": verification_state, "expected_claims": expected_claims,
                         "completed_claims": verified_count, "statuses": dict(verifier_statuses),
                         "technical_failures": verifier_technical,
                         "judge_requirement": "Only verifier disagreements require a judge call; zero judge calls is not a missing stage."},
        "curation": {"state": curation_state, "counts": (curation or {}).get("counts")},
    }
    code = _diagnostic_json(worker / "code_manifest.json", issues)
    recipe = _diagnostic_json(worker / "run_recipe.json", issues)
    api_cost = round(sum(r.get("actual_cost_usd") or 0 for r in records), 6)
    cache_cost = round(sum((r.get("usage") or {}).get("cost") or 0 for r in records if r.get("cached")), 6)
    return {"status": status, "snapshot_at": now(), "raw_claims": len(claims), "curated_claims": len(curated),
            "protocol_specific_raw_claims": raw_relevance["protocol_specific"],
            "protocol_specific_curated_claims": curated_relevance["protocol_specific"],
            "raw_relevance_dispositions": dict(raw_relevance), "curated_relevance_dispositions": dict(curated_relevance),
            "verification_statuses": dict(statuses), "effect_types": dict(effects),
            "reconciled_drafts": len(latest.get("output") or []) if latest else None,
            "trace_output_counts": dict(trace_counts), "extractor_trace_errors": trace_errors,
            "native_parse_error_attempts": _native_parse_failures(trace) + sum(_native_parse_failures(a.get("call_trace", [])) for a in verifier_artifacts.values()),
            "extraction_coverage": coverage, "stage_completion": completion,
            "stages": stages, "api_cost_usd": api_cost, "cached_replay_reference_cost_usd": cache_cost,
            "invocation_reference_cost_usd": round(api_cost + cache_cost, 6),
            "cost_unknown_count": sum(bool(r.get("cost_unknown")) for r in records),
            "source": (recipe or {}).get("source"), "code_sha256": (code or {}).get("sha256"),
            "prompt_versions": dict(prompt_versions), "snapshot_read_issues": issues,
            "metric_note": "Persisted counts are engineering diagnostics, not strict recall/precision. During a running study, zero persisted claims can mean verification has not committed the study yet. API totals include completed calls only; cached reference costs are not charges."}


def report(args):
    manifest = read_json(args.out / "manifest.json")
    change = read_json(args.out / "change_manifest.json") if (args.out / "change_manifest.json").exists() else {}
    rows = [{"arm": arm, "pmid": pmid, **diagnose_worker(args.out / arm / pmid)}
            for arm in ARMS for pmid in PMIDS]
    # Do not overwrite worker diagnostics while a live worker may be committing them.
    total_cost = round(sum(r["api_cost_usd"] for r in rows), 6)
    cache_cost = round(sum(r["cached_replay_reference_cost_usd"] for r in rows), 6)
    write_json(args.out / "comparison.json", {"snapshot_at": now(), "manifest": manifest, "change_manifest": change,
        "workers": rows, "actual_api_cost_usd": total_cost,
        "cached_replay_reference_cost_usd": cache_cost,
        "invocation_reference_cost_usd": round(total_cost + cache_cost, 6),
        "cost_note": "Actual cost is charged completed API calls. Cached reference cost sums the original usage.cost of replayed invocations and is not an additional charge or a quote for a fresh run."})
    cfg = manifest["config"]
    def limit(value):
        return str(value) if value is not None else "provider default (not overridden)"
    lines = ["# Three-paper full-pipeline engineering comparison", "",
        f"Snapshot: {now()}. Running calls are not yet included in cost totals.", "",
        "These previously inspected development papers are an engineering pilot. No strict recall or precision is claimed. "
        "Both arms run the production dual extractor, reconciliation, dual verification with disagreement judge, and curation. "
        "The candidate is a bundle comparison; differences cannot be attributed to one change.", "",
        "## Frozen scope and configuration", "",
        change.get("implementation_scope", manifest.get("comparison", "")), "",
        f"Frozen candidate: `{manifest['arms']['candidate']}`. Later edits to the working copy are not represented by these runs.", "",
        f"Models: `{cfg['extractor_a_model']}`, `{cfg['extractor_b_model']}`; judge `{cfg['judge_model']}`. "
        f"Output token limits are identical in both arms: extraction {limit(cfg.get('extract_max_tokens'))}, "
        f"reconciliation {limit(cfg.get('reconcile_max_tokens'))}, verification {limit(cfg.get('verify_max_tokens'))}. "
        "These explicit limits are part of this experiment; it is not a byte-for-byte replay of the historical provider defaults. "
        "All length-limited raw responses are retained and rejected as incomplete.", "",
        "## Persisted results", "",
        "Protocol-specific counts use the stored relevance.disposition. Raw includes all persisted claims; curated applies the production role/relevance/verification policy. "
        "A running worker may not have committed any claims yet; its zeros are not a final result.", "",
        "| Arm | PMID | State | Raw | Protocol raw | Curated | Protocol curated | Verified raw |",
        "|---|---|---|---:|---:|---:|---:|---:|"]
    for r in rows:
        lines.append(f"| {r['arm']} | {r['pmid']} | {r['status']['status']} | {r['raw_claims']} | {r['protocol_specific_raw_claims']} | "
                     f"{r['curated_claims']} | {r['protocol_specific_curated_claims']} | {r['verification_statuses'].get('verified', 0)} |")
    lines += ["", "## Stage completeness", "", "A zero disagreement-judge call count is valid when both verifiers agree. "
        "Chunk success alone does not establish scientifically correct extraction.", "",
        "| Arm | PMID | Extraction | Reconciliation | Verification | Curation | Parse failures | Truncated responses |",
        "|---|---|---|---|---|---|---:|---:|"]
    for r in rows:
        s = r["stage_completion"]
        trunc = sum(x["truncated_responses"] for x in r["stages"].values())
        lines.append(f"| {r['arm']} | {r['pmid']} | {s['extraction']['state']} | {s['reconciliation']['state']} | "
                     f"{s['verification']['state']} | {s['curation']['state']} | {r['native_parse_error_attempts']} | {trunc} |")
    lines += ["", "## API cost", "",
        "Actual cost is the amount recorded for completed paid calls. Cache replay reference cost is the original response's usage.cost summed over replayed invocations; "
        "it is not charged again and is not an independent estimate of a fresh run. Repeated replay invocations remain visible. "
        "Per-stage token usage and distinct-request reference costs are in comparison.json.", "",
        "| Arm | PMID | Paid attempts | Cache replays | Actual USD | Cache reference USD | Unknown-cost calls |",
        "|---|---|---:|---:|---:|---:|---:|"]
    for r in rows:
        paid = sum(x["api_attempts"] for x in r["stages"].values())
        replays = sum(x["cache_replays"] for x in r["stages"].values())
        lines.append(f"| {r['arm']} | {r['pmid']} | {paid} | {replays} | {r['api_cost_usd']:.4f} | "
                     f"{r['cached_replay_reference_cost_usd']:.4f} | {r['cost_unknown_count']} |")
    lines += ["", f"Actual completed-call cost across both arms: ${total_cost:.4f}. Cache replay reference amount: ${cache_cost:.4f}.", "",
        "## Source and code identity", "",
        "Both arms use the same original source bytes. Rendered text and prompts can differ. Full source hashes, per-worker source recipes, code hashes and observed prompt versions are in comparison.json.", "",
        "| PMID | Source SHA256 |", "|---|---|"]
    for pmid, source in manifest["sources"].items():
        lines.append(f"| {pmid} | `{source['sha256']}` |")
    read_issues = sum(len(r["snapshot_read_issues"]) for r in rows)
    lines += ["", f"Snapshot read issues: {read_issues}. Any incomplete concurrent reads are listed explicitly in comparison.json; rerun report after workers finish.", ""]
    (args.out / "comparison.md").write_text("\n".join(lines), encoding="utf-8")
    print(str(args.out / "comparison.md"))

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("prepare")
    p.add_argument("--payload", type=Path, default=PAYLOAD)
    p.add_argument("--baseline", type=Path, default=BASELINE)
    p.add_argument("--candidate", type=Path, default=CANDIDATE)
    p.add_argument("--max-chunk-chars", type=int, default=CONFIG["max_chunk_chars"])
    p.add_argument("--extract-max-tokens", type=int, default=CONFIG["extract_max_tokens"])
    p.add_argument("--reconcile-max-tokens", type=int, default=CONFIG["reconcile_max_tokens"])
    p = sub.add_parser("run")
    p.add_argument("--arm", choices=ARMS, required=True)
    p.add_argument("--pmid", choices=PMIDS, required=True)
    p.add_argument("--execute", action="store_true")
    p.add_argument("--budget-usd", type=float, required=True, help="Cumulative per-worker threshold; an in-flight request may exceed it.")
    p.add_argument("--total-budget-usd", type=float, default=40.0, help="Aggregate threshold across all workers; in-flight requests may exceed it.")
    p.add_argument("--key-config", type=Path, default=ROOT / "living-evidence-main/config.json")
    sub.add_parser("report")
    args = parser.parse_args()
    args.out = args.out.resolve()
    if args.command == "prepare":
        prepare(args)
    elif args.command == "run":
        if args.budget_usd <= 0:
            parser.error("--budget-usd must be positive")
        return run(args)
    else:
        report(args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
