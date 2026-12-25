"""Week 1: the pipeline as a fifth reader (scoring plan, section 2).

usage: python3 -I w1_fifth_reader.py --store <frozen store> --src <repo>/src --out <dir> --unblind-test
       [--set test] [--claims verified|all|curated]

Week 1 papers have four independent readers and no reference sheet. Each reader in
turn is the reference X. The pipeline's claims are matched to X's estimates, and so
is each other reader Y's sheet, read as if Y were an extractor. Both use the same
one-to-one strict matcher (gold_match_strict.match_paper). So the pipeline's recall
against X can be set beside the other readers' recall against X.

Recall cells as in the plan: S1 all estimates / S2 main analyses (X's roles), each
under D1 all of X's estimates / D2 those whose numbers are printed in the text the
pipeline read. No model calls.
"""
import argparse
import csv
import json
import os
import sys
from collections import defaultdict
from pathlib import Path

HERE = Path(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, str(HERE))
import gold_match_strict as gm  # noqa: E402

CELLS = {
    "S1-D1": lambda g: True,
    "S1-D2": lambda g: gm._in_text(g),
    "S2-D1": lambda g: not g["is_sensitivity"] and not g["is_subgroup"],
    "S2-D2": lambda g: gm._in_text(g) and not g["is_sensitivity"] and not g["is_subgroup"],
}


def as_extractor(g):
    """A reader's estimate in the shape match_paper expects of a pipeline claim."""
    return {"claim_id": f"{g['reader']}|{g['claim_no']}{g.get('part', '')}", "effect": g.get("measure") or "",
            "family": g.get("family"), "value": g["value"], "lo": g["lo"], "hi": g["hi"], "quote": "",
            "population": g.get("population", ""), "intervention": g.get("intervention", ""),
            "comparator": g.get("comparator", ""), "outcome": g.get("outcome", ""),
            "analysis_population": g.get("subgroup", ""), "time_frame": g.get("window", ""),
            "verification": "", "verification_cause": "", "in_curated": "",
            "tok": gm.tokens(g.get("outcome"), g.get("comparator"), g.get("intervention"), g.get("population"),
                             g.get("subgroup"), g.get("window"))}


def recall_cells(reference, extracted):
    """{cell: (found, n)} for the reference reader's estimates against one extractor."""
    status, _, _, _ = gm.match_paper(reference, extracted)
    out = {}
    for name, keep in CELLS.items():
        idx = [i for i, g in enumerate(reference) if keep(g)]
        out[name] = (sum(1 for i in idx if status[i] == "strict"), len(idx))
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--store", required=True)
    ap.add_argument("--src", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--set", default="test")
    ap.add_argument("--claims", choices=("verified", "all", "curated"), default="verified")
    ap.add_argument("--unblind-test", action="store_true")
    a = ap.parse_args(argv)
    sets = json.loads((HERE / "gold_sets.json").read_text(encoding="utf-8"))["sets"][a.set]
    if sets.get("locked") and not a.unblind_test:
        raise SystemExit("this set is locked: score it only after the extraction run is frozen (--unblind-test)")
    papers = [p for p in sets["papers"] if len(p["gold"]) > 2 and not any(r.get("reference") for r in p["gold"])]
    store, out = Path(a.store), Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    studies = {}
    for f in (store / "studies").glob("*.json"):
        s = json.loads(f.read_text(encoding="utf-8"))
        studies[str((s.get("identifiers") or {}).get("pmid"))] = s
    wanted = {studies[p["pmid"]]["study_id"] for p in papers if p["pmid"] in studies}
    pipeline = gm.load_pipeline(store, wanted, a.claims)

    rows = []
    for paper in papers:
        study = studies[paper["pmid"]]
        text, _ = gm.extractor_text(store, study, a.src)
        sheets = {}
        for r in paper["gold"]:
            gold, _ = gm.load_gold(gm.ROOT / r["file"], r["sheet"], paper["pmid"], r["reader"])
            for g in gold:
                gm.tag(g)
                g["in_text"] = gm.where_in_text(text, g)
            sheets[r["reader"]] = gold
        ai = pipeline.get(study["study_id"], [])
        for x, ref in sheets.items():
            extractors = {"pipeline": ai, **{y: [as_extractor(g) for g in sheets[y]] for y in sheets if y != x}}
            for who, ext in extractors.items():
                for cell, (k, n) in recall_cells(ref, ext).items():
                    rows.append({"paper": paper["paper"], "reference": x, "extractor": who,
                                 "kind": "pipeline" if who == "pipeline" else "reader", "cell": cell,
                                 "found": k, "n": n})

    with open(out / "w1_fifth_reader_rows.csv", "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)

    pooled = defaultdict(lambda: [0, 0])
    per_ref = defaultdict(lambda: [0, 0])
    for r in rows:
        pooled[(r["kind"], r["cell"])][0] += r["found"]
        pooled[(r["kind"], r["cell"])][1] += r["n"]
        per_ref[(r["reference"], r["kind"], r["cell"])][0] += r["found"]
        per_ref[(r["reference"], r["kind"], r["cell"])][1] += r["n"]
    summary = {"set": a.set, "claims": a.claims, "papers": [p["paper"] for p in papers],
               "pooled": {f"{k}|{c}": {"found": v[0], "n": v[1], "recall": v[0] / v[1] if v[1] else None}
                          for (k, c), v in pooled.items()},
               "by_reference_reader": {f"{x}|{k}|{c}": {"found": v[0], "n": v[1],
                                                        "recall": v[0] / v[1] if v[1] else None}
                                       for (x, k, c), v in per_ref.items()}}
    (out / "w1_fifth_reader_summary.json").write_text(json.dumps(summary, indent=1, ensure_ascii=False), "utf-8")

    pc = lambda v: f"{v[0]:4d}/{v[1]:<4d} {v[0] / v[1]:5.0%}" if v[1] else "   –"
    print(f"papers: {', '.join(summary['papers'])} | pipeline claims: {a.claims}")
    print("recall against each reader in turn as the reference (readers: the other three readers' sheets, pooled)")
    print(f"{'reference':12s} {'cell':6s} | {'pipeline':16s} | {'other readers':16s}")
    for x in sorted({r["reference"] for r in rows}) + ["ALL"]:
        for c in CELLS:
            if x == "ALL":
                p, h = pooled[("pipeline", c)], pooled[("reader", c)]
            else:
                p, h = per_ref[(x, "pipeline", c)], per_ref[(x, "reader", c)]
            print(f"{x:12s} {c:6s} | {pc(p):16s} | {pc(h):16s}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
