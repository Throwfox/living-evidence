#!/usr/bin/env python3
"""Verify a named list of stored claims again, in place, with the pipeline's own verification step.

Why: a change to what the verifiers are shown can touch a few claims only (2026-12-19: the passage
changes for 79 of the frozen store's 3,565 claims). The pipeline verifies claims only while it
extracts a whole study, so doing those studies again would send every other claim of theirs to the
verifiers once more. This does the named claims only, the way the pipeline's `remediate-claims`
does: read the stored claim, call `_verify_claim`, write the claim back.

What is done to each claim:
  1. The claim file is copied to RUN/before/ (once).
  2. The claim is put back to how it was before verification: the review reason the verifier
     added ("verify: ...") is taken off, needs_review follows the reasons that are left, and a
     disagreement the verifier noted on the finding is taken off. (Checked on the frozen store,
     all 3,565 claims: a verified claim has no "verify:" reason, a rejected one has exactly one,
     and needs_review of a verified claim is "has other reasons".)
  3. `_verify_claim` runs with the same verifiers the extract command builds from the config.
  4. The claim is written back, and a verifier record like the pipeline's is kept in
     STORE/_audit/runs/reverify-<time>-<id>/calls/.
Nothing else in the store is touched: claim ids, studies, extraction results stay as they are.

It stops when too many claims that were verified are not verified now (--stop-lost), or after
three technical failures in a row. Start it again with --resume RUN to finish the rest.

  python -I reverify_claims.py --store STORE --config CONFIG --claims IDS.json --reason "..."
         [--src REPO/src] [--dry-run] [--resume RUN_DIR] [--stop-lost N]
"""
import argparse, hashlib, json, shutil, subprocess, sys, uuid
from datetime import datetime, timezone
from pathlib import Path


