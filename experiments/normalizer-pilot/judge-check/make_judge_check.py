"""W0 judge check: 20 random judge-decided mappings for two MDs to rate (blinded options).

The frame is the normalizer pilot's "judged" labels (the two AI reviewers disagreed and
gpt-6.1-terra decided). Labels whose decision is identical (same options, same judge
answer) are collapsed first, so the MDs never rate the same decision twice. The 20 are a
random sample stratified by facet (proportional). Options are shown in random order with
no model names; which option the judge picked is only in the answer key.

usage: python3 -I make_judge_check.py <pick_results.jsonl> <vocab.sqlite> <payload_dir> <out_dir>
"""
import csv
import json
import math
import random
import re
import sqlite3
import sys
from collections import Counter, defaultdict
from pathlib import Path

from openpyxl import Workbook
from openpyxl.formatting.rule import CellIsRule
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.worksheet.datavalidation import DataValidation

SEED = 20261122
N_ITEMS = 20
R1, R2 = "openai/gpt-6-luna", "anthropic/claude-haiku-5.5"
FACETS = ["population", "intervention", "comparator", "outcome"]
FACET_EN = {"population": "Population", "intervention": "Intervention",
            "comparator": "Comparator", "outcome": "Outcome"}
RATINGS = ["Correct", "Too broad", "Too narrow", "Wrong", "Unsure"]
CLS_TAG = {"Disorder": "disorder", "Clinical Finding": "finding", "Morph Abnormality": "morphologic abnormality",
           "Event": "event", "Procedure": "procedure", "Observable Entity": "observable entity",
           "Disposition": "disposition", "Substance": "substance", "Qualifier Value": "qualifier value",
           "Context-dependent": "situation", "Staging / Scales": "staging scale",
           "Social Context": "social concept", "Organism": "organism"}
FSN_RE = re.compile(r"\((disorder|finding|morphologic abnormality|event|procedure|observable entity|"
                    r"disposition|substance|qualifier value|situation|regime/therapy|body structure)\)$")

pick_path, db_path, payload, out_dir = sys.argv[1:5]
out = Path(out_dir)
out.mkdir(parents=True, exist_ok=True)
db = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)


def concept_text(cid, neg):
    name, vocab, code, cls = db.execute(
        "SELECT name, vocab, code, cls FROM concept WHERE concept_id=?", (cid,)).fetchone()
    if vocab == "SNOMED":
        tag = CLS_TAG.get(cls, cls.lower())
        for (syn,) in db.execute("SELECT name FROM synonym WHERE concept_id=?", (cid,)):
            m = FSN_RE.search(syn)
            if m:
                tag = m.group(1)
                break
        txt = f"{name} ({tag})"
    elif vocab == "ATC":
        nm = name.capitalize() if name.isupper() else name
        txt = f"{nm} (drug class, ATC {code})"
    else:
        txt = f"{name[:1].upper()}{name[1:]} (single drug)"
    return ("NOT: " if neg else "") + txt


def option_text(ids, neg):
    return "\n+ ".join(concept_text(c, neg) for c in ids)


def code_list(ids):
    rows = [db.execute("SELECT vocab, code FROM concept WHERE concept_id=?", (c,)).fetchone() for c in ids]
    return "; ".join(f"{v} {c}" for v, c in rows)


# ---- label usage and source papers from the 10/27 curated claims
studies = {}
for f in Path(payload, "studies").glob("*.json"):
    s = json.loads(f.read_text(encoding="utf-8"))
    studies[s["study_id"]] = (s.get("identifiers") or {}).get("pmid")
uses, lab_pmids = Counter(), defaultdict(set)
for f in Path(payload, "curated_claims").glob("*.json"):
    c = json.loads(f.read_text(encoding="utf-8"))
    for facet in FACETS:
        lab = ((c.get(facet) or {}).get("label") or "").strip()
        if lab:
            uses[(facet, lab.casefold())] += 1
            if studies.get(c["study_id"]):
                lab_pmids[(facet, lab.casefold())].add(studies[c["study_id"]])

# ---- frame: judged labels where both reviewers answered; collapse identical decisions
recs = [json.loads(l) for l in open(pick_path, encoding="utf-8")]
judged = [r for r in recs if r["status"] == "judged"]
frame = [r for r in judged if r["picks"].get(R1) is not None and r["picks"].get(R2) is not None]
groups = defaultdict(list)
for r in frame:
    a, b = tuple(sorted(r["picks"][R1])), tuple(sorted(r["picks"][R2]))
    key = (r["facet"], bool(r["neg"]), frozenset([a, b]), tuple(sorted(r["final"])))
    groups[key].append(r)
