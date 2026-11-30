"""Compare the pipeline's extracted claims with the human gold standard, paper by paper.

usage: python3 -I gold_compare.py <payload_dir> <out_dir> <gold.xlsx> [<gold.xlsx> ...]

Gold workbooks use the annotation template: one sheet per paper, one column per
claim, rows PMID ... Effect results ... Source. Matching is by numbers:

  found            same point estimate and CI (exact, rounded to 2 decimals, or % vs proportion)
  found_no_ci      same point estimate, the pipeline claim has no CI, same outcome
  near_match       all three numbers within 0.03, same outcome (text vs table, truncation)
  numbers_conflict same outcome, same value but another CI, or same CI but another value
  missed           nothing comparable

For gold claims that were not found, the script also says whether the gold numbers
are present in the text the pipeline stored for the paper (prose or table) or absent
(figure-only, supplement, image table). Labels are compared afterwards (label_judge.py).
No model calls.
"""
import csv
import json
import os
import re
import subprocess
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ci_check import find_pair, has_num, norm, xml_to_text  # noqa: E402

NUM = r"-?\s?\d+(?:\.\d+)?"
STOP = {"the", "of", "and", "or", "in", "with", "to", "a", "for", "vs", "versus", "risk", "incidence", "incident",
        "users", "use", "cancer", "cancers", "malignant", "neoplasm", "neoplasms", "at", "year", "years", "follow",
        "up", "first", "diagnosis", "any", "by", "on", "from", "all"}
CANCER = re.compile(r"cancer|carcinoma|neoplas|malignan|tumou?r|lymphoma|leuka?emia|myeloma|melanoma|sarcoma|"
                    r"\\bHCC\\b|\\bORCs?\\b|\\bOACs?\\b|MGUS|glioma|mesotheli|myelodysplastic", re.I)
NON_COMPARATIVE = re.compile(r"incidence rate|^ir$|number needed|^nn[th]$|e-value|cumulative incidence|"
                             r"prevalence|proportion|percent|^n$|median|mean\b|absolute risk$", re.I)


def parse_effect(s):
    """'HR 0.82, 95% CI 0.74-0.90, p = 0.003' -> ('HR', 0.82, 0.74, 0.90)."""
    t = norm(s or "").replace("\n", " ")
    m = re.search(r"\d", t)
    if not m:
        return None, None, None, None
    measure = t[: m.start()].strip(" ,:;-")
    fv = re.search(NUM, t[max(0, m.start() - 2):])
    value = float(fv.group(0).replace(" ", "")) if fv else None
    lo = hi = None
    ci = re.search(r"CI[^0-9\-]*(" + NUM + r")\s*%?\s*(?:-|to|,)\s*(" + NUM + r")", t)
    if ci:
        lo, hi = float(ci.group(1).replace(" ", "")), float(ci.group(2).replace(" ", ""))
        if lo > hi:
            lo, hi = hi, lo
    return measure, value, lo, hi


def load_gold(paths):
    import openpyxl  # only needed here; keeps the helpers importable without it
    out = []
    for p in paths:
        wb = openpyxl.load_workbook(p, read_only=True, data_only=True)
        for ws in wb.worksheets:
            if ws.title.strip().lower() == "example":
                continue
            rows = list(ws.iter_rows(values_only=True))
            hdr = rows[0]
            cols = [i for i, c in enumerate(hdr) if c and str(c).strip().lower().startswith("claim")]
            lab = {str(r[0]).strip().lower(): r for r in rows[1:] if r and r[0]}

            def get(prefix, i):
                for k, r in lab.items():
                    if k.startswith(prefix):
                        v = r[i] if i < len(r) else None
                        return "" if v is None else str(v).strip()
                return ""
            for i in cols:
                eff = get("effect results", i)
                measure, value, lo, hi = parse_effect(eff)
                out.append({"file": Path(p).name, "sheet": ws.title, "claim_no": str(hdr[i]).strip(),
                            "pmid": get("pmid", i).split(".")[0], "population": get("population", i),
                            "subgroup": get("subgroup", i), "intervention": get("intervention", i),
                            "comparator": get("comparator", i), "outcome": get("outcome", i),
                            "role": get("analysis role", i), "window": get("follow up window", i),
                            "effect_text": eff, "measure": measure, "value": value, "lo": lo, "hi": hi,
                            "source": get("source", i)})
    return out


