"""Collect the extraction QA results into one workbook for reading and review.

usage: python3 build_report.py <results_dir> <out.xlsx>
"""
import csv
import json
import sys
from pathlib import Path

from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

HEAD_FILL = PatternFill("solid", fgColor="D9E2F3")
WARN_FILL = PatternFill("solid", fgColor="FCE4D6")
STATUS_ZH = {"found_exact": "找到（数字完全一致）", "found_rounded": "找到（四舍五入后一致）", "found_exact_no_ci": "找到（无 CI）",
             "found_no_ci": "找到，但 pipeline 没有 CI", "near_match": "数字很接近（正文和表格不一致？）",
             "numbers_conflict": "数字冲突，需人工看", "missed": "没抽到"}
WHERE_ZH = {"absent": "pipeline 存的全文里没有（图、附录、图片表格）", "in_table": "在表格里", "in_prose": "在正文文字里", "": ""}


def read(path):
    return list(csv.DictReader(open(path, encoding="utf-8-sig"))) if Path(path).exists() else []


def sheet(wb, title, header, rows, widths, warn=None):
    ws = wb.create_sheet(title)
    ws.append(header)
    for c in ws[1]:
        c.font, c.fill = Font(bold=True), HEAD_FILL
        c.alignment = Alignment(wrap_text=True, vertical="center")
    for r in rows:
        r = [ILLEGAL_CHARACTERS_RE.sub(" ", v) if isinstance(v, str) else v for v in r]
        ws.append(r)
        if warn and warn(r):
            for c in ws[ws.max_row]:
                c.fill = WARN_FILL
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = w
    for row in ws.iter_rows(min_row=2):
        for c in row:
            c.alignment = Alignment(wrap_text=True, vertical="top")
    ws.freeze_panes = "A2"
    if rows:
        ws.auto_filter.ref = ws.dimensions
    return ws