decisions = []
for key, rs in groups.items():
    rs.sort(key=lambda r: (-uses[(r["facet"], r["label"].casefold())], len(r["label"]), r["label"]))
    decisions.append({"facet": key[0], "members": rs, "rep": rs[0]})
decisions.sort(key=lambda d: (FACETS.index(d["facet"]), d["rep"]["label"]))

# ---- stratified random sample, proportional by facet (largest remainder)
rng = random.Random(SEED)
by_facet = defaultdict(list)
for d in decisions:
    by_facet[d["facet"]].append(d)
raw = {f: N_ITEMS * len(v) / len(decisions) for f, v in by_facet.items()}
alloc = {f: math.floor(x) for f, x in raw.items()}
for f in sorted(raw, key=lambda f: raw[f] - alloc[f], reverse=True)[:N_ITEMS - sum(alloc.values())]:
    alloc[f] += 1
sample = []
for f in FACETS:
    if f in by_facet:
        sample += rng.sample(by_facet[f], alloc[f])

# ---- build items with shuffled, blinded options
items = []
for d in sample:
    r = d["rep"]
    a, b, fin = sorted(r["picks"][R1]), sorted(r["picks"][R2]), sorted(r["final"])
    opts = []
    for ids in (a, b, fin):
        if ids and ids not in [o["ids"] for o in opts]:
            opts.append({"ids": ids})
    for o in opts:
        o["by_r1"], o["by_r2"], o["by_judge"] = o["ids"] == a, o["ids"] == b, o["ids"] == fin
        o["text"] = option_text(o["ids"], r["neg"])
    rng.shuffle(opts)
    for letter, o in zip("ABC", opts):
        o["letter"] = letter
    labels = [m["label"] for m in d["members"]]
    pm = set()
    for m in d["members"]:
        pm |= lab_pmids.get((m["facet"], m["label"].casefold()), set())
    rep_pm = sorted(lab_pmids.get((r["facet"], r["label"].casefold()), set()))
    items.append({"facet": r["facet"], "label": r["label"], "opts": opts, "judge_none": not fin,
                  "labels": labels, "n_claims": sum(uses[(r["facet"], l.casefold())] for l in labels),
                  "pmids": rep_pm, "all_pmids": sorted(pm)})
for i, it in enumerate(items, start=1):
    it["no"] = i

# ---- workbook
THIN = Side(style="thin", color="BFBFBF")
BOX = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
WRAP = Alignment(wrap_text=True, vertical="top")
HEAD_FILL = PatternFill("solid", fgColor="1F4E79")
BAND = [PatternFill("solid", fgColor="FFFFFF"), PatternFill("solid", fgColor="EEF3F8")]
INPUT_FILL = PatternFill("solid", fgColor="FFF7D6")


def lines(text, width):
    return sum(max(1, math.ceil(len(part) / width)) for part in str(text).split("\n"))


