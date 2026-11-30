"""Roll the picked standard concepts up to question level and recount cross-study comparisons.

usage: python3 -I recount.py <payload_dir> <pick_results.jsonl> <vocab.sqlite> <out_dir>
"""
import csv
import json
import os
import re
import sqlite3
import sys
from collections import Counter, defaultdict
from pathlib import Path

FACETS = ("population", "intervention", "comparator", "outcome")
CANCER_SITES = ["Malignant neoplasm of thyroid gland", "Malignant neoplasm of pancreas", "Malignant neoplasm of liver",
                "Malignant neoplasm of large intestine", "Malignant neoplasm of breast", "Malignant neoplasm of prostate",
                "Malignant neoplasm of kidney", "Malignant neoplasm of lung", "Malignant neoplasm of esophagus",
                "Malignant neoplasm of stomach", "Malignant neoplasm of uterus", "Malignant neoplasm of ovary",
                "Malignant neoplasm of urinary bladder", "Malignant melanoma", "Multiple myeloma", "Leukemia",
                "Malignant lymphoma", "Malignant neoplasm of brain", "Malignant neoplasm of head and/or neck",
                "Malignant neoplasm of biliary tract", "Cholangiocarcinoma", "Malignant neoplasm of cervix uteri",
                "Malignant neoplasm of skin", "Malignant neoplasm of digestive organ", "Malignant neoplasm of male genital organ",
                "Malignant neoplasm of respiratory tract", "Myeloproliferative neoplasm", "Malignant neoplastic disease"]
OUTCOME_TARGETS = CANCER_SITES + ["Death", "Acute pancreatitis", "Pancreatitis", "Cirrhosis of liver"]
POP_TARGETS = ["Type 2 diabetes mellitus", "Type 1 diabetes mellitus", "Diabetes mellitus", "Prediabetes", "Obesity",
               "Overweight", "Metabolic dysfunction-associated steatotic liver disease", "Steatotic liver disease",
               "Cirrhosis of liver"] + CANCER_SITES
ATC_TARGETS = ["A10BJ", "A10BH", "A10BK", "A10BB", "A10BG", "A10BA", "A10BF", "A10BX", "A10A", "A10B", "A10", "A08A"]


