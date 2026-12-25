#!/usr/bin/env python3
"""The frozen extraction run on the 94 full texts, watched from outside the pipeline.

  frozen_run.py check                 free: what would run, what it is expected to cost, is everything in place
  frozen_run.py go                    paid: read-figures, then extract; pauses by the rules below
  frozen_run.py go                    (again) resumes: finished studies are skipped, finished chunks are reused
  frozen_run.py go --ack RULE[,RULE]  resume with a pause rule switched off for this invocation
  frozen_run.py go --set name=value   resume with a limit changed for this invocation
  frozen_run.py status                where the run is
  frozen_run.py replay --store S      free: apply the rules to a finished run in store S (to test the rules)

Nothing in the pipeline is changed. The pipeline's own command line is started as a
child process; its per-study records under <store>/_audit/runs/<run>/ are read after
each study, and the run is paused between two studies when a rule trips. A study's
claims are written only when the whole study is done, so a pause between studies
loses at most the first seconds of the next study.

Pause rules (limits in LIMITS; each can be acknowledged with --ack):
  api          2 studies in a row failed outright (outage, credit, key limit)
  chunks       failed chunks: 3 or more and over 3% of chunks; or half the chunks of one study
  fallback     more than 10% of chunks kept one extractor's drafts unjudged (the other extractor
               failed, or the judge's reply was unusable)
  scope_drops  the judge dropped results for scope / relevance: 5 in one study or 12 in all (the 12/18 bug)
  judge_drops  the judge dropped more than 30% of all drafts
  verify       more than 20% of claims not verified (after 150 claims), or 10 verifier failures
  zero_claims  5 extracted studies in a row gave no claim
  cost_rate    more than $0.60 a chunk (after 40 chunks); the rate is the extraction calls' own cost
  projection   spent (everything, figure reading included) + remaining chunks x $/chunk passes the limit
  canary       a dev paper scores under 85% of its best dev result (strict, verified claims)
  figures      read-figures: more than 20% of images failed
  stall        nothing written for 25 minutes
  changes      a pass that only verifies again (redo --compare-with COPY): a study's claims are not the
               same ones as in the copy; or 4 or more and over 10% of a study's verified claims are not
               verified now; or over 3% of all verified claims done again so far (after 150)
  watch        this script failed three times to read a study's records
To stop by hand: kill -INT $(cat <run>/watch/supervisor.pid); the run pauses the same way.
The pipeline's own --max-cost is the hard stop behind `projection`.

Only the five dev papers are scored against gold. The test papers are never scored here.
"""
import argparse
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(os.path.dirname(os.path.abspath(__file__)))
WORK = Path.home() / "living-evidence-work"
RUN = WORK / "frozen-run-20261218"
REPO = WORK / "extraction-v2"
PY = Path.home() / ".venvs" / "living-evidence-dev" / "bin" / "python"
EXPECTED_COMMIT = "a6cc730"   # 12/19 pm: + verification changes (numbers' passage shown, subgroup/time/analysis in the claim summary, printed-interval rule); b9d27b2: study card reads past a structured abstract's Results line (41ac281: judge reply parser; 8b1088a: primary-study sentence reworded; 9b9be54 before)
EXPECTED_MODELS = {
    "extractor_a": "anthropic/claude-haiku-4.5", "extractor_b": "google/gemini-3-flash-preview",
    "judge": "anthropic/claude-sonnet-4.6", "verifier_a": "anthropic/claude-haiku-4.5",
    "verifier_b": "google/gemini-3-flash-preview", "verify_judge": "anthropic/claude-sonnet-4.6",
}

LIMITS = {
    "figures_cap_usd": 12.0,             # --max-cost of read-figures (tool estimate $3.6-5.4; the pilot ran 1.8x its estimate)
    "total_cap_usd": 180.0,              # hard stop: figures + extract, all invocations together
    "projected_total_usd": 172.0,        # pause between studies when the projection passes this
    "projection_after_chunks": 60,
    "usd_per_chunk": 0.60, "usd_per_chunk_after_chunks": 40,
    "failed_chunk_share": 0.03, "failed_chunks_min": 3, "study_failed_chunk_share": 0.5,
    "consecutive_failed_studies": 2,
    "single_extractor_share": 0.10, "single_extractor_after_chunks": 30,
    "scope_drops_one_study": 5, "scope_drops": 12,
    "judge_drop_share": 0.30, "judge_drop_after_drafts": 300,
    "not_verified_share": 0.20, "not_verified_after_claims": 150, "verifier_failures": 10,
    "zero_claim_streak": 5,
    "canary_share_of_reference": 0.85,     # the user's decision of 2026-12-18 (was 0.70)
    "figures_failed_share": 0.20,
    "stall_minutes": 25,
    # A pass that only verifies again (after `redo --compare-with COPY`): every study done again is
    # compared with the copy of the store taken before the pass (the user's condition of 2026-12-19:
    # pause when the results change a lot). Dev 5 papers, same pass: the claims were the same ones in
    # every paper; 4 of 494 verified claims were not verified afterwards (0.8%), at most 3 in one paper.
    "changed_claims_one_study": 0,                                    # claims gone or new in one study
    "lost_verified_min": 4, "lost_verified_share_one_study": 0.10,    # verified before, not now: one study
    "lost_verified_share": 0.03, "lost_verified_after_claims": 150,   # ... all studies done again so far
    # A study named in run_info "expect_reextraction" is extracted again in the pass (its saved chunk
    # results do not fit the current code), so its claims are new ones: only their number is compared.
    "reextracted_claims_change_share": 0.30,
    # flags only (listed for a person, the run goes on)
    "flag_study_usd": 10.0, "flag_study_not_verified_share": 0.40, "flag_study_drop_share": 0.50,
}
# PMID -> (paper, best strict true positives on verified claims, numbers in the extractor's text)
# from results/pilot_v2_final5_20261217 and results/dev4_recheck_20261219.
# Best strict result of each dev paper on verified claims. Since the dev re-check of 2026-12-19
# on 8b1088a (dev5-recheck-20261219): W2-02 32 (was 32), W2-03 58 (57), W2-05 16 (15),
# W2-16 23 (21), W2-19 66 (65).
DEV_REFERENCE = {
    "37664227": ("W2-02", 32), "41257737": ("W2-03", 58), "41749007": ("W2-05", 16),
    "42389160": ("W2-16", 23), "39796706": ("W2-19", 66),
}
# A judge drop reason that speaks of scope or relevance. Judge v9 may drop a draft only as
# another study's finding or as a number that is not an effect estimate comparing the groups.
SCOPE_REASON = re.compile(
    r"\bscope\b|not (?:a |an )?cancer|off[- ]topic|irrelevant|not relevant"
    r"|not (?:a |an |the )?(?:outcome|endpoint) of interest", re.I)
