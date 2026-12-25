#!/usr/bin/env python3
"""Are a store's claim numbers printed in the paper? Free: no model call, reads only.

For every claim of the latest extract run (or --run-dir) with a confidence interval, look
for the interval in the text the extractor read (paper text plus figure readings): the
lower bound followed within 30 characters by the upper bound, allowing trailing zeros
("0.9" printed as "0.90"). Reported by verification status.

Why: on 2026-12-19 extractor A wrote 32 subgroup hazard ratios for W2-03 from two figure
captions that print no numbers (the same call repeated gave none). The verifier rejected
30; 2 were stored as verified. A verified claim whose interval is not printed is either
such an invented number or a format this check does not know, so each one is listed.

  python -I printed_numbers_audit.py --store STORE [--run-dir DIR] [--src REPO/src] [--out FILE.csv]
"""
import argparse, collections, csv, glob, json, os, re, sys
from pathlib import Path


def forms(n, scale=1, suffix=""):
    """How a paper may print a number: trailing zeros ("0.9" as "0.90"), no leading zero
    (".63"), or as a percentage ("-3.2%" for -0.032). The sign is left out."""
    x = abs(float(n)) * scale
    raw = f"{x:.6f}".rstrip("0").rstrip(".") or "0"
    dec = len(raw.split(".")[1]) if "." in raw else 0
    out = {raw} | {f"{x:.{k}f}" for k in range(dec, 4)}
    out |= {f[1:] for f in out if f.startswith("0.")}
    return sorted((f + suffix for f in out), key=len, reverse=True)


def pattern(n, scale, suffix):
    return re.compile(r"(?<![\d.])(?:" + "|".join(re.escape(f) for f in forms(n, scale, suffix)) + r")(?!\d)")


def clean(text):
    return text.replace("·", ".")


def interval_printed(text, lo, hi, reach=30):
    """The lower bound followed within `reach` characters by the upper bound, as given or
    as percentages (the first run of this check missed ".63 (.58-.68)" and "-3.2% (-3.7%, -2.7%)")."""
    for scale, suffix in ((1, ""), (100, "%"), (100, "")):
        low, high = pattern(lo, scale, suffix), pattern(hi, scale, suffix)
        for m in low.finditer(text):
            upper = high.search(text, m.end())
            if upper is not None and upper.start() <= m.end() + reach:
                return True
    return False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--store", required=True)
    ap.add_argument("--run-dir")
    ap.add_argument("--src", default=str(Path.home() / "living-evidence-work" / "extraction-v2" / "src"))
    ap.add_argument("--out")
    a = ap.parse_args()
    sys.path.insert(0, a.src)
    from living_evidence.tools.pipeline.extract_run import local_fulltext
    from living_evidence.tools.schema.mdio import read_node
    store = Path(a.store)
    run_dirs = [a.run_dir] if a.run_dir else sorted(glob.glob(str(store / "_audit" / "runs" / "extract-*")))
    seen, rows, total = set(), [], collections.Counter()
    for run_dir in reversed(run_dirs):                      # the latest record of a study wins
        for path in sorted(glob.glob(os.path.join(run_dir, "calls", "extractor-*.json"))):
            rec = json.load(open(path))
            sid = rec["study_id"]
            if sid in seen or not rec.get("final_node_links"):
                continue
            seen.add(sid)
            text = clean(local_fulltext(store / "fulltext", sid, study=read_node(store / "studies" / f"{sid}.json")) or "")
            for link in rec["final_node_links"]:
                cid = Path(link).stem
                claim_path = store / "claims" / f"{cid}.json"
                if not claim_path.exists():
                    continue
                claim = json.load(open(claim_path))
                f = claim.get("finding") or {}
                ci = f.get("ci") or []
                # the claim file is the store's record; a claim verified again later
                # (reverify_claims.py) has its newer verdict there, not in this run's folder
                status = (claim.get("extraction_check") or {}).get("status") or "no verifier record"
                if len(ci) != 2 or ci[0] is None or ci[1] is None:
                    kind = "no interval"
                else:
                    kind = "interval printed" if interval_printed(text, ci[0], ci[1]) else "interval NOT printed"
                total[(status, kind)] += 1
                if kind == "interval NOT printed":
                    rows.append({"study_id": sid, "claim_id": cid, "verification": status, "effect": f.get("effect"),
                                 "value": f.get("value"), "ci_low": ci[0], "ci_high": ci[1],
                                 "outcome": (claim.get("outcome") or {}).get("label"),
                                 "analysis_population": (claim.get("estimate_attributes") or {}).get("analysis_population"),
                                 "quote": str(f.get("quote"))[:200]})
    print(f"{len(seen)} studies")
    for (status, kind), n in sorted(total.items()):
        print(f"  {status:22} {kind:22} {n}")
    bad = [r for r in rows if r["verification"] == "verified"]
    print(f"verified claims whose interval is not printed: {len(bad)}")
    for r in bad[:40]:
        print(f"  {r['study_id']} {r['claim_id']} {r['effect']} {r['value']} ({r['ci_low']}, {r['ci_high']}) | {r['analysis_population']} | {r['quote'][:80]}")
    if a.out and rows:
        with open(a.out, "w", newline="", encoding="utf-8-sig") as fh:
            w = csv.DictWriter(fh, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
    return 0


if __name__ == "__main__":
    sys.exit(main())
