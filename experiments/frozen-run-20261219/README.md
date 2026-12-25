# Frozen extraction run 2026-12-19（94 篇）— 记录与复算

【Mengshan】Manuscript 里 extraction / source check / fees / test-set 的数字都出自这次 frozen run。这里放的是 checkpoint 的说明、跑这次 run 和打分用的脚本、复算 manuscript 数字的脚本，以及 run 的记录。

## 1. Pipeline code

- Frozen code = commit `a6cc730`（branch `mengshan/extraction-next-20261127`），已于 2026-12-24 merge 进 `dev`（PR #10，`b4ad7d1`，tree 与 `a6cc730` 相同）。
- Models：extractors Haiku 4.5 + Gemini 3 Flash，judge / verify judge / figure reader B 用 Sonnet 4.6（见 `run-record/watch/run_info.json`）。

## 2. Checkpoint bundle（可直接 load）

| Item | Value |
|---|---|
| File | `GLP-1-Cancer-Imported-Checkpoint__extract__v7__20261225T004756.lecp.zip` |
| Size | 132,395,130 bytes |
| SHA-256 | `7b75590fa6d1b17d4b25d649fe2dca06eb07e375db74cca4bf999a12b069e631` |
| Where | Google Drive（链接由 Mengshan 另发）；bundle 含全文（37 篇为 IU library 上传），不要放到公开位置 |
| Content | extract v7：3,565 claims（verified 3,504 / mismatch 36 / unsupported 25），estimate labels 3,565，studies 109（94 有全文） |

extract v7 = extract v6（2026-12-20 02:16Z）+ 之后的 25 条 claim passage re-verification（`_audit/runs/reverify-20261220T023348Z-1a14301c`）+ 2026-12-19 跑过的 label step。v6 少了那 25 条，所以不要用 v6。

Load（在 `dev` 上）：

```bash
living-evidence checkpoint-bundle-inspect <bundle>.lecp.zip --target-store <new-store>
living-evidence checkpoint-bundle-import <bundle>.lecp.zip --target-store <new-store> --project-name <name>
```

Web app 的 checkpoint import 页面只列出 web app 自己 bundle 文件夹里的 `.lecp.zip`：把这个文件放进去（服务器上需要 admin）后，也能从页面导入。Importer 推荐的 next stage 是 fidelity；dev 的新路径是 `code` → `label` → `synthesize`，其中 label 已经在 bundle 里，code / synthesize 还没在这个 store 上跑过。

## 3. 复算 manuscript 数字

```bash
FROZEN_STORE=<new-store> python3 manuscript-numbers/run_numbers.py /tmp/numbers.json
```

结果应与 `manuscript-numbers/numbers.json`（manuscript 用的那份）完全相同；2026-12-24 用导入后的 store 核对过，一致。Imported store 的 spend ledger 是空的，figure reading 的费用从 `run-record/spend_usd_source_store.json` 读。`check_numbers.py <manuscript text>` 检查这些数字是否原样出现在 manuscript 正文里。

不出自这次 run 的数字：coding check（10/27 那次 extraction 的 coding run，Grace 85%）和 screening（Haoran 的数据）。

## 4. Test-set 打分

- 规则：`scripts/scoring_plan_test_set_20261219.md`；lock 记录：`scripts/test_lock_record_20261219.json`。
- `scripts/gold_sets.json` 记录每篇 paper 用哪个 gold sheet。Annotation xlsx 不在 repo 里：把 `LE_GOLD_ROOT` 设为放 `Annotation/` 的那个 "Living Evidence" 文件夹。
- `gold_match_strict.py --store <store> --set dev|test --out <dir> --claims verified --src <repo>/src`；test set 需要 `--unblind-test`。Week 1 的 fifth-reader 分析用 `w1_fifth_reader.py`，main-outcome-only 用 `main_only_score.py`，paper-level 用 `paper_level_recall.py`。
- Manuscript 用的打分结果在 `run-record/scoring/`（`test_all_20261219/summary.md` 是总表；`strict_dev_baseline_20261217/` 是 dev 的 baseline）。

## 5. 文件夹

| Path | 内容 |
|---|---|
| `scripts/frozen_run.py` | run supervisor（pause rules、canary、`redo`、`replay`）；`test_frozen_run.py` |
| `scripts/reverify_claims.py` | 对指定 claim list 重新 verify（2026-12-20 的 25 条用的就是它） |
| `scripts/printed_numbers_audit.py` | 列出 CI 没印在全文里的 verified claims（final store：0 条） |
| `scripts/gold_match_strict.py`, `ci_check.py`, `w1_fifth_reader.py`, `main_only_score.py`, `paper_level_recall.py`, `field_agreement.py` | 打分脚本 + tests |
| `manuscript-numbers/` | `run_numbers.py` → `numbers.json`，`check_numbers.py`，`figures.py` / `fig3.py`（画 figure） |
| `run-record/watch/` | supervisor log、`status.json`、`progress.jsonl`（每篇一行）、`run_info.json`（commits、限额、re-verify 记录）、canary 和 redo 的记录 |
| `run-record/*.json` | `read_figures_result.json`、`extract_result_6.json`（最后一次 extract 调用的结果）、`label_result_20261219.json` |
| `run-record/audits/` | interval-not-printed 清单、re-verify 前后按 paper 的变化、verified → not verified 的 17 条人工核对 |
| `run-record/dev/` | 5 篇 dev paper 的 re-check 打分 |

脚本里的默认路径（`~/living-evidence-work/...`）是跑这次 run 的那台电脑上的路径；在别的电脑上用 `--store`、`--src`、`FROZEN_STORE`、`LE_GOLD_ROOT` 指定。API key 所在的 `config.json` 没有放进来。

## 6. 不在 git

| Item | Why | Where |
| --- | --- | --- |
| Frozen store 本身（claims、全文、audit） | 含全文，约 0.5 GB | 上面的 checkpoint bundle（Google Drive） |
| Test paper 的逐行 gold 对比（`strict_gold_estimates.csv`、`strict_gold_columns_without_estimate.csv`、`field_agreement_rows.csv`、`field_agreement_to_review.csv`、`main_only_rows.csv`、`answers_cache.jsonl`） | 含 test paper 的 gold annotation（同 `experiments/README.md` 的规则）；`run-record/scoring/` 只留 summary 和 pipeline 一侧的 claims | Mengshan 的电脑，`extraction-qa/results/test_all_20261219/`、`test_first5_20261219/` |
| Annotation xlsx（gold sheets） | 标注原件 | 团队的 annotation 文件夹；用 `LE_GOLD_ROOT` 指过去 |
| `config.json` | 含 API key | Local only |
| Manuscript / Supplement 的 Word 文件 | 稿件 | Mengshan 的电脑 |
