"""W1 recount: W0 recount + local layer (composites, overrides, negative controls), morph remap,
and study-level population fill. Prints W0 and W1 side by side.

usage: python3 -I recount_w1.py <payload_dir> <pick_results.jsonl> <vocab.sqlite> <out_dir> [<context pick_results.jsonl>]

W0 rules = recount.py (label picks, context picks, unspecified population inherits the study's most
common coded population). W1 adds, in this order:
  1. outcome labels: negative controls leave synthesis; composites get a local extension concept;
     hepatic decompensation labels get one standard concept (local_layer.py);
  2. SNOMED morphologic-abnormality codes are replaced by the disorder (local_layer.MORPH_REMAP);
  3. population: any uncoded population (unspecified or "none fits") inherits the study's most common
     coded population; a study with no coded population at all takes the conditions named in its title
     (then abstract).
Outputs: comparisons_w1.csv, claim_codes_w1.csv (one row per claim), recount_w1_summary.json.
"""
import csv
import json
import os
import re
import sqlite3
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import local_layer as LL  # noqa: E402
from recount import ATC_TARGETS, OUTCOME_TARGETS, POP_TARGETS  # noqa: E402

FACETS = ("population", "intervention", "comparator", "outcome")
# study-level population rule: (regex on title/abstract, SNOMED concept name), in priority order
STUDY_POP_RULES = [
    (r"type 2 diabet|\bT2DM?\b", "Type 2 diabetes mellitus"),
    (r"type 1 diabet|\bT1DM?\b", "Type 1 diabetes mellitus"),
    (r"(?<!anti-)\bobes(e|ity)\b(?![- ](related|associated))", "Obesity"),
    (r"\boverweight\b", "Overweight"),
    (r"\bMASLD\b|metabolic dysfunction[- ]associated steatotic", "Metabolic dysfunction-associated steatotic liver disease"),
    (r"\bdiabet", "Diabetes mellitus"),
]
W1_EXTRA_OUTCOME_TARGETS = ["Decompensated cirrhosis of liver"]