def main():
    res, out = Path(sys.argv[1]), sys.argv[2]
    gold = read(res / "gold_vs_pipeline.csv")
    extras = read(res / "pipeline_not_in_gold.csv")
    labels = read(res / "label_judgement.csv")
    ci = read(res / "ci_check_curated_claims.csv")
    pilot = read(res / "pilot" / "pilot_scores.csv")
    summ = json.load(open(res / "gold_compare_summary.json", encoding="utf-8"))
    t = summ["total"]
    wb = Workbook()
    ws = wb.active
    ws.title = "说明"
    found = t["found"]
    lines = [
        ("Extraction QA：pipeline（10/27 运行）对比 gold standard", ""),
        ("范围", f"{len(summ['papers'])} 篇已标注的论文（Week 1 的 5 篇，Week 2 的 01–05 和 15–20），gold claims 共 {t['gold']} 条。gold 目前是单人标注，交叉核对完成后要重跑。"),
        ("怎么算“找到”", "只看数字：同一篇论文里，pipeline 有一条 claim 的点估计和 CI 与 gold 相同（完全一致，或四舍五入到两位小数后一致）。标签另外比较。"),
        ("总体", f"找到 {found} / {t['gold']}（{found / t['gold']:.0%}）；另有 {t['found_no_ci']} 条 pipeline 只有点估计没有 CI，{t['near_match']} 条数字很接近，{t['numbers_conflict']} 条数字冲突，{t['missed']} 条没抽到。"),
        ("没找到的原因", f"{t['notfound_absent']} 条的数字不在 pipeline 存的全文里（只在图、附录或图片表格里）；{t['notfound_in_table']} 条在表格里；{t['notfound_in_prose']} 条在正文文字里。"),
        ("pipeline 多出来的", f"这些论文里 pipeline 有 {t['pipe_quant']} 条带数值的 claims：{t['extra_repeat_of_a_gold_claim']} 条是同一结果重复抽取，{t['extra_non_comparative_number']} 条是发病率、NNH、E-value 这类不是组间比较的数字，{t['extra_not_in_gold']} 条 gold 里没有。"),
        ("", ""),
        ("各张表", ""),
        ("每篇汇总", "每篇论文一行：gold 条数、找到多少、没找到的原因、pipeline 多出来多少。"),
        ("gold 逐条", "每条 gold claim 一行：状态、数字在哪里、配上的 pipeline claim 及其标签。橙色 = 没找到或需要人工看。"),
        ("pipeline 多出来的", "pipeline 有、gold 没有对应的带数值 claims。"),
        ("标签对比", "数字对上的 claims，P/I/C/O 标签和 gold 相比：same / less_specific / more_specific / different（模型判断，different 的需要人工确认）。"),
        ("CI 检查", "每条带 CI 的 claim，CI 的两个数是否在原文里成对出现。只列出不是“在引文里成对出现”的行。"),
        ("试跑", "新 prompt + study context + 表格修复的小范围试跑结果（如果已运行）。"),
    ]
    for a, b in lines:
        ws.append([a, b])
    ws["A1"].font = Font(bold=True, size=13)
    for r in ws.iter_rows(min_row=2):
        r[0].font = Font(bold=True)
        r[1].alignment = Alignment(wrap_text=True, vertical="top")
    ws.column_dimensions["A"].width = 22
    ws.column_dimensions["B"].width = 120

    sheet(wb, "每篇汇总",
          ["文件", "sheet", "PMID", "gold 条数", "找到", "找到但无 CI", "数字接近", "数字冲突", "没抽到",
           "没找到：在正文文字里", "没找到：在表格里", "没找到：全文里没有", "pipeline 带数值 claims", "pipeline 文字 claims",
           "多出：重复抽取", "多出：非比较数字", "多出：gold 没有"],
          [[p["file"], p["sheet"], p["pmid"], p["gold"], p["found"], p["found_no_ci"], p["near_match"], p["numbers_conflict"], p["missed"],
            p["notfound_in_prose"], p["notfound_in_table"], p["notfound_absent"], p["pipe_quant"], p["pipe_narrative"],
            p["extra_repeat_of_a_gold_claim"], p["extra_non_comparative_number"], p["extra_not_in_gold"]] for p in summ["papers"]],
          [24, 7, 11] + [10] * 14)

    sheet(wb, "gold 逐条",
          ["sheet", "claim", "PMID", "状态", "癌症相关", "gold 数字在哪里", "analysis role", "gold outcome", "gold comparator", "gold subgroup",
           "gold effect", "pipeline effect", "pipeline value", "pipeline CI low", "pipeline CI high", "pipeline population",
           "pipeline intervention", "pipeline comparator", "pipeline outcome", "pipeline 引文", "gold source"],
          [[r["sheet"], r["claim_no"], r["pmid"], STATUS_ZH.get(r["status"], r["status"]), "是" if r.get("cancer_related") == "True" else "否",
            WHERE_ZH.get(r["gold_numbers_in_stored_text"], r["gold_numbers_in_stored_text"]), r["role"], r["outcome"], r["comparator"],
            r["subgroup"], r["effect_text"], r.get("pipe_effect", ""), r.get("pipe_value", ""), r.get("pipe_ci_low", ""),
            r.get("pipe_ci_high", ""), r.get("pipe_population", ""), r.get("pipe_intervention", ""), r.get("pipe_comparator", ""),
            r.get("pipe_outcome", ""), r.get("pipe_quote", ""), r["source"]] for r in gold],
          [6, 9, 10, 24, 8, 26, 22, 30, 24, 18, 30, 10, 9, 9, 9, 28, 26, 26, 28, 50, 40],
          warn=lambda r: not str(r[3]).startswith("找到（"))

    kind_zh = {"repeat_of_a_gold_claim": "重复抽取（gold 里已有这个结果）", "non_comparative_number": "不是组间比较的数字", "not_in_gold": "gold 里没有"}
    sheet(wb, "pipeline 多出来的",
          ["PMID", "类型", "curated", "effect", "value", "CI low", "CI high", "population", "intervention", "comparator", "outcome",
           "analysis population", "核验状态", "引文"],
          [[r["pmid"], kind_zh.get(r["kind"], r["kind"]), r["curated"], r["effect"], r["value"], r["ci_low"], r["ci_high"], r["population"],
            r["intervention"], r["comparator"], r["outcome"], r["analysis_population"], r["verification"], r["quote"]] for r in extras],
          [10, 26, 8, 12, 8, 8, 8, 28, 26, 26, 30, 24, 10, 60])

    order = {"different": 0, "less_specific": 1, "more_specific": 2, "same": 3}
    labels.sort(key=lambda r: min(order.get(r[f], 9) for f in ("population", "intervention", "comparator", "outcome")))
    sheet(wb, "标签对比",
          ["sheet", "claim", "PMID", "population", "intervention", "comparator", "outcome", "subgroup 有没有体现", "模型备注",
           "gold population", "pipeline population", "gold intervention", "pipeline intervention", "gold comparator",
           "pipeline comparator", "gold outcome", "pipeline outcome", "gold subgroup", "pipeline analysis population"],
          [[r["sheet"], r["claim_no"], r["pmid"], r["population"], r["intervention"], r["comparator"], r["outcome"], r["subgroup_captured"],
            r["note"], r["gold_population"], r["pipe_population"], r["gold_intervention"], r["pipe_intervention"], r["gold_comparator"],
            r["pipe_comparator"], r["gold_outcome"], r["pipe_outcome"], r["gold_subgroup"], r["pipe_analysis_population"]] for r in labels],
          [6, 9, 10, 13, 13, 13, 13, 10, 36, 34, 28, 28, 24, 28, 24, 30, 26, 18, 24],
          warn=lambda r: "different" in r[3:7])

    odd = [r for r in ci if r["status"] != "ok_pair_in_quote"]
    sheet(wb, "CI 检查",
          ["状态", "PMID", "claim id", "effect", "value", "CI low", "CI high", "outcome", "引文", "在原文哪里找到"],
          [[r["status"], r["pmid"], r["claim_id"], r["effect"], r["value"], r["ci_low"], r["ci_high"], r["outcome"], r["quote"],
            r["where_found"]] for r in odd] or [["（全部 CI 都在引文里成对出现）"] + [""] * 9],
          [34, 10, 16, 10, 8, 8, 8, 30, 60, 60])

    if pilot:
        sheet(wb, "试跑",
              ["PMID", "做法", "模型", "抽出 claims", "带数值", "gold 条数", "找到", "找到但无 CI", "数字接近", "recall（数字一致）",
               "comparator 写得笼统", "有 comparator 的条数", "population 写了疾病", "两个模型合计费用 $"],
              [[r["pmid"], {"current": "现在的 prompt", "new": "新 prompt + context + 表格修复"}.get(r["variant"], r["variant"]), r["model"],
                r["drafts"], r["quantitative"], r["gold"], r["found"], r["found_no_ci"], r["near_match"], r["recall_exact"],
                r["comparator_generic"], r["comparator_total"], r["population_names_condition"], r["cost_usd_both_models"]] for r in pilot],
              [10, 30, 30, 10, 8, 8, 8, 10, 8, 12, 12, 12, 12, 12])
    wb.save(out)
    print("wrote", out)


if __name__ == "__main__":
    main()