PROGRESS = re.compile(r"^extract: (\d+)/(\d+) — (s_[0-9a-f]+)")
TRACE_TO_BILLED = 1.12     # dev re-check: the calls on record added up to $8.17, the meter said $9.14


def now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def read_json(path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(value, indent=1, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def share(n, d):
    return n / d if d else 0.0


# ---------------------------------------------------------------- one study's numbers

def study_metrics(run_dir, sid):
    """What the pipeline recorded for one study in this run. `state` is extracted,
    failed (no claim set written), no_fulltext or skipped (already up to date)."""
    run_dir = Path(run_dir)
    res = read_json(run_dir / "fulltext-resolution" / f"{sid}.json", {}) or {}
    m = {"study_id": sid, "pmid": res.get("pmid"), "fulltext": res.get("disposition"),
         "source": res.get("source"), "newly_acquired": bool(res.get("newly_acquired"))}
    call = read_json(run_dir / "calls" / f"extractor-{sid}.json")
    if call is None:
        m["state"] = "skipped" if res.get("source_text_sha256") else "no_fulltext"
        return m
    trace = call.get("call_trace") or []
    done = read_json(run_dir / "chunk-completion" / f"{sid}.json", {}) or {}
    plan = read_json(run_dir / "chunk-plans" / f"{sid}.json", {}) or {}
    failed = len(done.get("failed_chunks") or [])
    ok = int(done.get("successful_chunks") or 0)
    m["chunks"] = int(done.get("total_chunks") or plan.get("chunk_count") or ok + failed)
    m["chunks_failed"] = failed
    m["error"] = call.get("error")
    links = call.get("final_node_links") or []
    m["state"] = "failed" if call.get("error") else "extracted"
    m["drafts"] = len(call.get("output") or [])
    m["claims"] = len(links)
    m["single_extractor"] = sum(e.get("role") == "single_extractor" for e in trace)
    # judge reply unusable: the pipeline keeps extractor A's drafts for that chunk, unjudged
    m["judge_failed"] = sum(e.get("role") == "judge" and bool(e.get("error")) for e in trace)
    m["extractor_errors"] = sum(bool(e.get("error")) for e in trace
                                if str(e.get("role", "")).startswith("extractor"))
    m["chunks_reused"] = sum(bool(e.get("checkpoint_reused")) for e in trace)
    judged = dropped = scope = unaccounted = 0
    examples = []
    for e in trace:
        if e.get("role") != "judge":
            continue
        notes = e.get("decision_notes") or {}
        judged += int(notes.get("drafts") or 0)
        unaccounted += len(notes.get("unaccounted") or [])
        for d in notes.get("dropped") or []:
            dropped += 1
            reason = str((d or {}).get("reason") or "")
            if SCOPE_REASON.search(reason):
                scope += 1
                if len(examples) < 3:
                    examples.append(reason[:160])
    m.update(judge_drafts=judged, judge_dropped=dropped, scope_drops=scope,
             scope_drop_examples=examples, judge_unaccounted=unaccounted)
    cost = sum(float((e.get("usage") or {}).get("cost") or 0) for e in trace)
    status = {}
    failures = 0
    for link in links:
        v = read_json(run_dir / "calls" / f"verifier-{Path(link).stem}.json")
        if v is None:
            continue
        out = v.get("output") or {}
        s = out.get("status") or "technical_failure"
        status[s] = status.get(s, 0) + 1
        failures += int(bool(v.get("error")) or s == "technical_failure")
        cost += sum(float((e.get("usage") or {}).get("cost") or 0) for e in v.get("call_trace") or [])
    m["verification"] = status
    m["not_verified"] = status.get("mismatch", 0) + status.get("unsupported", 0)
    m["verifier_failures"] = failures
    m["trace_usd"] = round(cost, 4)
    m["extract_minutes"] = round(float(call.get("latency_ms") or 0) / 60000, 1)
    return m


# ---------------------------------------------------------------- the rules

def compare_with_before(store, before_store, sid):
    """How a study's claims differ from the copy of the store taken before this pass. A pass after
    `redo` reuses the saved extraction results and only verifies again, so the claims should be the
    same ones. None when the copy has no claims for the study (nothing to compare with)."""
    def verdicts(root):
        study = read_json(Path(root) / "studies" / f"{sid}.json") or {}
        out = {}
        for cid in study.get("claims") or []:
            claim = read_json(Path(root) / "claims" / f"{cid}.json")
            if claim is not None:
                out[cid] = (claim.get("extraction_check") or {}).get("status")
        return out
    old, new = verdicts(before_store), verdicts(store)
    if not old:
        return None
    both = set(old) & set(new)
    return {"claims_before": len(old), "claims_now": len(new),
            "gone": len(set(old) - set(new)), "new": len(set(new) - set(old)),
            "verified_before": sum(s == "verified" for s in old.values()),
            "verified_now": sum(s == "verified" for s in new.values()),
            "lost": sorted(c for c in both if old[c] == "verified" and new[c] != "verified"),
            "gained": sum(old[c] != "verified" and new[c] == "verified" for c in both)}


def changes_pause(sid, changes, limits, reextracted=False):
    """The sentence that pauses the run for one study's changes, or None."""
    if not changes:
        return None
    L, lost = limits, len(changes["lost"])
    if reextracted:
        before, now_ = changes["claims_before"], changes["claims_now"]
        if abs(now_ - before) > L["reextracted_claims_change_share"] * before:
            return (f"{sid} was extracted again: {before} claims before this pass, {now_} now "
                    f"(limit: a change of {L['reextracted_claims_change_share']:.0%})")
        return None
    if changes["gone"] + changes["new"] > L["changed_claims_one_study"]:
        return (f"{sid}: {changes['claims_before']} claims before this pass, {changes['claims_now']} now "
                f"({changes['gone']} gone, {changes['new']} new). Only verification is done again, "
                f"so the claims should be the same ones")
    if lost >= L["lost_verified_min"] and share(lost, changes["verified_before"]) > L["lost_verified_share_one_study"]:
        return (f"{sid}: {lost} of {changes['verified_before']} claims that were verified before this pass "
                f"are not verified now (limit {L['lost_verified_min'] - 1} or {L['lost_verified_share_one_study']:.0%} "
                f"in one study; dev: at most 3): {' '.join(changes['lost'][:8])}")
    return None


def evaluate(rows, limits, spent_usd=None, chunks_total=None):
    """Pause reasons and flags from the studies finished so far (in run order).
    Returns (pauses, flags, totals); pauses is a list of (rule, sentence)."""
    L = limits
    done = [r for r in rows if r.get("state") in ("extracted", "failed")]
    chunks = sum(r.get("chunks", 0) for r in done)
    failed_chunks = sum(r.get("chunks_failed", 0) for r in done)
    single = sum(r.get("single_extractor", 0) for r in done)
    judge_failed = sum(r.get("judge_failed", 0) for r in done)
    drafts = sum(r.get("judge_drafts", 0) for r in done)
    dropped = sum(r.get("judge_dropped", 0) for r in done)
    scope = sum(r.get("scope_drops", 0) for r in done)
    claims = sum(r.get("claims", 0) for r in done)
    not_verified = sum(r.get("not_verified", 0) for r in done)
    verifier_failures = sum(r.get("verifier_failures", 0) for r in done)
    trace_usd = sum(r.get("trace_usd", 0) for r in done)
    spent = spent_usd if spent_usd is not None else trace_usd * TRACE_TO_BILLED
    per_chunk = share(trace_usd * TRACE_TO_BILLED, chunks)
    left = max((chunks_total or 0) - chunks, 0)
    projected = spent + left * per_chunk if chunks_total else None
    totals = {"studies_done": len(done), "studies_extracted": sum(r["state"] == "extracted" for r in done),
              "chunks_done": chunks, "chunks_total": chunks_total, "failed_chunks": failed_chunks,
              "single_extractor_chunks": single, "judge_failed_chunks": judge_failed, "judge_drafts": drafts, "judge_dropped": dropped,
              "scope_drops": scope, "claims": claims, "not_verified": not_verified,
              "verifier_failures": verifier_failures, "spent_usd": round(spent, 2),
              "usd_per_chunk": round(per_chunk, 3),
              "projected_total_usd": None if projected is None else round(projected, 2),
              "no_fulltext": sum(r.get("state") == "no_fulltext" for r in rows)}
    pauses, flags = [], []

    compared = [r["changes"] for r in done if r.get("changes")]
    if compared:
        was_verified = sum(c["verified_before"] for c in compared)
        lost = sum(len(c["lost"]) for c in compared)
        totals["compared_with_before"] = {
            "studies": len(compared), "claims_before": sum(c["claims_before"] for c in compared),
            "claims_now": sum(c["claims_now"] for c in compared),
            "claims_gone": sum(c["gone"] for c in compared), "claims_new": sum(c["new"] for c in compared),
            "verified_before": was_verified, "verified_now": sum(c["verified_now"] for c in compared),
            "verified_lost": lost, "verified_gained": sum(c["gained"] for c in compared)}
        if was_verified >= L["lost_verified_after_claims"] and share(lost, was_verified) > L["lost_verified_share"]:
            pauses.append(("changes", f"{lost} of {was_verified} claims that were verified before this pass are "
                                      f"not verified now, over {len(compared)} studies "
                                      f"(limit {L['lost_verified_share']:.0%}; dev: 0.8%)"))

    tail = 0
    for r in reversed(done):
        if r["state"] == "failed" or (r.get("chunks") and r.get("chunks_failed") == r.get("chunks")):
            tail += 1
        else:
            break
    if tail >= L["consecutive_failed_studies"]:
        pauses.append(("api", f"the last {tail} studies failed outright "
                              f"(last error: {str(done[-1].get('error'))[:160]})"))
    if failed_chunks >= L["failed_chunks_min"] and share(failed_chunks, chunks) > L["failed_chunk_share"]:
        pauses.append(("chunks", f"{failed_chunks} of {chunks} chunks failed "
                                 f"(limit {L['failed_chunk_share']:.0%}; dev runs: 0)"))
    if done:
        last = done[-1]
        if last.get("chunks", 0) >= 2 and share(last.get("chunks_failed", 0), last["chunks"]) >= L["study_failed_chunk_share"]:
            pauses.append(("chunks", f"{last['study_id']}: {last['chunks_failed']} of {last['chunks']} chunks failed"))
    if chunks >= L["single_extractor_after_chunks"] and share(single + judge_failed, chunks) > L["single_extractor_share"]:
        pauses.append(("fallback", f"{single + judge_failed} of {chunks} chunks kept one extractor's drafts unjudged "
                                   f"({single} because the other extractor failed, {judge_failed} because the judge's "
                                   f"reply was unusable; limit {L['single_extractor_share']:.0%}; dev: 1 of 32)"))
    if scope >= L["scope_drops"] or (done and done[-1].get("scope_drops", 0) >= L["scope_drops_one_study"]):
        ex = next((r["scope_drop_examples"][0] for r in reversed(done) if r.get("scope_drop_examples")), "")
        pauses.append(("scope_drops", f"the judge dropped {scope} results with a scope or relevance reason "
                                      f"(limit {L['scope_drops_one_study']} in one study, {L['scope_drops']} in all; it may not drop for scope). e.g. \"{ex}\""))
    if drafts >= L["judge_drop_after_drafts"] and share(dropped, drafts) > L["judge_drop_share"]:
        pauses.append(("judge_drops", f"the judge dropped {dropped} of {drafts} drafts "
                                      f"(limit {L['judge_drop_share']:.0%}; dev: under 1%)"))
    if claims >= L["not_verified_after_claims"] and share(not_verified, claims) > L["not_verified_share"]:
        pauses.append(("verify", f"{not_verified} of {claims} claims not verified "
                                 f"(limit {L['not_verified_share']:.0%}; dev: 4-11%)"))
    if verifier_failures >= L["verifier_failures"]:
        pauses.append(("verify", f"{verifier_failures} verifier calls failed (limit {L['verifier_failures']})"))
    streak = 0
    for r in reversed(done):
        if r["state"] == "extracted" and r.get("claims", 0) == 0:
            streak += 1
        else:
            break
    if streak >= L["zero_claim_streak"]:
        pauses.append(("zero_claims", f"the last {streak} extracted studies gave no claim"))
    if chunks >= L["usd_per_chunk_after_chunks"] and per_chunk > L["usd_per_chunk"]:
        pauses.append(("cost_rate", f"${per_chunk:.2f} a chunk over {chunks} chunks "
                                    f"(limit ${L['usd_per_chunk']:.2f}; dev: $0.29-0.37)"))
    if projected is not None and chunks >= L["projection_after_chunks"] and projected > L["projected_total_usd"]:
        pauses.append(("projection", f"${spent:.2f} spent, {left} chunks left at ${per_chunk:.2f} "
                                     f"projects to ${projected:.2f} (limit ${L['projected_total_usd']:.0f})"))

    for r in done:
        sid = r["study_id"]
        if r["state"] == "failed":
            flags.append((sid, f"failed: {str(r.get('error'))[:120]}"))
            continue
        if r.get("chunks_failed"):
            flags.append((sid, f"{r['chunks_failed']} of {r['chunks']} chunks failed"))
        if r.get("claims", 0) == 0:
            flags.append((sid, f"no claim ({r.get('drafts', 0)} drafts)"))
        if r.get("claims", 0) >= 10 and share(r.get("not_verified", 0), r["claims"]) > L["flag_study_not_verified_share"]:
            flags.append((sid, f"{r['not_verified']} of {r['claims']} claims not verified"))
        if r.get("judge_drafts", 0) >= 20 and share(r.get("judge_dropped", 0), r["judge_drafts"]) > L["flag_study_drop_share"]:
            flags.append((sid, f"judge dropped {r['judge_dropped']} of {r['judge_drafts']} drafts"))
        if r.get("trace_usd", 0) > L["flag_study_usd"]:
            flags.append((sid, f"cost ${r['trace_usd']:.2f}"))
        if r.get("newly_acquired"):
            flags.append((sid, f"full text newly found online ({r.get('source')})"))
        if r.get("verifier_failures"):
            flags.append((sid, f"{r['verifier_failures']} verifier failures"))
        if r.get("judge_failed"):
            flags.append((sid, f"judge reply unusable on {r['judge_failed']} of {r.get('chunks', 0)} chunks "
                               f"(extractor A's drafts kept unjudged)"))
    return pauses, flags, totals


# ---------------------------------------------------------------- dev papers as a canary

def canary(store, pmid, out_dir, limits):
    """Score one finished dev paper against its gold sheet. Returns (ok, sentence)."""
    paper, reference = DEV_REFERENCE[pmid]
    sets = read_json(HERE / "gold_sets.json")
    entry = [p for p in sets["sets"]["dev"]["papers"] if p["pmid"] == pmid]
    one = {"sets": {"dev": {"locked": False, "papers": entry}}}
    out = Path(out_dir) / paper
    out.mkdir(parents=True, exist_ok=True)
    write_json(out / "sets_one_paper.json", one)
    cmd = [str(PY), "-I", str(HERE / "gold_match_strict.py"), "--store", str(store), "--set", "dev",
           "--sets", str(out / "sets_one_paper.json"), "--out", str(out), "--claims", "verified",
           "--src", str(REPO / "src")]
    done = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    summary = read_json(out / "strict_summary.json")
    if done.returncode != 0 or not summary:
        return None, f"{paper}: could not be scored ({(done.stderr or done.stdout)[-200:].strip()})"
    row = next((p for p in summary["papers"] if p.get("reference")), summary["papers"][0])
    rule = row["rules"].get("numbers are in the extractor's text") or row["rules"]["all gold estimates"]
    tp, gold, pipe = rule["tp"], rule["gold"], rule["pipeline"]
    floor = limits["canary_share_of_reference"] * reference
    text = (f"{paper}: {tp} of {gold} gold estimates found (strict, verified claims; best dev result "
            f"{reference}, pause under {floor:.1f}); {pipe} pipeline claims")
    return tp >= floor, text


# ---------------------------------------------------------------- talking to the outside

def key_usage(config):
    key = (read_json(config) or {}).get("openrouter_api_key")
    if not key:
        return None
    try:
        req = urllib.request.Request("https://openrouter.ai/api/v1/key",
                                     headers={"Authorization": "Bearer " + key})
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = json.load(resp)["data"]
        return {"usage": float(data["usage"]), "remaining": data.get("limit_remaining")}
    except Exception:  # noqa: BLE001  (no network: the caller falls back to the calls on record)
        return None


def pipeline(*args):
    return [str(PY), "-c", "import sys; from living_evidence.tools.schema.cli import main; sys.exit(main())",
            *args]


def child_env():
    env = dict(os.environ)
    env["PYTHONPATH"] = str(REPO / "src")
    env["PYTHONWARNINGS"] = "ignore"
    return env


def _default_sigint():
    signal.signal(signal.SIGINT, signal.SIG_DFL)


def git(*args):
    return subprocess.run(["git", "-C", str(REPO), *args], capture_output=True, text=True).stdout.strip()


class Watch:
    def __init__(self, run, limits, acked):
        self.run, self.store, self.config = Path(run), Path(run) / "store", Path(run) / "config.json"
        self.dir = self.run / "watch"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.limits, self.acked = limits, set(acked)
        self.info = read_json(self.dir / "run_info.json", {}) or {}
        self.rows = {}
        for line in (self.dir / "progress.jsonl").read_text(encoding="utf-8").splitlines() \
                if (self.dir / "progress.jsonl").exists() else []:
            try:
                row = json.loads(line)
                self.rows[row["study_id"]] = row
            except ValueError:
                pass
        self.order = sorted(p.stem for p in (self.store / "studies").glob("s_*.json"))
        self.canary_notes = self.info.get("canary", {})

    def log(self, text):
        line = f"{now()}  {text}"
        print(line, flush=True)
        with open(self.dir / "watch.log", "a", encoding="utf-8") as fh:
            fh.write(line + "\n")

    def spent(self):
        """Dollars this run has cost so far: the key's usage since the run began."""
        start = self.info.get("key_usage_at_start")
        usage = key_usage(self.config)
        if start is None or usage is None:
            return None
        return max(usage["usage"] - start, 0.0)

    def ordered_rows(self):
        """Rows in the order the studies were last finished. In a first pass that is the store's
        order; in a pass after `redo` every study already has a row, and "the last study" of a rule
        must still be the one just done."""
        rows = [self.rows[s] for s in self.order if s in self.rows]
        return sorted(rows, key=lambda r: r.get("finished") or "")

    def save_row(self, row):
        self.rows[row["study_id"]] = row
        with open(self.dir / "progress.jsonl", "a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")

    def status(self, state, **extra):
        pauses, flags, totals = evaluate(self.ordered_rows(), self.limits, self.spent_cache,
                                         self.info.get("chunks_total"))
        started = self.info.get("extract_started_epoch")
        eta = None
        if started and totals["chunks_done"] and totals["chunks_total"]:
            worked = self.info.get("extract_seconds_before", 0) + (time.time() - started)
            eta = round(worked / totals["chunks_done"] * max(totals["chunks_total"] - totals["chunks_done"], 0) / 3600, 1)
        write_json(self.dir / "status.json", {
            "state": state, "updated": now(), "commit": self.info.get("commit"),
            "position": extra.pop("position", None), "hours_left_estimate": eta,
            "totals": totals, "canary": self.canary_notes,
            "flags": [f"{sid}: {text}" for sid, text in flags], **extra})
        return pauses, flags, totals

    spent_cache = None


# ---------------------------------------------------------------- commands

def preflight(w, paid):
    problems = []
    head = git("rev-parse", "HEAD")
    if not head.startswith(EXPECTED_COMMIT):
        problems.append(f"pipeline commit is {head[:7]}, expected {EXPECTED_COMMIT}")
    if git("status", "--short"):
        problems.append("uncommitted changes in the pipeline worktree")
    cfg = read_json(w.config) or {}
    if not (cfg.get("extract") or {}).get("numeric_claims_only"):
        problems.append("config: extract.numeric_claims_only is not on")
    if not cfg.get("openrouter_api_key"):
        problems.append("config: no OpenRouter key")
    dry = subprocess.run(pipeline("extract", "--store", str(w.store), "--config", str(w.config),
                                  "--reextract-outdated", "--dry-run"),
                         capture_output=True, text=True, env=child_env())
    plan = None
    try:
        plan = json.loads(dry.stdout)
    except ValueError:
        problems.append(f"extract dry run failed: {(dry.stderr or dry.stdout)[-300:]}")
    if plan:
        write_json(w.dir / f"extract_dry_run_{time.strftime('%Y%m%dT%H%M%S')}.json", plan)
        for role, model in EXPECTED_MODELS.items():
            if (plan.get("models") or {}).get(role) != model:
                problems.append(f"model for {role} is {(plan.get('models') or {}).get(role)}, expected {model}")
        if plan.get("judge_mode") != "decisions" or not plan.get("study_context"):
            problems.append("judge mode / study card are not the tested settings")
    usage = key_usage(w.config)
    if usage is None:
        problems.append("could not read the key's usage from OpenRouter")
    spent = 0.0
    if usage and w.info.get("key_usage_at_start") is not None:
        spent = max(usage["usage"] - w.info["key_usage_at_start"], 0.0)
    if usage and usage.get("remaining") is not None:
        need = w.limits["total_cap_usd"] - spent
        if paid and usage["remaining"] < need:
            problems.append(f"key has ${usage['remaining']:.2f} left under its limit, the cap needs ${need:.2f}")
    return problems, plan, usage, head, spent


def cmd_check(a, w):
    problems, plan, usage, head, spent = preflight(w, paid=False)
    print(f"pipeline commit {head[:7]} ({git('branch', '--show-current')})")
    if plan:
        n = len(plan.get("would_extract") or [])
        print(f"extract would take {n} studies, {plan.get('chunks_to_send')} chunks "
              f"({plan.get('up_to_date')} up to date, {plan.get('no_local_fulltext')} without full text on disk)")
        print(f"  tool estimate ${plan['estimated_cost_usd']['expected']} expected, "
              f"${plan['estimated_cost_usd']['high']} high")
    if usage:
        print(f"key: ${usage['usage']:.2f} used, ${usage['remaining']:.2f} left under its limit; "
              f"this run so far ${spent:.2f}")
    print("limits:", json.dumps(w.limits))
    print("NOT READY:\n  " + "\n  ".join(problems) if problems else "ready")
    return 1 if problems else 0


def stop_child(proc, w, why):
    w.log(f"stopping the pipeline: {why}")
    for sig, wait in ((signal.SIGINT, 120), (signal.SIGTERM, 30), (signal.SIGKILL, 10)):
        try:
            proc.send_signal(sig)
        except ProcessLookupError:
            return
        try:
            proc.wait(timeout=wait)
            return
        except subprocess.TimeoutExpired:
            continue


def pause(w, rule, text, position=None):
    w.status("paused", paused_by=rule, reason=text, position=position)
    (w.run / "PAUSED.txt").write_text(
        f"{now()}\nrule: {rule}\n{text}\n\nresume:           python3 {HERE / 'frozen_run.py'} go\n"
        f"resume, rule off: python3 {HERE / 'frozen_run.py'} go --ack {rule}\n", encoding="utf-8")
    w.log(f"PAUSED by rule '{rule}': {text}")
    return 4


def run_figures(w):
    if (w.dir / "figures_done.json").exists():
        return None
    w.log("read-figures: start")
    out = w.run / "read_figures_result.json"
    with open(out, "w") as so, open(w.dir / "read_figures.log", "a") as se:
        code = subprocess.run(pipeline("read-figures", "--store", str(w.store), "--config", str(w.config),
                                       "--max-cost", str(w.limits["figures_cap_usd"])),
                              stdout=so, stderr=se, env=child_env()).returncode
    result = read_json(out, {}) or {}
    if code != 0:
        return pause(w, "figures", f"read-figures ended with exit code {code}: {json.dumps(result)[:300]}")
    made = int(result.get("readings_made") or 0) + int(result.get("readings_reused") or 0)
    bad = int(result.get("reader_failed") or 0) + int(result.get("image_not_found") or 0)
    w.log(f"read-figures: done, ${result.get('spent_usd')} | read {result.get('read')}, no printed numbers "
          f"{result.get('no_printed_numbers')}, diagrams {result.get('diagram')}, readers disagree "
          f"{result.get('readers_disagree')}, reader failed {result.get('reader_failed')}, image not found "
          f"{result.get('image_not_found')}, rows kept {result.get('rows_kept')}, disputed {result.get('rows_or_cells_disputed')}")
    if "figures" not in w.acked and made and share(bad, made + bad) > w.limits["figures_failed_share"]:
        return pause(w, "figures", f"{bad} images failed or were not found, {made} readings on record")
    write_json(w.dir / "figures_done.json", {"finished": now(), **{k: v for k, v in result.items() if k != "studies"}})
    return None


def cmd_go(a, w):
    problems, plan, usage, head, spent = preflight(w, paid=True)
    if problems:
        print("NOT READY:\n  " + "\n  ".join(problems))
        return 2
    if "key_usage_at_start" not in w.info:
        w.info.update(commit=head, branch=git("branch", "--show-current"), started=now(),
                      key_usage_at_start=usage["usage"], limits_at_start=dict(w.limits))
        write_json(w.dir / "run_info.json", w.info)
    (w.run / "PAUSED.txt").unlink(missing_ok=True)
    (w.dir / "supervisor.pid").write_text(str(os.getpid()))
    w.log(f"go: commit {head[:7]}, spent so far ${spent:.2f}, acknowledged rules {sorted(w.acked) or 'none'}")

    code = run_figures(w)
    if code:
        return code

    # The plan after figure reading: figure text adds chunks.
    problems, plan, usage, head, spent = preflight(w, paid=True)
    if problems or not plan:
        print("NOT READY after read-figures:\n  " + "\n  ".join(problems))
        return 2
    done_chunks = sum(r.get("chunks", 0) for r in w.rows.values() if r.get("state") == "extracted")
    w.info["chunks_total"] = int(plan.get("chunks_to_send") or 0) + done_chunks
    w.info["extract_seconds_before"] = w.info.get("extract_seconds_before", 0)
    w.info["extract_started_epoch"] = time.time()
    write_json(w.dir / "run_info.json", w.info)
    cap = round(w.limits["total_cap_usd"] - spent, 2)
    w.log(f"extract: {len(plan.get('would_extract') or [])} studies, {plan.get('chunks_to_send')} chunks to send, "
          f"tool estimate ${plan['estimated_cost_usd']['expected']}-{plan['estimated_cost_usd']['high']}, "
          f"hard stop for this invocation ${cap}")
    if cap <= 1:
        return pause(w, "projection", f"${spent:.2f} spent, the cap of ${w.limits['total_cap_usd']} leaves nothing")

    return watched_extract(w, pipeline("extract", "--store", str(w.store), "--config", str(w.config),
                                       "--reextract-outdated", "--max-cost", str(cap)))


def watched_extract(w, command):
    """Run the extract command, read each study's records as it finishes, pause by the rules."""
    n = 1 + len(list(w.run.glob("extract_result_*.json")))
    launched = time.time()
    result_path = w.run / f"extract_result_{n}.json"
    proc = subprocess.Popen(command, stdout=open(result_path, "w"), stderr=subprocess.PIPE, text=True,
                            env=child_env(), preexec_fn=_default_sigint)
    state = {"current": None, "run_dir": None, "stalled": False, "manual": False,
             "last_progress": time.time(), "watch_errors": 0}
    (w.dir / "supervisor.pid").write_text(str(os.getpid()))

    def by_hand(_signum, _frame):
        state["manual"] = True
        try:
            proc.send_signal(signal.SIGINT)
        except ProcessLookupError:
            pass
    if threading.current_thread() is threading.main_thread():
        signal.signal(signal.SIGINT, by_hand)
        signal.signal(signal.SIGTERM, by_hand)

    def find_run_dir():
        runs = [p for p in (w.store / "_audit" / "runs").glob("extract-*") if p.stat().st_mtime >= launched - 5]
        return max(runs, key=lambda p: p.stat().st_mtime) if runs else None

    def last_activity():
        latest = state["last_progress"]
        places = []
        if state["run_dir"]:
            places.append(state["run_dir"] / "calls")
        if state["current"]:
            places.append(w.store / "_audit" / "chunk-checkpoints" / state["current"])
        for place in places:
            try:
                for root, _dirs, files in os.walk(place):
                    for name in files:
                        latest = max(latest, os.stat(os.path.join(root, name)).st_mtime)
            except OSError:
                pass
        return latest

    def stall_watch():
        while proc.poll() is None:
            time.sleep(60)
            if proc.poll() is None and time.time() - last_activity() > w.limits["stall_minutes"] * 60:
                state["stalled"] = True
                stop_child(proc, w, f"nothing written for {w.limits['stall_minutes']} minutes")
                return

    if "stall" not in w.acked:
        threading.Thread(target=stall_watch, daemon=True).start()

    def finish(sid, position):
        """One study is done: record it, score it if it is a dev paper, apply the rules."""
        state["run_dir"] = state["run_dir"] or find_run_dir()
        if state["run_dir"] is None:
            return None
        row = study_metrics(state["run_dir"], sid)
        earlier = w.rows.get(sid)
        if row["state"] in ("skipped", "no_fulltext") and earlier and earlier.get("state") == "extracted":
            return None                          # done in an earlier invocation
        row["finished"] = now()
        if w.info.get("compare_with") and row["state"] == "extracted":
            row["changes"] = compare_with_before(w.store, w.info["compare_with"], sid)
            if row["changes"] and sid in (w.info.get("expect_reextraction") or []):
                # new claims with new ids: "lost" and "gained" by id mean nothing here
                row["changes"] = {**row["changes"], "lost": [], "gained": 0, "reextracted": True,
                                  "verified_before": 0, "verified_now": 0}
        w.save_row(row)
        if row["state"] in ("skipped", "no_fulltext"):
            return None
        w.spent_cache = w.spent()
        note = ""
        if row["state"] == "extracted" and row.get("pmid") in DEV_REFERENCE:
            ok, note = canary(w.store, row["pmid"], w.dir / "canary", w.limits)
            w.canary_notes[DEV_REFERENCE[row["pmid"]][0]] = note
            w.info["canary"] = w.canary_notes
            write_json(w.dir / "run_info.json", w.info)
            w.log("dev paper " + note)
            if ok is False and "canary" not in w.acked:
                return ("canary", note)
        pauses, _flags, totals = w.status("running", position=position)
        w.log(f"{position} {sid} {row['state']}: {row.get('chunks', 0)} chunks ({row.get('chunks_failed', 0)} failed), "
              f"{row.get('claims', 0)} claims ({row.get('not_verified', 0)} not verified), judge dropped "
              f"{row.get('judge_dropped', 0)} | total ${totals['spent_usd']}, {totals['chunks_done']}/"
              f"{totals['chunks_total']} chunks, ${totals['usd_per_chunk']}/chunk, projected ${totals['projected_total_usd']}"
              + (f" | vs before: claims {row['changes']['claims_before']}->{row['changes']['claims_now']}, verified "
                 f"{row['changes']['verified_before']}->{row['changes']['verified_now']} "
                 f"(lost {len(row['changes']['lost'])}, gained {row['changes']['gained']})" if row.get("changes") else ""))
        changed = changes_pause(sid, row.get("changes"), w.limits,
                                reextracted=sid in (w.info.get("expect_reextraction") or []))
        if changed and "changes" not in w.acked:
            return ("changes", changed)
        for rule, text in pauses:
            if rule not in w.acked:
                return (rule, text)
        return None

    tripped = None
    position = None
    with open(w.dir / f"extract_{n}.log", "a", encoding="utf-8") as log:
        for line in proc.stderr:
            log.write(line)
            log.flush()
            hit = PROGRESS.match(line)
            if not hit:
                continue
            state["last_progress"] = time.time()
            previous, previous_position = state["current"], position
            state["current"], position = hit.group(3), f"{hit.group(1)}/{hit.group(2)}"
            if previous and not tripped and not state["manual"]:
                try:
                    tripped = finish(previous, previous_position)
                except Exception as exc:  # noqa: BLE001  (a fault in the watching must not end a sound run)
                    state["watch_errors"] += 1
                    w.log(f"watch error on {previous}: {type(exc).__name__}: {exc}")
                    if state["watch_errors"] >= 3:
                        tripped = ("watch", f"the watching itself failed 3 times, last: {type(exc).__name__}: {exc}")
                if tripped:
                    stop_child(proc, w, tripped[1])
    code = proc.wait()
    w.info["extract_seconds_before"] = w.info.get("extract_seconds_before", 0) + (time.time() - launched)
    w.info.pop("extract_started_epoch", None)
    write_json(w.dir / "run_info.json", w.info)
    w.spent_cache = w.spent()
    if tripped:
        return pause(w, tripped[0], tripped[1], position)
    if state["manual"]:
        return pause(w, "manual", "stopped by hand", position)
    if state["stalled"]:
        return pause(w, "stall", f"nothing was written for {w.limits['stall_minutes']} minutes "
                                 f"while on {state['current']}", position)
    if code == 0 and state["current"]:
        try:
            tripped = finish(state["current"], position)   # the last study
        except Exception as exc:  # noqa: BLE001
            w.log(f"watch error on {state['current']}: {type(exc).__name__}: {exc}")
    result = read_json(result_path, {}) or {}
    if code == 3:
        return pause(w, "projection", f"the pipeline's own cost cap stopped the run: {json.dumps(result)[:300]}", position)
    if code != 0:
        tail = (w.dir / f"extract_{n}.log").read_text(encoding="utf-8")[-600:]
        return pause(w, "api", f"the pipeline ended with exit code {code}: {tail}", position)
    _pauses, flags, totals = w.status("finished", position=position, result={
        k: result.get(k) for k in ("studies_extracted", "studies_partially_extracted", "claims", "chunks_planned",
                                   "chunks_successful", "chunks_failed", "verification_status_counts",
                                   "extractor_unreachable", "skipped", "spent_usd", "store_integrity_errors")},
        needs_fulltext=len(result.get("needs_fulltext") or []), last_rule=tripped)
    w.log(f"FINISHED: {json.dumps(totals)}; {len(flags)} flags; "
          + (f"note: {tripped[1]}" if tripped else "no rule tripped on the last study"))
    return 0


def cmd_status(a, w):
    status = read_json(w.dir / "status.json")
    if not status:
        print("no run yet")
        return 0
    print(json.dumps(status, indent=1, ensure_ascii=False))
    if (w.run / "PAUSED.txt").exists():
        print((w.run / "PAUSED.txt").read_text(encoding="utf-8"))
    return 0


def cmd_replay(a, w):
    """Apply the rules to a finished run, study by study, as `go` would have."""
    store = Path(a.store)
    runs = sorted((store / "_audit" / "runs").glob("extract-*"))
    run_dir = Path(a.run_dir) if a.run_dir else runs[-1]
    order = sorted(p.stem for p in (store / "studies").glob("s_*.json"))
    rows, first = [], None
    for sid in order:
        row = study_metrics(run_dir, sid)
        if row["state"] in ("skipped", "no_fulltext"):
            continue
        rows.append(row)
        pauses, _flags, totals = evaluate(rows, w.limits, None, a.chunks_total)
        notes = []
        if a.canary and row.get("pmid") in DEV_REFERENCE:
            ok, note = canary(store, row["pmid"], Path(a.out) / "canary", w.limits)
            notes.append(("canary" if ok is False else "canary ok", note))
        tripped = [p for p in pauses if p[0] not in w.acked] + [x for x in notes if x[0] == "canary"]
        print(f"{sid} pmid {row.get('pmid')}: {row.get('chunks')} chunks, {row.get('claims')} claims, "
              f"not verified {row.get('not_verified')}, judge dropped {row.get('judge_dropped')} "
              f"(scope {row.get('scope_drops')}), single extractor {row.get('single_extractor')}, "
              f"${row.get('trace_usd')}")
        for rule, text in tripped + [x for x in notes if x[0] != "canary"]:
            print(f"    [{rule}] {text}")
        if tripped and first is None:
            first = (sid, tripped[0][0])
    pauses, flags, totals = evaluate(rows, w.limits, None, a.chunks_total)
    print("totals:", json.dumps(totals))
    print("flags:", flags)
    print("first pause:", first)
    return 0


REDO_MARK = "redo-"


def cmd_redo(a, w):
    """Mark finished studies to be done again on the next `go`: their recorded recipe is
    made to differ, so the pipeline extracts them again. Chunks whose results are saved
    are not sent to the models again; the study's claims are rebuilt and verified again.
    Only while no run is going (the pipeline writes these files)."""
    pid = (w.dir / "supervisor.pid").read_text().strip() if (w.dir / "supervisor.pid").exists() else ""
    if pid.isdigit():
        try:
            os.kill(int(pid), 0)
            print(f"a run is going (pid {pid}); stop it first")
            return 2
        except OSError:
            pass
    if a.all:
        a.studies = [s for s in w.order
                     if ((read_json(w.store / "studies" / f"{s}.json") or {}).get("extraction_coverage") or {})
                     .get("extraction_signature")]
    if not a.studies or not a.reason:
        print("redo needs --reason and at least one study id (or --all)")
        return 2
    if a.compare_with:
        copy = Path(a.compare_with).expanduser().resolve()
        if not (copy / "studies").is_dir() or not (copy / "claims").is_dir():
            print(f"{copy} is not a copy of the store (no studies/ and claims/)")
            return 2
        w.info["compare_with"] = str(copy)
        write_json(w.dir / "run_info.json", w.info)
    marked = []
    for sid in a.studies:
        path = w.store / "studies" / f"{sid}.json"
        study = read_json(path)
        coverage = (study or {}).get("extraction_coverage") or {}
        signature = coverage.get("extraction_signature")
        if not signature:
            print(f"{sid}: not extracted, nothing to mark")
            continue
        if str(signature).startswith(REDO_MARK):
            print(f"{sid}: already marked")
            continue
        aside = w.dir / "redo" / sid
        aside.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, aside / f"{sid}.study_before_redo_{time.strftime('%Y%m%dT%H%M%S')}.json")
        coverage["extraction_signature"] = f"{REDO_MARK}{time.strftime('%Y%m%d')}:{signature}"
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(study, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, path)
        marked.append(sid)
    if marked:
        w.log(f"redo: {len(marked)} studies marked to be done again ({a.reason}): "
              + (' '.join(marked) if len(marked) <= 12 else f"{marked[0]} ... {marked[-1]}")
              + (f"; each is compared with {w.info['compare_with']}" if w.info.get("compare_with") else ""))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=("check", "go", "status", "replay", "redo"))
    ap.add_argument("studies", nargs="*", help="redo: study ids")
    ap.add_argument("--reason", help="redo: why, for the log")
    ap.add_argument("--all", action="store_true", help="redo: every extracted study")
    ap.add_argument("--compare-with", help="redo: a copy of the store taken now; each study done again is "
                                           "compared with it and the run pauses when its claims changed")
    ap.add_argument("--run", default=str(RUN), help="run folder holding store/ and config.json")
    ap.add_argument("--ack", default="", help="pause rules switched off for this invocation, comma separated")
    ap.add_argument("--set", action="append", default=[], metavar="NAME=VALUE", help="change a limit")
    ap.add_argument("--store", help="replay: the store of a finished run")
    ap.add_argument("--run-dir", help="replay: the run folder under _audit/runs (default: the latest)")
    ap.add_argument("--chunks-total", type=int, help="replay: chunks planned, for the projection rule")
    ap.add_argument("--canary", action="store_true", help="replay: also score the dev papers")
    ap.add_argument("--out", default=str(RUN / "watch" / "replay"), help="replay: where canary output goes")
    a = ap.parse_args(argv)
    limits = dict(LIMITS)
    for item in a.set:
        name, _, value = item.partition("=")
        if name not in limits:
            ap.error(f"unknown limit {name!r}; known: {', '.join(limits)}")
        limits[name] = float(value)
    acked = [x for x in a.ack.split(",") if x]
    if a.command == "replay":
        if not a.store:
            ap.error("replay needs --store")

        class Bare:
            pass
        w = Bare()
        w.limits, w.acked = limits, set(acked)
        return cmd_replay(a, w)
    w = Watch(a.run, limits, acked)
    return {"check": cmd_check, "go": cmd_go, "status": cmd_status, "redo": cmd_redo}[a.command](a, w)


if __name__ == "__main__":
    sys.exit(main())