def main():
    payload, pick_path, db_path, out_dir = sys.argv[1:5]
    ctx_path = sys.argv[5] if len(sys.argv) > 5 else None
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)

    def ids_by_name(names, domain_pref=("Condition", "Observation")):
        ids = []
        for n in names:
            rows = db.execute("SELECT concept_id, domain FROM concept WHERE vocab='SNOMED' AND lower(name)=lower(?)",
                              (n,)).fetchall()
            rows.sort(key=lambda r: domain_pref.index(r[1]) if r[1] in domain_pref else 9)
            if rows:
                ids.append(rows[0][0])
            else:
                print("unresolved target:", n)
        return ids

    def snomed_id(code):
        return db.execute("SELECT concept_id FROM concept WHERE vocab='SNOMED' AND code=?", (code,)).fetchone()[0]

    ext_ids = [e["id"] for e in LL.EXTENSIONS]
    targets = {
        "W0": {"population": ids_by_name(POP_TARGETS), "outcome": ids_by_name(OUTCOME_TARGETS)},
        "W1": {"population": ids_by_name(POP_TARGETS),
               "outcome": ids_by_name(OUTCOME_TARGETS + W1_EXTRA_OUTCOME_TARGETS) + ext_ids},
    }
    atc_t = [db.execute("SELECT concept_id FROM concept WHERE vocab='ATC' AND code=?", (c,)).fetchone()[0]
             for c in ATC_TARGETS]
    targets["W0"]["drug"] = atc_t
    targets["W1"]["drug"] = atc_t + list(LL.KEEP_INGREDIENT) + sorted(set(LL.ROLLUP_EXTRA.values()))
    names = {e["id"]: e["name"] + " [local]" for e in LL.EXTENSIONS}

    def cname(cid):
        if cid not in names:
            r = db.execute("SELECT name FROM concept WHERE concept_id=?", (cid,)).fetchone()
            names[cid] = r[0] if r else str(cid)
        return names[cid]

    memo = {}

    def rollup(cid, tlist):
        key = (cid, id(tlist))
        if key not in memo:
            if cid in tlist:
                memo[key] = cid
            else:
                tset = set(tlist)
                rows = db.execute("SELECT ancestor FROM ancestor WHERE descendant=? ORDER BY min_sep", (cid,))
                memo[key] = next((a for (a,) in rows if a in tset), cid)
        return memo[key]

    picks = {}
    for line in open(pick_path, encoding="utf-8"):
        r = json.loads(line)
        picks[(r["facet"], r["label"].casefold())] = r
    ctx_picks = {}
    if ctx_path:
        for line in open(ctx_path, encoding="utf-8"):
            r = json.loads(line)
            if r.get("final"):
                ctx_picks[r["ctx_key"]] = r
    claims = [json.loads(f.read_text(encoding="utf-8")) for f in Path(payload, "curated_claims").glob("*.json")]
    studies = {}
    for f in Path(payload, "studies").glob("*.json"):
        s = json.loads(f.read_text(encoding="utf-8"))
        studies[s["study_id"]] = s

    def ctx_key(facet, lab, c):
        other = "comparator" if facet == "intervention" else "intervention"
        ol = ((c.get(other) or {}).get("label") or "").strip().casefold()
        return f"{facet}|{lab.strip().casefold()}|{c['study_id']}|{ol}"

    def quant(c):
        f = c.get("finding") or {}
        return f.get("value") is not None or (isinstance(f.get("ci"), list) and None not in f["ci"])

    def code_facet(c, facet, rules):
        """-> (rolled tuple or None, source, status)"""
        lab = ((c.get(facet) or {}).get("label") or "").strip()
        if not lab:
            return None, "no label", "no label"
        tl = targets[rules].get(facet, targets[rules]["drug"])
        if rules == "W1":
            kind, rule = LL.classify(facet, lab)
            if kind == "negative_control":
                return None, "negative control", "negative control"
            if kind == "extension":
                return (rule["id"],), "extension:" + rule["key"], "coded"
            if kind == "override":
                return (rollup(snomed_id(rule["target"][1]), tl),), "override:" + rule["key"], "coded"
        r = picks.get((facet, lab.casefold()))
        src = "label pick"
        if (not r or not r.get("final")) and ctx_key(facet, lab, c) in ctx_picks:
            r, src = ctx_picks[ctx_key(facet, lab, c)], "context pick"
        if not r or not r.get("final"):
            return None, "uncoded", (r or {}).get("status", "no pick")
        ids = r["final"]
        if rules == "W1":
            if facet == "population" and r.get("neg"):
                # "without diabetes" cannot be a population concept; W0 silently dropped the NOT
                return None, "uncoded (negated population)", "unspecified"
            ids = [LL.MORPH_REMAP.get(i, i) for i in ids]
            ids = [i for i in ids if i is not None]
            if ids != r["final"]:
                src += " (morph remapped)"
            if facet in ("intervention", "comparator"):
                ids = [LL.ROLLUP_EXTRA.get(i, i) for i in ids]
        rolled = tuple(sorted({rollup(i, tl) for i in ids}))
        if facet == "comparator" and r.get("neg"):
            rolled = ("NOT",) + rolled
        return rolled, src, "coded"

    def study_text_pop(s):
        for field in ("title", "body"):
            txt = s.get(field) or ""
            hits = []
            for pat, nm in STUDY_POP_RULES:
                if re.search(pat, txt, re.I) and nm not in hits:
                    if nm == "Diabetes mellitus" and any("diabetes" in h.lower() for h in hits):
                        continue
                    hits.append(nm)
            if hits:
                return tuple(sorted(ids_by_name(hits))), field
        return None, None

    def run(rules):
        rows = []
        for c in claims:
            rec = {"claim": c, "study": c["study_id"]}
            for f in FACETS:
                rec[f], rec[f + "_src"], rec[f + "_status"] = code_facet(c, f, rules)
            rows.append(rec)
        by_study = defaultdict(Counter)
        for r in rows:
            if r["population"]:
                by_study[r["study"]][r["population"]] += 1
        main_pop = {s: cnt.most_common(1)[0][0] for s, cnt in by_study.items()}
        fill = Counter()
        for r in rows:
            if r["population"] is not None:
                continue
            st = r["population_status"]
            if rules == "W0" and st != "unspecified":
                continue
            if rules == "W1" and st not in ("unspecified", "agreed_none", "judged", "no pick", "no label"):
                continue
            if rules == "W0":
                if r["study"] in main_pop:
                    r["population"], r["population_src"] = main_pop[r["study"]], "inherited from study"
                    fill["inherited from study"] += 1
                continue
            # W1: never inherit a condition the label negates ("women without diabetes")
            label = ((r["claim"].get("population") or {}).get("label") or "")
            negated = [w[:6].lower() for w in re.findall(r"(?:\bwithout|\bnon[- ]?|\bno)\s+(\w+)", label, re.I)]
            cands = Counter({p: n for p, n in by_study.get(r["study"], Counter()).items()
                             if not any(w in cname(x).lower() for x in p for w in negated)})
            total = sum(cands.values())
            pop, how = None, None
            if len(cands) == 1:
                pop, how = next(iter(cands)), "inherited from study"
            else:
                tpop, field = study_text_pop(studies.get(r["study"], {}))
                if tpop:
                    pop, how = tpop, f"study {field} rule"
                elif cands and cands.most_common(1)[0][1] >= 2 * total / 3:
                    pop, how = cands.most_common(1)[0][0], "inherited from study (dominant)"
            if pop:
                r["population"], r["population_src"] = pop, how
                fill[how] += 1
            else:
                r["population_src"], r["population_status"] = "uncoded (study has mixed populations)", "ambiguous"
                fill["left uncoded: mixed study populations"] += 1
        return rows, fill

    def direction(f):
        f = f or {}
        eff, ci = (f.get("effect") or ""), f.get("ci")
        if not eff or not (isinstance(ci, list) and len(ci) == 2 and None not in ci):
            return "unknown"
        null = 0.0 if re.search(r"difference|\bmd\b|\brd\b|\bbeta\b|change", eff, re.I) else 1.0
        lo, hi = sorted(float(x) for x in ci)
        return "decrease" if hi < null else "increase" if lo > null else "uncertain"

    def fmt(t):
        if not t:
            return ""
        parts, neg = [], False
        for x in t:
            if x == "NOT":
                neg = True
                continue
            parts.append(cname(x))
        return ("NOT: " if neg else "") + " + ".join(parts)

    results = {}
    for rules in ("W0", "W1"):
        rows, fill = run(rules)
        q = [r for r in rows if quant(r["claim"])]
        complete = [r for r in q if all(r[f] for f in FACETS)]
        groups = defaultdict(list)
        for r in complete:
            system = (studies.get(r["study"], {}).get("study_system") or "human")
            groups[(r["population"], r["intervention"], r["comparator"], r["outcome"], system)].append(r)
        multi = {k: v for k, v in groups.items() if len({x["study"] for x in v}) >= 2}
        lost = Counter()
        for r in q:
            for f in FACETS:
                if not r[f]:
                    lost[f"{f}: {r[f + '_status']}"] += 1
        same_side = sum(1 for k in multi if k[1] == tuple(x for x in k[2] if x != "NOT") and "NOT" not in k[2])
        results[rules] = {"rows": rows, "groups": groups, "multi": multi, "fill": fill, "q": q,
                          "summary": {"quantitative_claims": len(q), "complete_quant_claims": len(complete),
                                      "groups": len(groups), "multi_study_groups": len(multi),
                                      "claims_in_multi": sum(len(v) for v in multi.values()),
                                      "studies_covered": len({x["study"] for v in multi.values() for x in v}),
                                      "population_filled": dict(fill),
                                      "multi_groups_same_drug_class_both_arms": same_side,
                                      "quant_claims_missing_a_facet": dict(lost.most_common())}}

    s0, s1 = results["W0"]["summary"], results["W1"]["summary"]
    print(f"{'':42s}{'W0':>8s}{'W1':>8s}")
    for k in ("quantitative_claims", "complete_quant_claims", "groups", "multi_study_groups", "claims_in_multi",
              "studies_covered", "multi_groups_same_drug_class_both_arms"):
        print(f"{k:42s}{s0[k]:8d}{s1[k]:8d}")
    print("population filled W0:", s0["population_filled"], "| W1:", s1["population_filled"])
    print("W1 quantitative claims still missing a facet:", s1["quant_claims_missing_a_facet"])

    # Sensitivity (W1 codes): how strict should the population match be? (a decision for the user)
    obese_ids = set(ids_by_name(["Obesity", "Overweight"]))

    def pop_variant(p, how):
        if how == "exact":
            return p
        if how == "drop obesity/overweight modifier":
            rest = tuple(x for x in p if x not in obese_ids)
            return rest or p
        return "any"
    complete1 = [r for r in results["W1"]["q"] if all(r[f] for f in FACETS)]
    sens = {}
    print("\nW1 sensitivity, population match:")
    for how in ("exact", "drop obesity/overweight modifier", "ignore population"):
        g = defaultdict(set)
        cl = defaultdict(int)
        for r in complete1:
            k = (pop_variant(r["population"], how), r["intervention"], r["comparator"], r["outcome"])
            g[k].add(r["study"])
            cl[k] += 1
        m = {k for k, v in g.items() if len(v) >= 2}
        sens[how] = {"multi_study_groups": len(m), "claims_in_multi": sum(cl[k] for k in m),
                     "studies_covered": len(set().union(*(g[k] for k in m))) if m else 0}
        print(f"   {how:34s} multi-study groups {sens[how]['multi_study_groups']:3d}, claims {sens[how]['claims_in_multi']:4d}, "
              f"studies {sens[how]['studies_covered']}")
    s1["population_match_sensitivity"] = sens

    # W1 comparison table, with what is new versus W0
    w0_keys = set(results["W0"]["multi"])
    table = []
    for k, v in sorted(results["W1"]["multi"].items(), key=lambda kv: (-len({x['study'] for x in kv[1]}), -len(kv[1]))):
        d = Counter(direction(x["claim"].get("finding")) for x in v)
        pmids = sorted({(studies.get(x["study"], {}).get("identifiers") or {}).get("pmid") or x["study"] for x in v})
        table.append({"outcome": fmt(k[3]), "population": fmt(k[0]), "intervention": fmt(k[1]),
                      "comparator": fmt(k[2]), "n_studies": len(pmids), "n_claims": len(v),
                      "increase": d["increase"], "decrease": d["decrease"], "uncertain": d["uncertain"],
                      "unknown": d["unknown"], "new_in_W1": "" if k in w0_keys else "yes",
                      "same_drug_class_both_arms": "yes" if k[1] == k[2] else "", "pmids": " ".join(pmids)})
    with open(out / "comparisons_w1.csv", "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.DictWriter(fh, fieldnames=list(table[0].keys()))
        w.writeheader()
        w.writerows(table)
    print(f"\nW1 multi-study groups: {len(table)} ({sum(t['new_in_W1'] == 'yes' for t in table)} new vs W0)")
    for t in table[:40]:
        print(f"  {t['n_studies']:2d} st {t['n_claims']:3d} cl {'NEW' if t['new_in_W1'] else '   '} | {t['outcome'][:44]:44s} | "
              f"{t['population'][:28]:28s} | {t['intervention'][:30]:30s} vs {t['comparator'][:34]}")
    gone = [k for k in w0_keys if k not in results["W1"]["multi"]]
    print(f"\nW0 groups no longer multi-study in W1: {len(gone)}")
    for k in gone:
        v = results["W0"]["multi"][k]
        print(f"   {len({x['study'] for x in v})} st {len(v)} cl | {fmt(k[3])[:44]} | {fmt(k[0])[:28]} | {fmt(k[1])[:30]} vs {fmt(k[2])[:30]}")

    # one row per claim (W1), for debugging
    multi_size = {}
    for k, v in results["W1"]["groups"].items():
        n = len({x["study"] for x in v})
        for x in v:
            multi_size[x["claim"]["claim_id"]] = n
    with open(out / "claim_codes_w1.csv", "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh)
        head = ["claim_id", "pmid", "quantitative"]
        for f in FACETS:
            head += [f + "_label", f + "_code", f + "_source"]
        w.writerow(head + ["group_n_studies"])
        for r in results["W1"]["rows"]:
            c = r["claim"]
            row = [c["claim_id"], (studies.get(r["study"], {}).get("identifiers") or {}).get("pmid"), int(quant(c))]
            for f in FACETS:
                row += [((c.get(f) or {}).get("label") or ""), fmt(r[f]), r[f + "_src"]]
            w.writerow(row + [multi_size.get(c["claim_id"], "")])
    json.dump({"W0": s0, "W1": s1}, open(out / "recount_w1_summary.json", "w"), indent=1, ensure_ascii=False)


if __name__ == "__main__":
    main()