def build(path):
    wb = Workbook()
    ins = wb.active
    ins.title = "Instructions"
    ins.column_dimensions["A"].width = 4
    ins.column_dimensions["B"].width = 62
    ins.column_dimensions["C"].width = 40
    row = 1

    def put(text, bold=False, size=11, color=None, col=2, merge=True, height=None):
        nonlocal row
        c = ins.cell(row, col, text)
        c.font = Font(bold=bold, size=size, color=color)
        c.alignment = WRAP
        if merge:
            ins.merge_cells(start_row=row, start_column=2, end_row=row, end_column=3)
        if height:
            ins.row_dimensions[row].height = height
        row += 1

    put("Check the medical codes chosen by AI: 20 items (about 20–30 minutes)", bold=True, size=14, height=22)
    put("Our evidence pipeline turns each study's population, drug, comparator and outcome into standard "
        "medical codes: SNOMED CT for diseases and events, ATC classes and RxNorm for drugs. For the 20 labels "
        "in the Review sheet, two AI reviewers chose different codes. We need your clinical judgment on which "
        "choices are right.", height=60)
    row += 1
    put("What to do", bold=True, size=12)
    for t, h in [
        ("1. Open the Review sheet. Each item is one label copied from a paper (column C). The PubMed ID in "
         "column D is there only if you want context; you do not need to read the paper.", 45),
        ("2. Each item has 1–3 options (column F), in random order. Rate every option in column G with the "
         "dropdown. Rate each option on its own: more than one option can be Correct, or none of them.", 45),
        ("3. If no option is Correct, write what the right concept is in column H, in plain words "
         "(optional, but very helpful), e.g. \"non-melanoma skin cancer\" or \"no single code: composite outcome\".", 45),
        ("4. Save the file with your initials in the file name and send it back. Please do not discuss the "
         "items with the other reviewer until you have both finished.", 30),
    ]:
        put(t, height=h)
    row += 1
    put("The five ratings", bold=True, size=12)
    for t, h in [
        ("Correct: means the same as the label, at the same level of detail.", 16),
        ("Too broad: the right idea, but more general than the label (label \"thyroid cancer\" → \"cancer\").", 30),
        ("Too narrow: the right idea, but covers only part of the label, or is more specific than the label "
         "(label \"benign or malignant thyroid tumors\" → \"thyroid cancer\").", 30),
        ("Wrong: a different concept, or it contains something the label does not mean.", 16),
        ("Unsure: you cannot tell. A short reason in column H helps.", 16),
    ]:
        put("• " + t, height=h)
    row += 1
    put("How to judge", bold=True, size=12)
    for t, h in [
        ("Judge only the core medical meaning. Ignore time windows (\"5-year\"), subgroups (women, age ≥65, "
         "BMI groups), study-design or analysis words (\"matched cohort\", \"on-treatment\") and data sources. "
         "These are recorded separately.", 45),
        ("What should be coded: Population → the disease or condition that defines the patients (e.g. type 2 "
         "diabetes). Intervention and Comparator → the drug or drug class. Outcome → the disease or event that "
         "was measured.", 45),
        ("If the label names several conditions (e.g. \"diabetes and MGUS\"), the option should contain each "
         "of them.", 30),
        ("Drug classes are coded as a class (ATC); a single named drug is coded as that drug (RxNorm).", 16),
        ("\"NOT:\" means the concept is what the patients did not have or did not use (comparator \"non-users "
         "of GLP-1 RA\" → \"NOT: GLP-1 analogues\"). Rate whether the concept after NOT is right.", 30),
        ("The word in brackets after a SNOMED name is the type of code. For a disease, the (disorder) code is the "
         "right type. A (morphologic abnormality) code only describes how the tissue looks under the "
         "microscope, so rate it Wrong even when the name matches the label.", 45),
    ]:
        put("• " + t, height=h)
    row += 1
    put("Example: Outcome label \"Incident thyroid cancer\"", bold=True, size=12)
    for opt, rating in [("Option", "Rating"),
                        ("Malignant neoplasm of thyroid gland (disorder)", "Correct"),
                        ("Malignant neoplastic disease (disorder)", "Too broad"),
                        ("Papillary thyroid carcinoma (disorder)", "Too narrow"),
                        ("Thyroid nodule (disorder)", "Wrong"),
                        ("Papillary thyroid carcinoma (morphologic abnormality)", "Wrong (wrong type of code)")]:
        a, b = ins.cell(row, 2, opt), ins.cell(row, 3, rating)
        for c in (a, b):
            c.border, c.alignment = BOX, WRAP
            if opt == "Option":
                c.font, c.fill = Font(bold=True, color="FFFFFF"), HEAD_FILL
        row += 1
    row += 1
    n_opts = sum(len(it["opts"]) for it in items)
    last = 1 + n_opts
    ins.cell(row, 2, "Options rated so far (fills in as you work):").font = Font(bold=True)
    c = ins.cell(row, 3, f'=COUNTA(Review!G2:G{last})&" of {n_opts}"')
    c.font = Font(bold=True, color="1F4E79")
    ins.sheet_view.showGridLines = False
    ins.page_setup.fitToWidth, ins.page_setup.fitToHeight = 1, 0
    ins.sheet_properties.pageSetUpPr.fitToPage = True

    ws = wb.create_sheet("Review")
    head = ["Item", "Field", "Label as written in the paper", "PubMed ID (optional)", "Option",
            "Proposed standard code(s)", "Your rating", "If no option is Correct: what should it be? / comments"]
    widths = [6, 12, 44, 13, 8, 58, 14, 40]
    for i, (h, w) in enumerate(zip(head, widths), start=1):
        c = ws.cell(1, i, h)
        c.font, c.fill, c.alignment, c.border = Font(bold=True, color="FFFFFF"), HEAD_FILL, WRAP, BOX
        ws.column_dimensions[c.column_letter].width = w
    ws.row_dimensions[1].height = 32
    r0 = 2
    for it in items:
        k = len(it["opts"])
        fill = BAND[(it["no"] - 1) % 2]
        pm = it["pmids"]
        pm_text = (pm[0] + (f" (+{len(pm) - 1} more)" if len(pm) > 1 else "")) if pm else ""
        block = {1: it["no"], 2: FACET_EN[it["facet"]], 3: it["label"], 4: pm_text}
        for j, o in enumerate(it["opts"]):
            r = r0 + j
            ws.cell(r, 5, o["letter"])
            ws.cell(r, 6, o["text"])
            for col in range(1, 9):
                c = ws.cell(r, col)
                c.alignment, c.border = WRAP, BOX
                c.fill = INPUT_FILL if col in (7, 8) else fill
            ws.cell(r, 5).alignment = Alignment(horizontal="center", vertical="top")
        for col, val in block.items():
            ws.cell(r0, col, val)
        if pm:
            ws.cell(r0, 4).hyperlink = f"https://pubmed.ncbi.nlm.nih.gov/{pm[0]}/"
            ws.cell(r0, 4).font = Font(color="0563C1", underline="single")
        for col in (1, 2, 3, 4, 8):
            if k > 1:
                ws.merge_cells(start_row=r0, start_column=col, end_row=r0 + k - 1, end_column=col)
        ws.cell(r0, 1).alignment = Alignment(horizontal="center", vertical="top")
        heights = [max(1, lines(o["text"], 60)) * 15 + 6 for o in it["opts"]]
        need = lines(it["label"], 44) * 15 + 6
        if sum(heights) < need:
            heights = [h + (need - sum(heights)) / k for h in heights]
        for j, h in enumerate(heights):
            ws.row_dimensions[r0 + j].height = h
        r0 += k
    dv = DataValidation(type="list", formula1='"' + ",".join(RATINGS) + '"', allow_blank=True,
                        showErrorMessage=True, errorTitle="Please use the dropdown",
                        error="Choose: " + ", ".join(RATINGS))
    ws.add_data_validation(dv)
    dv.add(f"G2:G{r0 - 1}")
    for val, color in [("Correct", "C6EFCE"), ("Too broad", "FFE699"), ("Too narrow", "FFE699"),
                       ("Wrong", "F8CBAD"), ("Unsure", "D9D9D9")]:
        ws.conditional_formatting.add(f"G2:G{r0 - 1}", CellIsRule(operator="equal", formula=[f'"{val}"'],
                                                                   fill=PatternFill("solid", fgColor=color)))
    ws.freeze_panes = "C2"
    ws.page_setup.orientation = "landscape"
    ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.print_title_rows = "1:1"
    wb.active = 0
    wb.save(path)