def tokens(*parts):
    return set(re.findall(r"[a-z0-9]+", " ".join(p or "" for p in parts).lower())) - STOP


def sim(a, b):
    return len(a & b) / max(1, len(a | b))


def osim(a, b):
    """Overlap of the outcome wording, generic words removed."""
    ta, tb = tokens(a), tokens(b)
    return len(ta & tb) / max(1, min(len(ta), len(tb))) if ta and tb else 0.0


def close(a, b, tol):
    return a is not None and b is not None and abs(a - b) <= tol


def numeric_match(g, p):
    """g, p = (value, lo, hi). Returns a match kind or None."""
    for scale, tag in ((1.0, ""), (100.0, "_rescaled"), (0.01, "_rescaled")):
        pv = [None if x is None else x * scale for x in p]
        if None not in g and None not in pv:
            if all(close(a, b, 1e-9) for a, b in zip(g, pv)):
                return "exact" + tag
            if all(close(a, b, 0.00501 * max(1.0, scale)) for a, b in zip(g, pv)):
                return "rounded" + tag
        if g[1] is None and pv[1] is None and close(g[0], pv[0], 1e-9):
            return "exact_no_ci" + tag
    return None


def loose_match(g, p):
    """Weaker relations, only used together with an outcome-wording check."""
    v = close(g[0], p[0], 0.00501)
    if v and p[1] is None:
        return "found_no_ci"
    if None not in g and None not in p:
        d = [abs(a - b) for a, b in zip(g, p)]
        if max(d) <= 0.03:
            return "near_match"
        ci = d[1] <= 0.00501 and d[2] <= 0.00501
        if v != ci:
            return "numbers_conflict"
    return None


