"""Score the extraction pilot (prompt_pilot.py) against the gold standard.

usage: python3 -I pilot_eval.py <pilot_dir> <gold.xlsx> [<gold.xlsx> ...]

Per paper, variant and extractor model (plus the two models pooled): how many gold
claims come back with the same numbers, and how the labels are written.
"""
import csv
import json
import os
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from gold_compare import load_gold, loose_match, numeric_match, osim  # noqa: E402

GENERIC = re.compile(r"^\W*(the\s+)?(matched\s+|untreated\s+)?(control(s| group| cohort| arm)?|comparator( group| cohort)?|comparison (group|cohort)|"
                     r"non-?\s?users?|reference( group)?|unexposed( group)?|usual care|standard care|matched cohort)\b", re.I)
NAMES_DRUG = re.compile(r"glp|sglt|dpp|insulin|metformin|sulfonyl|glutide|natide|tirzepatide|gliptin|gliflozin|surgery|bariatric|"
                        r"thiazolid|drug|agonist|inhibitor|medication|therapy|placebo|antidiabet|glucose-lowering", re.I)
CONDITION = re.compile(r"diabet|t2d|t1d|obes|overweight|cancer|carcinoma|masld|nafld|mash|cirrhos|steato|bmi|"
                       r"prediabet|myeloma|mgus|liver disease|hepatitis|polyp|kidney|ckd|cardiovascular", re.I)


def to_f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def claims_of(drafts):
    out = []
    for d in drafts:
        fd = d.get("finding") if isinstance(d.get("finding"), dict) else {}
        ci = fd.get("ci") if isinstance(fd.get("ci"), list) and len(fd.get("ci")) == 2 else [None, None]
        v, lo, hi = to_f(fd.get("value")), to_f(ci[0]), to_f(ci[1])
        if lo is not None and hi is not None and lo > hi:
            lo, hi = hi, lo
        lab = {k: ((d.get(k) or {}).get("label") if isinstance(d.get(k), dict) else None) or "" for k in
               ("population", "intervention", "comparator", "outcome")}
        ea = d.get("estimate_attributes") if isinstance(d.get("estimate_attributes"), dict) else {}
        out.append({"nums": (v, lo, hi), "effect": fd.get("effect") or "", **lab,
                    "analysis_population": ea.get("analysis_population") or "", "time_frame": ea.get("time_frame") or ""})
    return out


def score(gold, claims):
    used, status = set(), {}
    for gi, g in enumerate(gold):
        gn = (g["value"], g["lo"], g["hi"])
        for ci, c in enumerate(claims):
            if ci not in used and numeric_match(gn, c["nums"]):
                used.add(ci); status[gi] = ("found", ci); break
    for gi, g in enumerate(gold):
        if gi in status:
            continue
        gn = (g["value"], g["lo"], g["hi"])
        for ci, c in enumerate(claims):
            kind = loose_match(gn, c["nums"])
            if ci not in used and kind in ("found_no_ci", "near_match") and osim(g["outcome"], c["outcome"]) >= 0.5:
                used.add(ci); status[gi] = (kind, ci); break
    return status


def main():
    pilot, gold_paths = Path(sys.argv[1]), sys.argv[2:]
    calls = [json.loads(line) for line in open(pilot / "pilot_calls.jsonl", encoding="utf-8")]
    pmids = sorted({c["pmid"] for c in calls})
    gold = defaultdict(list)
    for g in load_gold(gold_paths):
        if g["pmid"] in pmids:
            gold[g["pmid"]].append(g)
    groups = defaultdict(list)
    cost = Counter()
    for c in calls:
        groups[(c["pmid"], c["variant"], c["model"])].extend(c["drafts"])
        groups[(c["pmid"], c["variant"], "both models pooled")].extend(c["drafts"])
        cost[(c["pmid"], c["variant"])] += c.get("cost") or 0
    rows, detail = [], []
    print("paper      variant model                      drafts quant | gold found +noCI +near recall | comparator: generic  named | population names condition")
    for (pmid, variant, model), drafts in sorted(groups.items()):
        cl = claims_of(drafts)
        quant = [c for c in cl if c["nums"][0] is not None or c["nums"][1] is not None]
        st = score(gold[pmid], quant)
        kinds = Counter(k for k, _ in st.values())
        with_comp = [c for c in quant if c["comparator"]]
        generic = sum(1 for c in with_comp if GENERIC.search(c["comparator"]) and not NAMES_DRUG.search(c["comparator"]))
        pop_ok = sum(1 for c in quant if CONDITION.search(c["population"]))
        n = len(gold[pmid])
        row = {"pmid": pmid, "variant": variant, "model": model, "drafts": len(cl), "quantitative": len(quant), "gold": n,
               "found": kinds["found"], "found_no_ci": kinds["found_no_ci"], "near_match": kinds["near_match"],
               "recall_exact": round(kinds["found"] / n, 3) if n else None,
               "comparator_generic": generic, "comparator_total": len(with_comp), "population_names_condition": pop_ok,
               "cost_usd_both_models": round(cost[(pmid, variant)], 3)}
        rows.append(row)
        print(f"{pmid} {variant:7s} {model.split('/')[-1][:26]:26s} {len(cl):6d} {len(quant):5d} | {n:4d} {kinds['found']:5d} {kinds['found_no_ci']:5d} "
              f"{kinds['near_match']:5d} {row['recall_exact']!s:>6s} | {generic:17d}/{len(with_comp):<4d} | {pop_ok:d}/{len(quant)}")
        if model == "both models pooled":
            for gi, g in enumerate(gold[pmid]):
                k, ci = st.get(gi, ("missed", None))
                c = quant[ci] if ci is not None else {}
                detail.append({"pmid": pmid, "variant": variant, "claim_no": g["claim_no"], "status": k, "gold_effect": g["effect_text"],
                               "gold_population": g["population"], "gold_subgroup": g["subgroup"], "gold_comparator": g["comparator"],
                               "gold_outcome": g["outcome"], "pilot_population": c.get("population", ""),
                               "pilot_analysis_population": c.get("analysis_population", ""), "pilot_intervention": c.get("intervention", ""),
                               "pilot_comparator": c.get("comparator", ""), "pilot_outcome": c.get("outcome", "")})
    for name, data in (("pilot_scores.csv", rows), ("pilot_gold_detail.csv", detail)):
        with open(pilot / name, "w", newline="", encoding="utf-8-sig") as fh:
            w = csv.DictWriter(fh, fieldnames=list(data[0].keys()))
            w.writeheader(); w.writerows(data)
    print("\nlabels written for the same gold claims (pooled models):")
    for pmid in pmids:
        for variant in ("current", "new"):
            d = [x for x in detail if x["pmid"] == pmid and x["variant"] == variant and x["status"] != "missed"]
            comp = Counter(x["pilot_comparator"] for x in d).most_common(4)
            pop = Counter(x["pilot_population"] for x in d).most_common(3)
            print(f"  {pmid} {variant:7s} comparator: {comp}\n  {'':17s} population: {pop}")


if __name__ == "__main__":
    main()
