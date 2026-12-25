"""Pull every run number the manuscript quotes from the frozen store into numbers.json."""
import collections
import glob
import json
import os
import statistics as st
import sys

# FROZEN_STORE: the frozen store, e.g. a store made by importing the extract v7 bundle.
STORE = os.path.expanduser(os.environ.get("FROZEN_STORE", "~/living-evidence-work/frozen-run-20261218/store"))
RUN = os.path.dirname(STORE)
_HERE = os.path.dirname(os.path.abspath(__file__))
OUT = sys.argv[1] if len(sys.argv) > 1 else "numbers.json"

studies = {os.path.basename(f)[:-5]: json.load(open(f)) for f in glob.glob(STORE + "/studies/*.json")}
claims = [json.load(open(f)) for f in glob.glob(STORE + "/claims/*.json")]
by_study = collections.Counter(c["study_id"] for c in claims)
ex = set(by_study)
n = sorted(by_study.values())


def quartiles(v):
    q = st.quantiles(v, n=4, method="inclusive")
    return q[0], q[1], q[2]


def measure(e):
    e = " " + (e or "").lower().replace("-", " ") + " "
    if "hazard" in e or " hr " in e or "ahr" in e or "shr" in e:
        return "HR"
    if "odds" in e or " or " in e or "aor" in e or " ror " in e:
        return "OR"
    if "rate ratio" in e or "irr" in e:
        return "IRR"
    if "risk ratio" in e or "relative risk" in e or " rr " in e or "arr" in e:
        return "RR"
    if "difference" in e or " rd " in e:
        return "difference"
    return "other"


status = collections.Counter(c["extraction_check"]["status"] for c in claims)
fmt = {}
ver_cost = collections.Counter()
ver_latency = 0.0
ver_calls = 0
judged = 0
for c in claims:
    fmt[c["study_id"]] = os.path.splitext(c["extraction_check"]["input_reference"]["path"])[1]
    tr = c["extraction_check"].get("call_trace", [])
    if any((t.get("component") or "") == "judge" for t in tr):
        judged += 1
    for t in tr:
        u = t.get("usage") or {}
        ver_cost[t.get("component") or t.get("role")] += u.get("cost", 0) or 0
        ver_latency += t.get("latency_ms") or 0
        if (t.get("component") or "") in ("verifier_a", "verifier_b", "judge"):
            ver_calls += 1

# extraction calls
root = STORE + "/_audit/chunk-checkpoints"
ext_cost = collections.Counter()
ext_latency = collections.Counter()
ext_calls = collections.Counter()
per_study = collections.Counter()
chunks = 0
for sid in os.listdir(root):
    if not sid.startswith("s_"):
        continue
    for fn in os.listdir(os.path.join(root, sid)):
        j = json.load(open(os.path.join(root, sid, fn)))
        if fn == "_study_context.json":
            tr = j.get("trace") or {}
            for t in tr if isinstance(tr, list) else [tr]:
                u = t.get("usage") or {}
                ext_cost["card"] += u.get("cost", 0) or 0
                ext_calls["card"] += 1
                ext_latency["card"] += t.get("latency_ms", 0) or 0
                per_study[sid] += u.get("cost", 0) or 0
            continue
        chunks += 1
        for t in j.get("call_trace", []):
            ext_calls[t.get("role")] += 1
            for h in t.get("attempt_history") or [t]:
                u = h.get("usage") or {}
                ext_cost[t.get("role")] += u.get("cost", 0) or 0
                ext_latency[t.get("role")] += h.get("latency_ms", 0) or 0
                per_study[sid] += u.get("cost", 0) or 0
for c in claims:
    for t in c["extraction_check"].get("call_trace", []):
        per_study[c["study_id"]] += (t.get("usage") or {}).get("cost", 0) or 0

_fig = RUN + "/read_figures_result.json"
if not os.path.exists(_fig):  # an imported store has no run folder: use the copy in run-record/
    _fig = os.path.join(_HERE, "..", "run-record", "read_figures_result.json")
