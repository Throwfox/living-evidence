"""Score the returned MD code-check workbooks against the answer key.

usage: python3 -I score_judge_check.py <answer_key_DO_NOT_SEND.csv> <returned_1.xlsx> <returned_2.xlsx> [...] [--out results.xlsx]

Per reviewer (MD) it reports how often the judge's final answer was rated Correct (strict) or at
least Too broad / Too narrow (lenient), whether the judge picked the best option on offer, the
same numbers for the two AI reviewers, and the agreement between the first two MDs. When the judge
answered "no suitable concept", the judge counts as right if no option was rated Correct.
"""
import csv
import sys
from collections import Counter, defaultdict
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill

RATINGS = ["Correct", "Too broad", "Too narrow", "Wrong", "Unsure"]
RANK = {"Correct": 3, "Too broad": 2, "Too narrow": 2, "Wrong": 1}

args = sys.argv[1:]
out_path = None
if "--out" in args:
    i = args.index("--out")
    out_path = args[i + 1]
    args = args[:i] + args[i + 2:]
key_path, files = args[0], args[1:]

key = defaultdict(dict)
meta = {}
for r in csv.DictReader(open(key_path, encoding="utf-8-sig")):
    it = int(r["item"])
    key[it][r["option"]] = r
    meta[it] = r


def read_returned(path):
    ws = load_workbook(path, data_only=True)["Review"]
    ratings, comments, item = {}, {}, None
    for row in ws.iter_rows(min_row=2, values_only=True):
        if row[0] is not None:
            item = int(row[0])
            if row[7]:
                comments[item] = str(row[7]).strip()
        if item is None or not row[4]:
            continue
        val = (row[6] or "").strip() if isinstance(row[6], str) else row[6]
        ratings[(item, row[4])] = val if val in RATINGS else (None if not val else f"?{val}")
    return ratings, comments


def answer_score(item, ratings, who):
    """Rating of the option chosen by `who`; for a 'none' answer, Correct if no option is Correct."""
    opts = key[item]
    if who == "judge" and meta[item]["judge_answered_none"] == "1":
        rs = [ratings.get((item, o)) for o in opts]
        if any(r is None or r == "Unsure" for r in rs):
            return None
        return "Correct" if "Correct" not in rs else "Wrong"
    col = {"judge": "judge_final_terra", "r1": "chosen_by_reviewer1_luna", "r2": "chosen_by_reviewer2_haiku"}[who]
    chosen = [o for o, r in opts.items() if r[col] == "1"]
    if not chosen:  # this reviewer answered "none"
        rs = [ratings.get((item, o)) for o in opts]
        if any(r is None or r == "Unsure" for r in rs):
            return None
        return "Correct" if "Correct" not in rs else "Wrong"
    return ratings.get((item, chosen[0]))


def summarize(name, ratings):
    items = sorted(key)
    n_opts = sum(len(v) for v in key.values())
    rated = sum(1 for k in ratings if ratings[k] in RATINGS)
    print(f"\n== {name}: {rated}/{n_opts} options rated")
    bad = [k for k, v in ratings.items() if isinstance(v, str) and v.startswith("?")]
    if bad:
        print("   values outside the dropdown:", bad)
    res = {}
    for who, label in (("judge", "Judge (final answer)"), ("r1", "Reviewer 1 (luna)"), ("r2", "Reviewer 2 (haiku)")):
        scores = [answer_score(i, ratings, who) for i in items]
        known = [s for s in scores if s and s != "Unsure"]
        strict = sum(s == "Correct" for s in known)
        lenient = sum(RANK.get(s, 0) >= 2 for s in known)
        res[who] = scores
        print(f"   {label:22s} correct {strict}/{len(known)}   correct or too broad/narrow {lenient}/{len(known)}")
    best = 0
    comparable = 0
    for i in items:
        rs = [ratings.get((i, o)) for o in key[i]]
        if any(r not in RANK for r in rs):
            continue
        top = max(RANK[r] for r in rs)
        js = answer_score(i, ratings, "judge")
        if js in RANK:
            comparable += 1
            best += RANK[js] >= top if meta[i]["judge_answered_none"] != "1" else (js == "Correct")
    print(f"   Judge picked the best option on offer: {best}/{comparable}")
    return res


def kappa(pairs):
    pairs = [(a, b) for a, b in pairs if a in RATINGS and b in RATINGS]
    if not pairs:
        return float("nan"), 0
    n = len(pairs)
    po = sum(a == b for a, b in pairs) / n
    ca, cb = Counter(a for a, _ in pairs), Counter(b for _, b in pairs)
    pe = sum(ca[c] * cb[c] for c in RATINGS) / n / n
    return (po - pe) / (1 - pe) if pe < 1 else 1.0, n


returned = [(Path(f).stem, *read_returned(f)) for f in files]
results = {name: summarize(name, rt) for name, rt, _ in returned}

if len(returned) >= 2:
    (n1, r1, _), (n2, r2, _) = returned[:2]
    opts = [(i, o) for i in sorted(key) for o in key[i]]
    pairs = [(r1.get(k), r2.get(k)) for k in opts]
    k5, n = kappa(pairs)
    agree = sum(a == b for a, b in pairs if a in RATINGS and b in RATINGS)
    print(f"\n== Agreement {n1} vs {n2}: same rating on {agree}/{n} options, Cohen's kappa {k5:.2f}")
    j1, j2 = results[n1]["judge"], results[n2]["judge"]
    both = [(a, b) for a, b in zip(j1, j2) if a in RANK and b in RANK]
    same = sum((a == "Correct") == (b == "Correct") for a, b in both)
    print(f"   Same verdict on the judge (Correct vs not): {same}/{len(both)} items")
    disc = [i for i, a, b in zip(sorted(key), j1, j2) if (a == "Correct") != (b == "Correct")]
    print("   Items to discuss (MDs differ on the judge's answer):", disc or "none")

if out_path:
    wb = Workbook()
    ws = wb.active
    ws.title = "Merged"
    names = [n for n, _, _ in returned]
    head = ["Item", "Field", "Label", "Option", "Code(s)", "Reviewer 1 (luna) chose", "Reviewer 2 (haiku) chose",
            "Judge chose"] + [f"{n} rating" for n in names] + ["MDs differ"] + [f"{n} comment" for n in names]
    ws.append(head)
    for c in ws[1]:
        c.font, c.fill = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor="1F4E79")
        c.alignment = Alignment(wrap_text=True, vertical="top")
    for i in sorted(key):
        for o, r in key[i].items():
            rts = [rt.get((i, o)) for _, rt, _ in returned]
            judge = "yes" if r["judge_final_terra"] == "1" else ("(judge said none)" if r["judge_answered_none"] == "1" else "")
            ws.append([i, r["facet"], r["label_shown"], o, r["option_text"],
                       "yes" if r["chosen_by_reviewer1_luna"] == "1" else "",
                       "yes" if r["chosen_by_reviewer2_haiku"] == "1" else "", judge] + rts
                      + ["yes" if len({x for x in rts if x}) > 1 else ""]
                      + [cm.get(i, "") if o == "A" else "" for _, _, cm in returned])
    for row in ws.iter_rows(min_row=2):
        for c in row:
            c.alignment = Alignment(wrap_text=True, vertical="top")
    for col, w in zip("ABCDEFGHIJKLMN", [6, 11, 40, 7, 50, 10, 10, 12, 12, 12, 9, 30, 30, 30]):
        ws.column_dimensions[col].width = w
    ws.freeze_panes = "D2"
    wb.save(out_path)
    print("\nwrote", out_path)
