# W0 judge 核对：20 个 item，两位 MD（2026-11-22）

## 抽样
- 抽样框：normalization pilot 里 judge 裁决的 125 个 label（两个 AI reviewer 不一致，gpt-6.1-terra 裁决）。
  - 去掉 2 个：有一个 reviewer 调用失败，不是真正的分歧。
  - 剩下 123 个里，决定完全相同（同样的选项、同样的 judge 答案）的合并，例如 7 个 HCC label 只算 1 个 → 69 个不同的决定（population 15 / comparator 15 / outcome 39）。
- 按 facet 比例分层随机抽 20 个（seed 20261122）：population 5、comparator 4、outcome 11，共覆盖 37 个 label。
  - 其中 4 个 item judge 的答案是"没有合适的 concept"。
  - 5 个 item 涉及 SNOMED 的 (disorder) vs (morphologic abnormality)。
- 盲法：每个 item 列出 1–3 个选项（两个 reviewer 和 judge 的不同答案），随机排序，不写模型名。MD 对每个选项单独打分：Correct / Too broad / Too narrow / Wrong / Unsure。judge 选了哪个只在 answer key 里。
- 两位 MD 做同样的 20 个（可以算一致性），预计 20–30 分钟。

## 文件
| 文件 | 用途 |
|---|---|
| `CodeCheck_20items_MD1.xlsx`、`CodeCheck_20items_MD2.xlsx` | 发给两位 MD，内容相同；第一页 Instructions，第二页 Review |
| `answer_key_DO_NOT_SEND.csv` | 不要发：每个选项是哪个 reviewer / judge 选的，以及同一决定覆盖的所有 label |
| `sample_info.json` | 抽样记录 |
| `make_judge_check.py` | 重新生成（同一个 seed，结果不变） |
| `score_judge_check.py` | 收回后计分 |

## 收回后计分
```bash
python3 -I score_judge_check.py answer_key_DO_NOT_SEND.csv <MD1返回.xlsx> <MD2返回.xlsx> --out results_merged.xlsx
```
- 输出：judge 正确率（strict = Correct；lenient = 也算 Too broad / Too narrow）、judge 是否选了最好的选项、两个 reviewer 各自的正确率、两位 MD 的一致性（Cohen's kappa）、需要讨论的 item。
- judge 答"没有合适的 concept"的 item：MD 没有把任何选项评为 Correct，就算 judge 对。
- `results_merged.xlsx` 把两位 MD 的打分和 comment 并排放，方便讨论分歧。

## 发给 MD 的邮件（英文，可直接改名字和日期）
Subject: Quick check of 20 AI-coded medical terms (about 20–30 min)

Hi [name],

Could you help us check 20 medical codes chosen by our AI pipeline? It takes about 20–30 minutes.
1. Open the attached Excel file; the first tab (Instructions) explains the task.
2. In the Review tab, rate each option with the dropdown (Correct / Too broad / Too narrow / Wrong / Unsure).
3. Save the file with your initials in the file name and send it back by [date].

Please work on your own and don't discuss the items with the other reviewer until you have both finished.

Thank you!