def main():
    payload, pick_path, db_path, out_dir = sys.argv[1:5]
    ctx_path = sys.argv[5] if len(sys.argv) > 5 else None
    out = Path(out_dir); out.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)

    def ids_by_name(names, domain_pref=("Condition", "Observation")):
        ids = []
        for n in names:
            rows = db.execute("SELECT concept_id, domain FROM concept WHERE vocab='SNOMED' AND lower(name)=lower(?)", (n,)).fetchall()
            rows.sort(key=lambda r: domain_pref.index(r[1]) if r[1] in domain_pref else 9)
            if rows:
                ids.append(rows[0][0])
            else:
                print("unresolved target:", n)
        return ids

    out_t = ids_by_name(OUTCOME_TARGETS)
    pop_t = ids_by_name(POP_TARGETS)
    atc_t = [db.execute("SELECT concept_id FROM concept WHERE vocab='ATC' AND code=?", (c,)).fetchone()[0] for c in ATC_TARGETS]
    name = {}

    def cname(cid):
        if cid not in name:
            r = db.execute("SELECT vocab, code, name FROM concept WHERE concept_id=?", (cid,)).fetchone()
            name[cid] = f"{r[2]}" if r else str(cid)
        return name[cid]

    memo = {}

    def rollup(cid, targets):
        key = (cid, id(targets))
        if key in memo:
            return memo[key]
        if cid in targets:
            memo[key] = cid
            return cid
        tset = set(targets)
        rows = db.execute("SELECT ancestor, min_sep FROM ancestor WHERE descendant=? ORDER BY min_sep", (cid,)).fetchall()
        best = next((a for a, _ in rows if a in tset), cid)
        memo[key] = best
        return best

    picks = {}
    for line in open(pick_path, encoding="utf-8"):
        r = json.loads(line)
        picks[(r["facet"], r["label"].casefold())] = r

    claims = [json.loads(f.read_text(encoding="utf-8")) for f in Path(payload, "curated_claims").glob("*.json")]
    ctx_picks = {}
    if ctx_path:
        for line in open(ctx_path, encoding="utf-8"):
            r = json.loads(line)
            if r.get("final"):
                ctx_picks[r["ctx_key"]] = r

    def ctx_key(facet, lab, c):
        other = "comparator" if facet == "intervention" else "intervention"
        ol = ((c.get(other) or {}).get("label") or "").strip().casefold()
        return f"{facet}|{lab.strip().casefold()}|{c['study_id']}|{ol}"
    used_ctx = Counter()
    studies = {json.loads(f.read_text(encoding="utf-8"))["study_id"]: json.loads(f.read_text(encoding="utf-8"))
               for f in Path(payload, "studies").glob("*.json")}

    def coded(c, facet):
        lab = ((c.get(facet) or {}).get("label") or "").strip()
        r = picks.get((facet, lab.casefold()))
        if (not r or not r.get("final")) and lab and ctx_key(facet, lab, c) in ctx_picks:
            r = ctx_picks[ctx_key(facet, lab, c)]
            used_ctx[facet] += 1
        if not r or not r.get("final"):
            return None, r
        targets = {"population": pop_t, "outcome": out_t}.get(facet, atc_t)
        rolled = tuple(sorted({rollup(i, targets) for i in r["final"]}))
        if facet == "comparator" and r.get("neg"):
            rolled = ("NOT",) + rolled
        return rolled, r

    rows = []
    for c in claims:
        rec = {"claim": c, "study": c["study_id"]}
        for f in FACETS:
            rec[f], rec[f + "_pick"] = coded(c, f)
        rows.append(rec)
    # unspecified populations inherit the study's most common coded population
    main_pop = {}
    by_study = defaultdict(Counter)
    for r in rows:
        if r["population"]:
            by_study[r["study"]][r["population"]] += 1
    for s, cnt in by_study.items():
        main_pop[s] = cnt.most_common(1)[0][0]
    inherited = 0
    for r in rows:
        if r["population"] is None and r["population_pick"] and r["population_pick"].get("status") == "unspecified" and r["study"] in main_pop:
            r["population"] = main_pop[r["study"]]; inherited += 1

    def quant(c):
        f = c.get("finding") or {}
        return f.get("value") is not None or (isinstance(f.get("ci"), list) and None not in f["ci"])

    def direction(f):
        f = f or {}
        eff, ci = (f.get("effect") or ""), f.get("ci")
        if not eff or not (isinstance(ci, list) and len(ci) == 2 and None not in ci):
            return "unknown"
        null = 0.0 if re.search(r"difference|\bmd\b|\brd\b|\bbeta\b|change", eff, re.I) else 1.0
        lo, hi = sorted(float(x) for x in ci)
        return "decrease" if hi < null else "increase" if lo > null else "uncertain"

    complete = [r for r in rows if all(r[f] for f in FACETS) and quant(r["claim"])]
    groups = defaultdict(list)
    for r in complete:
        system = (studies.get(r["study"], {}).get("study_system") or "human")
        groups[(r["population"], r["intervention"], r["comparator"], r["outcome"], system)].append(r)
    multi = {k: v for k, v in groups.items() if len({x["study"] for x in v}) >= 2}
    covered = {x["study"] for v in multi.values() for x in v}

    def fmt(t):
        return " + ".join(("未使用 " if x == "NOT" else "") if x == "NOT" else cname(x) for x in t).replace("未使用  + ", "未使用 ")

    print('claims coded via context, by facet:', dict(used_ctx))
    print(f"claims {len(rows)}; quantitative with all 4 facets coded: {len(complete)} "
          f"(population inherited from study for {inherited} claims)")
    print(f"question groups: {len(groups)}; with >=2 studies: {len(multi)}; claims in them: "
          f"{sum(len(v) for v in multi.values())}; studies covered: {len(covered)}")
    table = []
    for k, v in sorted(multi.items(), key=lambda kv: (-len({x['study'] for x in kv[1]}), -len(kv[1]))):
        d = Counter(direction(x["claim"].get("finding")) for x in v)
        table.append({"outcome": fmt(k[3]), "population": fmt(k[0]), "intervention": fmt(k[1]), "comparator": fmt(k[2]),
                      "n_studies": len({x['study'] for x in v}), "n_claims": len(v),
                      "increase": d["increase"], "decrease": d["decrease"], "uncertain": d["uncertain"], "unknown": d["unknown"]})
    for t in table[:30]:
        print(f"  {t['n_studies']:2d} st {t['n_claims']:3d} cl | {t['outcome'][:38]:38s} | {t['population'][:26]:26s} | "
              f"{t['intervention'][:30]:30s} vs {t['comparator'][:34]}  (+{t['increase']} -{t['decrease']} ?{t['uncertain']})")
    with open(out / "comparisons_standard_codes.csv", "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.DictWriter(fh, fieldnames=list(table[0].keys()))
        w.writeheader(); w.writerows(table)
    # outcome roll-up coverage
    oc = Counter("site/target" if r["outcome"] and r["outcome"][0] in set(out_t) else ("other concept" if r["outcome"] else "uncoded") for r in rows)
    print("outcome roll-up:", dict(oc))
    json.dump({"groups": len(groups), "multi": len(multi), "claims_in_multi": sum(len(v) for v in multi.values()),
               "studies_covered": len(covered), "complete_quant_claims": len(complete), "inherited": inherited},
              open(out / "recount_summary.json", "w"), indent=1)


if __name__ == "__main__":
    main()
