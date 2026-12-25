"""Score main analyses only: subgroup and sensitivity estimates left out on both sides.

usage: python3 -I main_only_score.py --store <store> --src <repo>/src --out <dir> [--set dev] [--claims verified|all]
       [--unblind-test]  (a locked set, after the run is frozen)

Gold side: an estimate is "main" when the reader's Analysis role does not say
sensitivity or subgroup and the Subgroup cell is empty (the tags of
gold_match_strict.py). Pipeline side, by default: a claim is "main" when the label
step (estimate_labels/) gave it analysis type "main" and did not scope it to a
subgroup. With --role-source rule the extraction-time rule is used instead
(tools/claims/role.py: primary or secondary); on the five dev papers that rule
called every numeric claim main.

The script also sets the pipeline's analysis type beside the reader's role for every
estimate both have (a table of agreement).

Main gold estimates are paired one to one with main pipeline claims (same strict
rule as gold_match_strict.py). What is left over on either side is then explained:
the number exists on the other side under another role, is a repeat, or is absent.
No model calls.
"""
import argparse
import csv
import json
import os
import sys
from collections import Counter
from pathlib import Path

HERE = Path(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, str(HERE))
import gold_match_strict as gm  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--store", required=True)
    ap.add_argument("--src", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--set", default="dev")
    ap.add_argument("--claims", choices=("verified", "all", "curated"), default="verified")
    ap.add_argument("--role-source", choices=("label", "rule"), default="label")
    ap.add_argument("--unblind-test", action="store_true",
                    help="required for a locked set: only after the extraction run is frozen and the "
                         "scoring plan is locked")
    a = ap.parse_args(argv)
    sys.path.insert(0, a.src)
    from living_evidence.tools.claims.role import claim_role
    from living_evidence.tools.schema.mdio import read_node

    store, out = Path(a.store), Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    sets = json.loads((HERE / "gold_sets.json").read_text(encoding="utf-8"))["sets"][a.set]
    if sets.get("locked") and not a.unblind_test:
        raise SystemExit("this set is locked: score it only after the extraction run is frozen "
                         "(then pass --unblind-test)")
    studies = {}
    for f in (store / "studies").glob("*.json"):
        s = json.loads(f.read_text(encoding="utf-8"))
        studies[str((s.get("identifiers") or {}).get("pmid"))] = s
    wanted = {studies[p["pmid"]]["study_id"] for p in sets["papers"] if p["pmid"] in studies}
    pipeline = gm.load_pipeline(store, wanted, a.claims)
    roles = {}
    if a.role_source == "label":
        if not (store / "estimate_labels").is_dir():
            raise SystemExit("no estimate_labels/ in the store: run the label step first, or pass --role-source rule")
        for f in (store / "estimate_labels").glob("c_*.json"):
            d = json.loads(f.read_text(encoding="utf-8"))
            kind = d.get("analysis_type") or "unclear"
            roles[f.stem] = "subgroup" if kind == "main" and d.get("population_scope") == "subgroup" else kind
    else:
        for f in (store / "claims").glob("*.json"):
            try:
                roles[f.stem] = claim_role(read_node(f))
            except Exception:
                roles[f.stem] = "unknown"
    main_roles = ("main",) if a.role_source == "label" else ("primary", "secondary")
    agreement = Counter()

    rows, total = [], Counter()
    print(f"claims scored: {a.claims} | pipeline main = {' or '.join(main_roles)} by the {a.role_source}; no subgroup, no sensitivity on the gold side\n")
    print("paper   | gold main (in text) found  elsewhere*  missed | pipeline main  correct  other role**  repeat  not in gold  other | recall  precision")
    for paper in sets["papers"]:
        study = studies.get(paper["pmid"])
        if study is None:
            continue
        ref = next((r for r in paper["gold"] if r.get("reference")), None)
        if ref is None:                     # e.g. Week 1: several readers, none the reference
            print(f"{paper['paper']:7s} | no reference reader: left out (scored per reader elsewhere)")
            continue
        gold, _ = gm.load_gold(gm.ROOT / ref["file"], ref["sheet"], paper["pmid"], ref["reader"])
        text, _ = gm.extractor_text(store, study, a.src)
        for g in gold:
            gm.tag(g)
            g["in_text"] = gm.where_in_text(text, g)
            g["main"] = not g["is_sensitivity"] and not g["is_subgroup"]
        pipe = pipeline.get(study["study_id"], [])
        for p in pipe:
            p["role"] = roles.get(p["claim_id"], "unknown")
            p["main"] = p["role"] in main_roles
        # every estimate both sides have: the reader's role beside the pipeline's
        every = [g for g in gold if g["in_text"] in ("prose", "table", "present")]
        numeric = [p for p in pipe if p["value"] is not None]
        es, _ps, pair, _rel = gm.match_paper(every, numeric)
        for i, g in enumerate(every):
            if es[i] in ("strict", "rounded") and i in pair:
                reader = "sensitivity" if g["is_sensitivity"] else "subgroup" if g["is_subgroup"] else "main"
                agreement[(reader, numeric[pair[i]]["role"])] += 1
        g_main = [g for g in gold if g["main"] and g["in_text"] in ("prose", "table", "present")]
        g_other = [g for g in gold if not g["main"]]
        p_main = [p for p in pipe if p["main"] and p["value"] is not None]
        p_other = [p for p in pipe if not p["main"] and p["value"] is not None]
        gs, ps, partner, rel = gm.match_paper(g_main, p_main)
        c = Counter()
        c["gold_main"] = len(g_main)
        for i, g in enumerate(g_main):
            if gs[i] in ("strict", "rounded", "numbers_only"):
                c["found"] += 1
                kind = "found"
            elif any(gm.relation(g, p)[0] in ("strict", "rounded") for p in p_other):
                c["elsewhere"] += 1
                kind = "found under another role"
            else:
                c["missed"] += 1
                kind = "missed"
            rows.append({"paper": paper["paper"], "side": "gold", "kind": kind, "outcome": g["outcome"][:70],
                         "effect": g["effect_text"][:60], "role": g["role"][:40], "subgroup": g["subgroup"][:30]})
        quant = [j for j, p in enumerate(p_main)]
        c["pipe_main"] = len(quant)
        for j in quant:
            p, status = p_main[j], ps.get(j)
            if status in ("strict", "rounded", "numbers_only"):
                kind = "correct"
            elif any(gm.relation(g, p)[0] in ("strict", "rounded") for g in g_other):
                kind = "other role"            # the number is a subgroup or sensitivity estimate in gold
            elif status == "repeat_of_gold":
                kind = "repeat"
            elif status == "not_in_gold":
                kind = "not in gold"
            else:
                kind = "other"                 # non-comparative, no CI, conflict
            c[kind] += 1
            rows.append({"paper": paper["paper"], "side": "pipeline", "kind": kind, "outcome": p["outcome"][:70],
                         "effect": f"{p['effect']} {p['value']} ({p['lo']}, {p['hi']})", "role": p["role"],
                         "subgroup": p["analysis_population"][:30], "population": p["population"][:60],
                         "time_frame": p["time_frame"][:25], "intervention": p["intervention"][:40],
                         "claim_id": p["claim_id"], "quote": p["quote"][:160]})
        c["pipe_roles"] = 0
        total.update(c)
        r = c["found"] / c["gold_main"] if c["gold_main"] else None
        pr = c["correct"] / c["pipe_main"] if c["pipe_main"] else None
        print(f"{paper['paper']:7s} | {c['gold_main']:19d} {c['found']:6d} {c['elsewhere']:10d} {c['missed']:7d} | {c['pipe_main']:13d} {c['correct']:8d} "
              f"{c['other role']:12d} {c['repeat']:7d} {c['not in gold']:12d} {c['other']:6d} | {gm.pct(r)}  {gm.pct(pr)}   "
              f"roles of all numeric claims: {dict(Counter(p['role'] for p in pipe if p['value'] is not None))}")
    r = total["found"] / total["gold_main"] if total["gold_main"] else None
    pr = total["correct"] / total["pipe_main"] if total["pipe_main"] else None
    print(f"{'pooled':7s} | {total['gold_main']:19d} {total['found']:6d} {total['elsewhere']:10d} {total['missed']:7d} | {total['pipe_main']:13d} {total['correct']:8d} "
          f"{total['other role']:12d} {total['repeat']:7d} {total['not in gold']:12d} {total['other']:6d} | {gm.pct(r)}  {gm.pct(pr)}")
    print("\n*  the same numbers were extracted, but the pipeline calls the claim subgroup or sensitivity")
    print("** the pipeline calls the claim main, but in gold these numbers are a subgroup or sensitivity estimate")
    kinds = sorted({k[1] for k in agreement})
    print(f"\nanalysis type, reader (rows) against pipeline (columns), estimates both have: {sum(agreement.values())}")
    print("  reader \\ pipeline  " + "".join(f"{k:>13s}" for k in kinds))
    for reader in ("main", "subgroup", "sensitivity"):
        print(f"  {reader:18s}" + "".join(f"{agreement[(reader, k)]:13d}" for k in kinds))
    same = sum(n for (r, k), n in agreement.items() if r == k)
    print(f"  same type on both sides: {same} of {sum(agreement.values())} ({same / max(1, sum(agreement.values())):.0%})")
    with open(out / "main_only_rows.csv", "w", newline="", encoding="utf-8-sig") as fh:
        fields = list(dict.fromkeys(k for row in rows for k in row))
        w = csv.DictWriter(fh, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)
    json.dump({"claims": a.claims, "role_source": a.role_source, "pooled": dict(total),
               "analysis_type_reader_vs_pipeline": {f"{r} | {k}": n for (r, k), n in sorted(agreement.items())}},
              open(out / "main_only_summary.json", "w"), indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
