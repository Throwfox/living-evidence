# Extraction QA（2026-11-18）

> **2026-11-27 更正与当前实现**：下面保留的是 11/18 的历史探索记录。原文的 45% 和 40%→67% 使用数值匹配，存在效应量/PICO 不匹配、同一 claim 重复匹配及宽松倍数换算问题，**不能解释为严格 recall 或正式效果提升**。MD 与补齐后的 gold 返回前不做正式准确率评估。
>
> 当前项目由 protocol 决定研究结局；癌症仅是当前 protocol 的主题。`claim_relevance` 表达项目相关性，论文自己的 primary/secondary 表达原研究角色，两者独立。11/18 的 study context 卡片和全结局完整性规则仍是后续候选，未并入本次版本。
>
> 当前工作代码：[living-evidence-next](../living-evidence-next/)。本次三篇新旧工程对照使用相同原始全文、模型与分块配置，运行 dual extraction → reconciliation → dual verification/judge → curation；不包含正式 gold 评分或人工裁定。记录见 [实现与对照报告](results/full_pipeline_20261127/implementation_review_zh.md)，详细计数见 [运行结果](results/full_pipeline_20261127/comparison.md)。

> **Repo copy（2026-11-30）**：git 里只有脚本、patch 说明和汇总结果。逐条的 gold 对比表、三篇试跑的原始输出和 API cache 没有进 git，见 [`../README.md`](../README.md)。`patches/0001` 和 11/27 的 acquisition / protocol 改动已经在本分支的代码 commit 里。

时间表 W2 的三件事：CI 检查、pipeline 对比 gold standard、改 extraction prompt 并试跑。
数据是 10/27 那次运行（109 篇），gold standard 是你已标的 16 篇、394 条 claims（单人标注，交叉核对完成后要重跑）。

## 结论

**1. CI 问题在 10/27 的数据里不存在。**
筛选后的 982 条带 CI 的 claims，CI 的两个数都能在原文里成对找到。原始 claims 里有 2 条可疑，都已被新分支自己的核验挡掉。
P0-14 是旧版本地代码的问题；`ci_check.py` 留作以后每次运行的检查。

**2. pipeline 找回了 45% 的 gold claims（178 / 394）。**

| 没找到的原因 | 条数 |
|---|---|
| 数字不在 pipeline 存的全文里（只在图、附录、图片表格里） | 128 |
| 数字在 XML 里，但转成文字时被丢掉（下面的 bug） | 28 |
| 数字在模型的输入里，但没抽出来 | 60 |

- 癌症相关结局：找到 126 / 242；数字在全文里的那部分，找回 81%。
- 其他结局（甲状腺功能、不良反应、肾脏等）：找到 52 / 152；数字在全文里的那部分，找回 47%。
- pipeline 这 16 篇有 279 条带数值的 claims：50 条是同一结果重复抽取，8 条是发病率、NNH、E-value 这类不是组间比较的数字。

**3. 发现一个 bug：表格放在 `<floats-group>` 里的论文，表格全没进模型输入。**
新分支的 `jats_to_text` 只处理 `<body>` 里的表格。51 篇 XML 全文里有 11 篇受影响，共 32 张表。
补丁在 `patches/0001-pmc-render-tables-outside-body.diff`，已在 51 篇上验证，还没提交给任何仓库。

**4. 新 prompt 试跑（3 篇，只跑两个抽取模型，没跑 judge）：数字一致的 recall 从 40% 到 67%。**

| 论文 | gold | 现在的 prompt | 新做法 | comparator 写得笼统：现在 | 新做法 |
|---|---|---|---|---|---|
| Week 2 #19 | 70 | 28（40%） | 49（70%） | 35 / 47 | 0 / 150 |
| Week 2 #03 | 29 | 17（59%） | 21（72%） | 0 / 35 | 0 / 45 |
| Week 2 #16 | 23 | 4（17%） | 12（52%） | 1 / 5 | 0 / 17 |

新做法 = 原 prompt + label 规则 + 完整性规则 + 每篇一张 study context 卡片 + 表格修复。
具体文字和待定事项在 `patches/0002-extraction-prompt-and-context.md`。三篇的抽取费用：现在 $0.76，新做法 $1.35。

## 还没解决 / 需要决定

- gold 里的非癌症结局算不算？这决定完整性规则要不要保留"非癌症也要抽"。
- 128 条只在图、附录里的数字，文字 pipeline 拿不到，需要另外的办法（读附录文件、读图）。
- Haiku 每条 claim 要写 1,000–1,500 个输出 token，大表格一次调用写不完；要么把表格切小，要么换紧凑的输出格式。
- 新 label 不再是原文的逐字引用，verifier 也要拿到 study context，否则可能判为 unsupported（没测）。
- 重复抽取的 claims 有 46 条留在了筛选后的结果里，会让 claim 数虚高。

## 文件

| 文件 | 内容 |
|---|---|
| `results/extraction_vs_gold_20261118.xlsx` | 汇总报告：每篇汇总、gold 逐条、pipeline 多出来的、标签对比、CI 检查、试跑 |
| `results/gold_vs_pipeline.csv` 等 | 上面各张表的原始数据 |
| `results/pilot/` | 试跑的原始输出（`pilot_calls.jsonl`）、study context 卡片、评分 |
| `patches/` | 表格 bug 的补丁；prompt 改动说明 |

## 重跑

```bash
cd "<repo>/experiments/extraction-qa"
P=~/living-evidence-work/fidelity-v3-20261027/payload
python3 -I ci_check.py "$P" results curated_claims
python3 -I gold_compare.py "$P" results "../Week 1 5/Week1_5_MSZ.xlsx" "../Week 2 20/Week2_20_MSZ.xlsx" "../Week 2 20/Week2_15_20_MSZ.xlsx"
~/.venvs/living-evidence/bin/python label_judge.py results
python3 build_report.py results results/extraction_vs_gold_20261118.xlsx
```

试跑需要新分支代码（已解压在 `~/living-evidence-work/code-unified-20261027/`）：

```bash
R=~/living-evidence-work/code-unified-20261027/living-evidence-extract-review-unified-workspace-20261027
PYTHONPATH="$R/src" ~/.venvs/living-evidence/bin/python prompt_pilot.py "$P" results/pilot 42389160 39796706 41257737
python3 -I pilot_eval.py results/pilot "../Week 2 20/Week2_20_MSZ.xlsx" "../Week 2 20/Week2_15_20_MSZ.xlsx"
```

相同请求的已有成功缓存可复用；新请求或未缓存的失败重试仍可能收费。本次最终工作版本的验证另提供 `replay_working_pilot.py`，它禁止网络并在 cache miss 时停止。