def now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def before_verification(claim):
    """The stored claim as the pipeline had it just before it called the verifiers."""
    reasons = [r for r in claim.review_reasons if not r.startswith("verify:")]
    update = {"review_reasons": reasons, "needs_review": bool(reasons)}
    finding = claim.finding
    mark = getattr(finding, "source_disagreement", None)
    if mark is not None and getattr(mark, "noted_by", None) == "verifier":
        update["finding"] = finding.model_copy(update={"source_disagreement": None})
    return claim.model_copy(update=update)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--store", required=True)
    ap.add_argument("--config", required=True)
    ap.add_argument("--claims", required=True, help="JSON file: a list of claim ids")
    ap.add_argument("--reason", required=True)
    ap.add_argument("--src", default=str(Path.home() / "living-evidence-work" / "extraction-v2" / "src"))
    ap.add_argument("--dry-run", action="store_true", help="list what would be done; calls no model, writes nothing")
    ap.add_argument("--resume", help="a reverify run folder to finish")
    ap.add_argument("--stop-lost", type=int, default=6,
                    help="stop when this many claims that were verified are not verified now")
    a = ap.parse_args(argv)
    sys.path.insert(0, a.src)
    from living_evidence.agent.dual_verifier import DualVerifier
    from living_evidence.tools.audit import write_artifact
    from living_evidence.tools.config import load_config
    from living_evidence.tools.pipeline.extract_run import _store_integrity, _verify_claim, local_fulltext
    from living_evidence.tools.schema.mdio import read_node, write_node

    store = Path(a.store)
    repo = Path(a.src).parent
    commit = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    dirty = subprocess.run(["git", "-C", str(repo), "status", "--porcelain"], capture_output=True, text=True).stdout.strip()
    if dirty and not a.dry_run:
        print(json.dumps({"error": f"{repo} has changes that are not committed; the run would not be on a known commit"}))
        return 1
    ids = json.loads(Path(a.claims).read_text())
    rows = []
    for cid in ids:
        path = store / "claims" / f"{cid}.json"
        if not path.exists():
            print(json.dumps({"error": f"no such claim in the store: {cid}"}))
            return 1
        rows.append((read_node(path).study_id, cid, path))
    rows.sort()
    linked = {sid: set(json.loads((store / "studies" / f"{sid}.json").read_text()).get("claims") or [])
              for sid in {r[0] for r in rows}}
    stray = [cid for sid, cid, _ in rows if cid not in linked[sid]]
    if stray:
        print(json.dumps({"error": "claims not linked from their study", "claims": stray}))
        return 1
    if a.dry_run:
        print(json.dumps({"dry_run": True, "claims": len(rows), "studies": len(linked), "commit": commit,
                          "uncommitted_changes": bool(dirty)}))
        return 0

    cfg = load_config(a.config)
    key = cfg.get("openrouter_api_key")
    if not key:
        print(json.dumps({"error": "openrouter_api_key not set"}))
        return 1
    ex, vf = cfg.get("extract", {}), cfg.get("verify", {})
    models = {"verifier_a": vf.get("verifier_a_model", ex.get("extractor_a_model", "anthropic/claude-haiku-4.5")),
              "verifier_b": vf.get("verifier_b_model", ex.get("extractor_b_model", "google/gemini-3-flash-preview")),
              "verify_judge": vf.get("judge_model", ex.get("judge_model", "anthropic/claude-sonnet-4.6"))}
    verifier = DualVerifier(api_key=key, verifier_a_model=models["verifier_a"],
                            verifier_b_model=models["verifier_b"], judge_model=models["verify_judge"])

    if a.resume:
        run_dir = Path(a.resume)
        manifest = json.loads((run_dir / "manifest.json").read_text())
        if manifest["commit"] != commit:
            print(json.dumps({"error": f"the run was started on {manifest['commit'][:7]}, the code is now {commit[:7]}"}))
            return 1
    else:
        run_id = f"reverify-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}-{uuid.uuid4().hex[:8]}"
        run_dir = store / "_audit" / "runs" / run_id
        write_artifact(run_dir / "manifest.json", {
            "run_id": run_id, "started": now(), "reason": a.reason, "commit": commit, "models": models,
            "claims": [cid for _, cid, _ in rows], "studies": sorted(linked),
            "what": "the named claims are verified again in place; nothing else in the store is touched"})
    log = run_dir / "progress.jsonl"
    done = {}
    if log.exists():
        for line in log.read_text().splitlines():
            rec = json.loads(line)
            if rec["status_now"] != "technical_failure":
                done[rec["claim_id"]] = rec

    texts, failures_in_a_row, lost, stopped = {}, 0, sum(r["status_before"] == "verified" and r["status_now"] != "verified" for r in done.values()), None
    for n, (sid, cid, path) in enumerate(rows, 1):
        if cid in done:
            continue
        keep = run_dir / "before" / f"{cid}.json"
        if not keep.exists():
            keep.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, keep)
        stored = read_node(keep)                      # always start from the claim as it was before this run
        if sid not in texts:
            texts[sid] = local_fulltext(store / "fulltext", sid, study=read_node(store / "studies" / f"{sid}.json"))
        text = texts[sid]
        old = stored.extraction_check
        reference = dict(old.input_reference or {})
        if reference.get("sha256") != hashlib.sha256((text or "").encode("utf-8")).hexdigest():
            print(json.dumps({"error": f"{cid}: the paper text is not the one the claim was verified against"}))
            return 1
        reference = {**reference, "evidence": [e.model_dump(mode="json") for e in stored.evidence],
                     "verified_again": {"reason": a.reason, "commit": commit, "run": run_dir.name}}
        claim, _mismatched, technical = _verify_claim(before_verification(stored), text, verifier,
                                                      input_reference=reference)
        check = claim.extraction_check
        status = check.status or "technical_failure"
        write_node(claim, path)
        write_artifact(run_dir / "calls" / f"verifier-{cid}.json", {
            "component": "verifier", "claim_id": cid, "backend": check.backend, "model": check.model,
            "prompt_version": next((x.get("prompt_version") for x in check.call_trace if x.get("prompt_version")), None),
            "input_reference": reference, "output": check.model_dump(mode="json"), "attempt": check.attempts,
            "latency_ms": sum(x.get("latency_ms", 0) for x in check.call_trace),
            "error": (check.note if technical else None), "call_trace": check.call_trace,
            "final_node_links": [f"claims/{cid}.json"]})
        cost = sum(float((x.get("usage") or {}).get("cost") or 0) for x in check.call_trace)
        rec = {"at": now(), "study_id": sid, "claim_id": cid, "status_before": old.status, "cause_before": old.cause,
               "status_now": status, "cause_now": check.cause, "cost_usd": round(cost, 5)}
        with open(log, "a") as fh:
            fh.write(json.dumps(rec) + "\n")
        print(f"{n}/{len(rows)} {sid} {cid}: {old.status} -> {status}", flush=True)
        if status == "technical_failure":
            failures_in_a_row += 1
            if failures_in_a_row >= 3:
                stopped = "three technical failures in a row"
                break
            continue
        failures_in_a_row = 0
        done[cid] = rec
        lost += old.status == "verified" and status != "verified"
        if lost >= a.stop_lost:
            stopped = f"{lost} claims that were verified are not verified now (limit {a.stop_lost})"
            break

    recs = list(done.values())
    integrity = _store_integrity(store)
    result = {
        "run": str(run_dir), "finished": now(), "stopped": stopped, "commit": commit,
        "claims_named": len(rows), "claims_done": len(recs),
        "technical_failures_left": sorted({cid for _, cid, _ in rows} - set(done)) if not stopped else None,
        "before": {s: sum(r["status_before"] == s for r in recs) for s in ("verified", "mismatch", "unsupported", "technical_failure")},
        "now": {s: sum(r["status_now"] == s for r in recs) for s in ("verified", "mismatch", "unsupported")},
        "verified_before_not_now": [r["claim_id"] for r in recs if r["status_before"] == "verified" and r["status_now"] != "verified"],
        "not_verified_before_verified_now": [r["claim_id"] for r in recs if r["status_before"] != "verified" and r["status_now"] == "verified"],
        "cost_usd_from_call_records": round(sum(r["cost_usd"] for r in recs), 4),
        "store_integrity_errors": len(integrity.get("errors") or []),
    }
    write_artifact(run_dir / "result.json", result)
    print(json.dumps(result, indent=1))
    return 2 if stopped else 0


if __name__ == "__main__":
    sys.exit(main())
