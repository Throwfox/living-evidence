"""Build the mapping review sheet (one row per distinct facet label) for human checking.

usage: python3 -I review_sheet.py <payload_dir> <pick_results.jsonl> <vocab.sqlite> <out.xlsx>
"""
import json
import random
import sqlite3
import sys
from collections import Counter
from pathlib import Path

payload, pick_path, db_path, out_path = sys.argv[1:5]
db = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
picks = [json.loads(l) for l in open(pick_path, encoding="utf-8")]
uses = Counter()
for f in Path(payload, "curated_claims").glob("*.json"):
    c = json.loads(f.read_text(encoding="utf-8"))
    for facet in ("population", "intervention", "comparator", "outcome"):
        lab = ((c.get(facet) or {}).get("label") or "").strip()
        if lab:
            uses[(facet, lab.casefold())] += 1

FACET_CN = {"population": "人群", "intervention": "干预", "comparator": "对照", "outcome": "结局"}
STATUS_CN = {"agreed": "两个模型一致", "judged": "裁判决定", "agreed_none": "没有合适的标准概念",
             "unspecified": "标签没写具体概念", "judge_failed": "裁判失败"}


def describe(cid):
    r = db.execute("SELECT vocab, code, name FROM concept WHERE concept_id=?", (cid,)).fetchone()
    return f"{r[2]}（{r[0]} {r[1]}）" if r else str(cid)


random.seed(23)
by_status = {}
for i, p in enumerate(picks):
    by_status.setdefault(p["status"], []).append(i)
quota = {"agreed": 50, "judged": 50, "agreed_none": 35, "unspecified": 15}
sampled = set()
for st, n in quota.items():
    pool = by_status.get(st, [])
    sampled |= set(random.sample(pool, min(n, len(pool))))

rows = []
for i, p in enumerate(picks):
    rows.append({
        "抽查": "是" if i in sampled else "",
        "维度": FACET_CN[p["facet"]],
        "原文标签": p["label"],
        "用到的 claim 数": uses[(p["facet"], p["label"].casefold())],
        "核心概念": "; ".join(p.get("terms") or []),
        "否定（未使用）": "是" if p.get("neg") else "",
        "选定的标准概念": "; ".join(describe(c) for c in (p.get("final") or [])),
        "状态": STATUS_CN.get(p["status"], p["status"]),
        "是否正确（对 / 错 / 不确定）": "",
        "正确的应该是 / 备注": "",
    })
rows.sort(key=lambda r: (r["抽查"] != "是", list(FACET_CN.values()).index(r["维度"]), -r["用到的 claim 数"]))

try:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.worksheet.datavalidation import DataValidation
    wb = Workbook(); ws = wb.active; ws.title = "映射核对"
    head = list(rows[0].keys())
    ws.append(head)
    for r in rows:
        ws.append([r[h] for h in head])
    widths = [6, 6, 48, 8, 34, 8, 50, 16, 14, 30]
    for i, w in enumerate(widths, start=1):
        ws.column_dimensions[ws.cell(1, i).column_letter].width = w
    for cell in ws[1]:
        cell.font = Font(bold=True); cell.fill = PatternFill("solid", fgColor="D9E2F3")
        cell.alignment = Alignment(wrap_text=True, vertical="top")
    for row in ws.iter_rows(min_row=2):
        for cell in row:
            cell.alignment = Alignment(wrap_text=True, vertical="top")
    dv = DataValidation(type="list", formula1='"对,错,不确定"', allow_blank=True)
    ws.add_data_validation(dv); dv.add(f"I2:I{len(rows)+1}")
    ws.freeze_panes = "C2"; ws.auto_filter.ref = ws.dimensions
    guide = wb.create_sheet("说明")
    for line in ["每一行是一个原文标签，以及新方法给它选的标准概念（SNOMED / RxNorm / ATC）。",
                 "请先看“抽查”为“是”的 150 行：判断“选定的标准概念”是否表达了原文的核心意思。",
                 "只看核心概念：时间窗、亚组、分析方法（例如 5 年、女性、ITT）已经单独记录，不需要体现在概念里。",
                 "“否定（未使用）”为“是”时，概念指的是没有使用的那种药，例如“未使用 GLP-1 受体激动剂”。",
                 "“没有合适的标准概念”和“标签没写具体概念”这两类，请写下你认为应该归到哪一类（例如“肥胖相关癌症”）。",
                 "不确定的可以选“不确定”，在备注里写一句原因即可。"]:
        guide.append([line])
    guide.column_dimensions["A"].width = 110
    wb.save(out_path)
    print("wrote xlsx:", out_path)
except ImportError:
    import csv
    out_csv = str(Path(out_path).with_suffix(".csv"))
    with open(out_csv, "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0].keys())); w.writeheader(); w.writerows(rows)
    print("openpyxl missing; wrote csv:", out_csv)
print("rows:", len(rows), "sampled:", len(sampled), "status:", dict(Counter(p['status'] for p in picks)))