fig = json.load(open(_fig))
ledger = json.load(open(STORE + "/state.json")).get("spend_usd", {})
if "read-figures" not in ledger:  # an imported store starts a new spend ledger: use the source store's copy
    ledger = json.load(open(os.path.join(_HERE, "..", "run-record", "spend_usd_source_store.json")))
fig_cost = ledger.get("read-figures", fig.get("spent_usd", 0))
fig_images = sum(fig.get(k, 0) for k in ("read", "no_printed_numbers", "diagram", "readers_disagree"))
ps = sorted(per_study.values())
q1, q2, q3 = quartiles(n)
c1, c2, c3 = quartiles(ps)
years = collections.Counter(str(studies[s].get("year")) for s in ex)
design = collections.Counter(str(studies[s].get("study_design")) for s in ex)
rel = collections.Counter(c["relevance"]["disposition"] for c in claims)
meas = collections.Counter(measure(c["finding"].get("effect")) for c in claims)

out = {
    "studies_in_store": len(studies),
    "studies_extracted": len(ex),
    "studies_no_fulltext": len(studies) - len(ex),
    "format": dict(collections.Counter(fmt.values())),
    "design_extracted": dict(design),
    "years_extracted": dict(sorted(years.items())),
    "published_2024_2026": sum(v for k, v in years.items() if k in ("2024", "2025", "2026")),
    "findings": len(claims),
    "findings_per_study": {"median": q2, "q1": q1, "q3": q3, "min": n[0], "max": n[-1]},
    "with_ci": sum(1 for c in claims if c["finding"].get("ci")),
    "measure": dict(meas),
    "relevance": dict(rel),
    "status": dict(status),
    "verified_share": round(100 * status["verified"] / len(claims), 1),
    "checkers_disagreed": judged,
    "chunks": chunks,
    "fig_images_read": fig.get("read"),
    "fig_images_all": fig_images,
    "fig_rows_kept": fig.get("rows_kept"),
    "fig_studies_with_text": fig.get("studies_with_text_added"),
    "fig_studies_read": fig.get("studies_read"),
    "fig_disputed": fig.get("rows_or_cells_disputed"),
    "cost": {
        "figures": round(fig_cost, 2),
        "card": round(ext_cost["card"], 2),
        "extractors": round(ext_cost["extractor_a"] + ext_cost["extractor_b"], 2),
        "adjudicator": round(ext_cost["judge"], 2),
        "source_check": round(sum(ver_cost.values()), 2),
    },
    "calls": {"card": ext_calls["card"], "extractors": ext_calls["extractor_a"] + ext_calls["extractor_b"], "adjudicator": ext_calls["judge"], "source_check": ver_calls, "figure_readings": fig.get("readings_made", 0) + fig.get("readings_reused", 0)},
    "hours_by_role": {"card": round(ext_latency["card"] / 3.6e6, 2), "extractors": round((ext_latency["extractor_a"] + ext_latency["extractor_b"]) / 3.6e6, 2), "adjudicator": round(ext_latency["judge"] / 3.6e6, 2)},
    "hours": {
        "extraction": round(sum(ext_latency.values()) / 3.6e6, 2),
        "source_check": round(ver_latency / 3.6e6, 2),
    },
    "cost_per_study": {"median": round(c2, 2), "q1": round(c1, 2), "q3": round(c3, 2), "min": round(ps[0], 2), "max": round(ps[-1], 2)},
}
out["cost"]["total"] = round(sum(out["cost"].values()), 2)
out["cost"]["per_paper"] = round(out["cost"]["total"] / len(ex), 2)
out["cost"]["per_finding"] = round(out["cost"]["total"] / len(claims), 3)
out["hours"]["total"] = round(out["hours"]["extraction"] + out["hours"]["source_check"], 1)
out["minutes_per_paper"] = round(60 * (out["hours"]["extraction"] + out["hours"]["source_check"]) / len(ex), 1)
json.dump(out, open(OUT, "w"), indent=1)
print(json.dumps(out, indent=1))