def main():
    payload, out_dir, gold_paths = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3:]
    out_dir.mkdir(parents=True, exist_ok=True)
    gold = load_gold(gold_paths)
    studies = {}
    for f in (payload / "studies").glob("*.json"):
        s = json.loads(f.read_text(encoding="utf-8"))
        studies[str((s.get("identifiers") or {}).get("pmid"))] = s
    curated_ids = {f.stem for f in (payload / "curated_claims").glob("*.json")}
    wanted = {studies[g["pmid"]]["study_id"] for g in gold if g["pmid"] in studies}
    pipe = defaultdict(list)
    for f in (payload / "claims").glob("*.json"):
        c = json.loads(f.read_text(encoding="utf-8"))
        if c.get("study_id") not in wanted:
            continue
        fd = c.get("finding") or {}
        ci = fd.get("ci") if isinstance(fd.get("ci"), list) and len(fd.get("ci")) == 2 else [None, None]
        try:
            v = None if fd.get("value") is None else float(fd["value"])
            lo, hi = (None if x is None else float(x) for x in ci)
        except (TypeError, ValueError):
            v = lo = hi = None
        if lo is not None and hi is not None and lo > hi:
            lo, hi = hi, lo
        ea = c.get("estimate_attributes") or {}
        lab = {k: ((c.get(k) or {}).get("label") or "") for k in ("population", "intervention", "comparator", "outcome")}
        pipe[c["study_id"]].append({
            "claim_id": c["claim_id"], "curated": c["claim_id"] in curated_ids, "nums": (v, lo, hi),
            "effect": fd.get("effect") or "", "quote": (fd.get("quote") or "").replace("\n", " "), **lab,
            "analysis_population": ea.get("analysis_population") or "", "time_frame": ea.get("time_frame") or "",
            "verification": (c.get("extraction_check") or {}).get("status"),
            "tok": tokens(lab["outcome"], lab["comparator"], lab["population"], ea.get("analysis_population"), ea.get("time_frame")),
        })
    text_cache = {}

    def stored_text(sid):
        if sid not in text_cache:
            d = payload / "fulltext" / "versions" / sid
            files = sorted(d.glob("*")) if d.is_dir() else []
            if files and files[-1].suffix.lower() == ".pdf":
                text_cache[sid] = norm(subprocess.run(["pdftotext", "-layout", str(files[-1]), "-"],
                                                      capture_output=True, text=True, timeout=180).stdout)
            elif files:
                text_cache[sid] = xml_to_text(files[-1].read_text(encoding="utf-8", errors="ignore"))
            else:
                text_cache[sid] = ""
        return text_cache[sid]

    def where_in_text(sid, g):
        text = stored_text(sid)
        if not text:
            return "no_stored_text"
        if g["lo"] is None:
            return "in_prose" if g["value"] is not None and has_num(text, g["value"]) else "absent"
        for pct in (False, True):
            sp = find_pair(text, g["lo"], g["hi"], pct)
            if sp:
                around = text[max(0, sp[0] - 60): sp[1] + 60]
                return "in_table" if around.count("|") >= 2 else "in_prose"
        return "absent"

    # pass 1: exact / rounded / rescaled number matches
    assigned, used = {}, set()
    for gi, g in enumerate(gold):
        s = studies.get(g["pmid"])
        if not s:
            continue
        gt = tokens(g["outcome"], g["comparator"], g["population"], g["subgroup"], g["window"])
        best = None
        for p in pipe[s["study_id"]]:
            kind = numeric_match((g["value"], g["lo"], g["hi"]), p["nums"])
            if kind:
                score = (p["claim_id"] not in used, p["curated"], sim(gt, p["tok"]))
                if best is None or score > best[0]:
                    best = (score, kind, p)
        if best:
            assigned[gi] = ("found_" + best[1], best[2])
            used.add(best[2]["claim_id"])
    # pass 2: weaker relations for the rest, same outcome wording required
    rank = {"found_no_ci": 3, "near_match": 2, "numbers_conflict": 1}
    for gi, g in enumerate(gold):
        s = studies.get(g["pmid"])
        if not s or gi in assigned:
            continue
        best = None
        for p in pipe[s["study_id"]]:
            kind = loose_match((g["value"], g["lo"], g["hi"]), p["nums"])
            o = osim(g["outcome"], p["outcome"])
            if kind and o >= 0.5:
                score = (p["claim_id"] not in used, rank[kind], o, sim(tokens(g["subgroup"], g["comparator"]), p["tok"]))
                if best is None or score > best[0]:
                    best = (score, kind, p)
        if best and best[0][0]:
            assigned[gi] = (best[1], best[2])
            used.add(best[2]["claim_id"])

    rows, per = [], defaultdict(Counter)
    for gi, g in enumerate(gold):
        base = {k: g[k] for k in ("file", "sheet", "claim_no", "pmid", "role", "source", "population", "subgroup",
                                  "intervention", "comparator", "outcome", "window", "effect_text")}
        s = studies.get(g["pmid"])
        if not s:
            rows.append({**base, "status": "paper_not_in_run"}); continue
        status, p = assigned.get(gi, ("missed", None))
        row = {**base, "status": status, "cancer_related": bool(CANCER.search(g["outcome"] + " " + g["population"])),
               "gold_numbers_in_stored_text": "" if status.startswith("found_e") or status.startswith("found_r") else where_in_text(s["study_id"], g)}
        if p:
            row.update({"pipe_claim_id": p["claim_id"], "pipe_curated": p["curated"], "pipe_effect": p["effect"],
                        "pipe_value": p["nums"][0], "pipe_ci_low": p["nums"][1], "pipe_ci_high": p["nums"][2],
                        "pipe_population": p["population"], "pipe_intervention": p["intervention"],
                        "pipe_comparator": p["comparator"], "pipe_outcome": p["outcome"],
                        "pipe_analysis_population": p["analysis_population"], "pipe_time_frame": p["time_frame"],
                        "pipe_quote": p["quote"][:300]})
        rows.append(row)
        key = (g["file"], g["sheet"], g["pmid"])
        grp = "found" if status.startswith(("found_e", "found_r")) else status
        per[key]["gold"] += 1
        per[key][grp] += 1
        if grp != "found":
            per[key]["notfound_" + row["gold_numbers_in_stored_text"]] += 1

    fields = ["file", "sheet", "claim_no", "pmid", "status", "cancer_related", "gold_numbers_in_stored_text", "role", "source", "population",
              "subgroup", "intervention", "comparator", "outcome", "window", "effect_text", "pipe_claim_id", "pipe_curated",
              "pipe_effect", "pipe_value", "pipe_ci_low", "pipe_ci_high", "pipe_population", "pipe_intervention",
              "pipe_comparator", "pipe_outcome", "pipe_analysis_population", "pipe_time_frame", "pipe_quote"]
    with open(out_dir / "gold_vs_pipeline.csv", "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore")
        w.writeheader(); w.writerows(rows)

    # pipeline claims of these papers that no gold claim was paired with
    gold_by_pmid = defaultdict(list)
    for g in gold:
        gold_by_pmid[g["pmid"]].append(g)
    extras, pstat = [], defaultdict(Counter)
    for pmid, s in studies.items():
        sid = s["study_id"]
        if sid not in wanted:
            continue
        for p in pipe[sid]:
            quant = p["nums"][0] is not None or p["nums"][1] is not None
            pstat[pmid]["pipe_quant" if quant else "pipe_narrative"] += 1
            if not quant or p["claim_id"] in used:
                continue
            if NON_COMPARATIVE.search(p["effect"].strip()):
                kind = "non_comparative_number"
            elif any(numeric_match((g["value"], g["lo"], g["hi"]), p["nums"]) or
                     (loose_match((g["value"], g["lo"], g["hi"]), p["nums"]) in ("found_no_ci", "near_match")
                      and osim(g["outcome"], p["outcome"]) >= 0.5) for g in gold_by_pmid[pmid]):
                kind = "repeat_of_a_gold_claim"
            else:
                kind = "not_in_gold"
            pstat[pmid]["extra_" + kind] += 1
            extras.append({"pmid": pmid, "claim_id": p["claim_id"], "curated": p["curated"], "kind": kind,
                           "effect": p["effect"], "value": p["nums"][0], "ci_low": p["nums"][1], "ci_high": p["nums"][2],
                           "population": p["population"], "intervention": p["intervention"],
                           "comparator": p["comparator"], "outcome": p["outcome"],
                           "analysis_population": p["analysis_population"], "time_frame": p["time_frame"],
                           "verification": p["verification"], "quote": p["quote"][:300]})
    with open(out_dir / "pipeline_not_in_gold.csv", "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.DictWriter(fh, fieldnames=list(extras[0].keys()))
        w.writeheader(); w.writerows(extras)

    tot, summary = Counter(), []
    cols = ["gold", "found", "found_no_ci", "near_match", "numbers_conflict", "missed",
            "notfound_in_prose", "notfound_in_table", "notfound_absent"]
    pcols = ["pipe_quant", "pipe_narrative", "extra_repeat_of_a_gold_claim", "extra_non_comparative_number", "extra_not_in_gold"]
    print("paper            | gold found noCI near confl miss | not found: prose table absent | pipe: quant narr | extra: repeat noncomp other")
    for (file, sheet, pmid), c in per.items():
        ps = pstat[pmid]
        line = {"file": file, "sheet": sheet, "pmid": pmid, **{k: c[k] for k in cols}, **{k: ps[k] for k in pcols}}
        summary.append(line)
        for k in cols + pcols:
            tot[k] += line[k]
        print(f"{sheet:>3s} {pmid:9s}    | {c['gold']:4d} {c['found']:5d} {c['found_no_ci']:4d} {c['near_match']:4d} {c['numbers_conflict']:5d} {c['missed']:4d} |"
              f" {c['notfound_in_prose']:16d} {c['notfound_in_table']:5d} {c['notfound_absent']:6d} | {ps['pipe_quant']:11d} {ps['pipe_narrative']:4d} |"
              f" {ps['extra_repeat_of_a_gold_claim']:13d} {ps['extra_non_comparative_number']:7d} {ps['extra_not_in_gold']:5d}")
    print("TOTAL", {k: tot[k] for k in cols + pcols})
    for flag, name in ((True, "cancer-related outcomes"), (False, "other outcomes")):
        sub = [r for r in rows if r.get("cancer_related") is flag]
        found = sum(1 for r in sub if r["status"].startswith(("found_e", "found_r")))
        absent = sum(1 for r in sub if r.get("gold_numbers_in_stored_text") == "absent")
        print(f"  {name}: gold {len(sub)}, found {found} ({found / max(1, len(sub)):.0%}); numbers absent from stored text {absent}; "
              f"found among those present {found}/{len(sub) - absent} ({found / max(1, len(sub) - absent):.0%})")
    json.dump({"papers": summary, "total": dict(tot), "status_detail": dict(Counter(r["status"] for r in rows))},
              open(out_dir / "gold_compare_summary.json", "w"), indent=1, ensure_ascii=False)


if __name__ == "__main__":
    main()