for name in ("CodeCheck_20items_MD1.xlsx", "CodeCheck_20items_MD2.xlsx"):
    build(out / name)

# ---- answer key (keep; do not send) and sampling record
with (out / "answer_key_DO_NOT_SEND.csv").open("w", newline="", encoding="utf-8-sig") as fh:
    w = csv.writer(fh)
    w.writerow(["item", "facet", "label_shown", "option", "option_text", "codes", "chosen_by_reviewer1_luna",
                "chosen_by_reviewer2_haiku", "judge_final_terra", "judge_answered_none", "labels_with_same_decision",
                "n_labels", "n_claims", "pmids_all"])
    for it in items:
        for o in it["opts"]:
            w.writerow([it["no"], it["facet"], it["label"], o["letter"], o["text"], code_list(o["ids"]),
                        int(o["by_r1"]), int(o["by_r2"]), int(o["by_judge"]), int(it["judge_none"]),
                        " | ".join(it["labels"]), len(it["labels"]), it["n_claims"], " ".join(it["all_pmids"])])
info = {
    "seed": SEED, "n_items": N_ITEMS, "source": pick_path,
    "labels_total": len(recs), "judged_labels": len(judged),
    "judged_both_reviewers_answered": len(frame),
    "excluded_one_reviewer_failed": [r["label"] for r in judged if r not in frame],
    "distinct_decisions": len(decisions),
    "distinct_decisions_by_facet": {f: len(v) for f, v in by_facet.items()},
    "sampled_by_facet": alloc,
    "items_with_judge_none": sum(it["judge_none"] for it in items),
    "options_total": sum(len(it["opts"]) for it in items),
    "options_per_item": dict(Counter(len(it["opts"]) for it in items)),
    "labels_covered": sum(len(it["labels"]) for it in items),
}
(out / "sample_info.json").write_text(json.dumps(info, indent=2, ensure_ascii=False), encoding="utf-8")
print(json.dumps(info, indent=2, ensure_ascii=False))
for it in items:
    print(f"\n{it['no']:2d} [{it['facet']}] {it['label']}  (labels {len(it['labels'])}, claims {it['n_claims']})"
          f"{'  judge=NONE' if it['judge_none'] else ''}")
    for o in it["opts"]:
        who = ",".join(x for x, f in (("R1", o["by_r1"]), ("R2", o["by_r2"]), ("J", o["by_judge"])) if f)
        print(f"   {o['letter']} [{who:7s}] {o['text'].replace(chr(10), ' ')}")
