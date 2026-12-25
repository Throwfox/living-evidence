"""Per-paper recall and the share of papers that reach a threshold (plan amendment 2).

usage: python3 -I paper_level_recall.py <strict folder> [<strict folder> ...] [--set test] [--out file.csv]

Reads strict_gold_estimates.csv written by gold_match_strict.py. For each paper and its
reference reader: recall (strict) under S1-D2 (all estimates whose numbers are in the text
the pipeline read; supplements out) and S2-D2 (main analyses only, same denominator). Then
how many papers reach 80%, 90% and 100%, with the full list, so that no single cut-off
carries the result. Papers with no estimate in a cell are left out of that cell.
"""
import argparse
import csv
import json
import os
from pathlib import Path

HERE = Path(os.path.dirname(os.path.abspath(__file__)))
THRESHOLDS = (0.80, 0.90, 1.00)
TRUE = ("True", "1", "true")


def cells(row):
    in_text = row["in_text"] in ("prose", "table", "present")
    main = row["is_sensitivity"] not in TRUE and row["is_subgroup"] not in TRUE
    return {"S1-D2": in_text, "S2-D2": in_text and main}


def per_paper(folder, reference):
    out = {}
    with open(Path(folder) / "strict_gold_estimates.csv", encoding="utf-8-sig") as fh:
        for r in csv.DictReader(fh):
            if (r["paper"], r["reader"]) not in reference:
                continue
            for cell, inside in cells(r).items():
                if inside:
                    k = out.setdefault((r["paper"], cell), [0, 0])
                    k[0] += r["status"] == "strict"
                    k[1] += 1
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("folders", nargs="+")
    ap.add_argument("--set", default="test")
    ap.add_argument("--out")
    a = ap.parse_args(argv)
    sets = json.loads((HERE / "gold_sets.json").read_text(encoding="utf-8"))["sets"][a.set]
    reference = {(p["paper"], r["reader"]) for p in sets["papers"] for r in p["gold"] if r.get("reference")}
    rows = []
    for folder in a.folders:
        res = per_paper(folder, reference)
        name = Path(folder).name
        for cell in ("S1-D2", "S2-D2"):
            papers = sorted((p, v) for (p, c), v in res.items() if c == cell and v[1])
            print(f"\n{name} | {cell} | {len(papers)} papers")
            print("  " + "  ".join(f"{p} {k}/{n} ({k / n:.0%})" for p, (k, n) in papers))
            for t in THRESHOLDS:
                hit = sum(1 for _, (k, n) in papers if k / n >= t - 1e-9)
                print(f"  recall >= {t:.0%}: {hit} of {len(papers)} papers")
            for p, (k, n) in papers:
                rows.append({"run": name, "cell": cell, "paper": p, "found": k, "n": n, "recall": round(k / n, 4)})
    if a.out:
        with open(a.out, "w", newline="", encoding="utf-8-sig") as fh:
            w = csv.DictWriter(fh, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
