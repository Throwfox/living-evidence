# GLP-1 与癌症 Living Evidence Checkpoint Bundle 说明

## 1. Bundle 身份

| 项目 | 值 |
|---|---|
| Bundle 文件 | `glp1-cancer-normalization-haoran-20261018-bundle.lecp.zip` |
| 负责人 | Haoran |
| Bundle 格式 | `living-evidence-checkpoint` version 1 |
| 来源运行 | 2026-10-01 至 2026-10-02 paired regression run |
| 来源 checkpoint | `downstream_store_with_bioportal/normalize/v8` |
| 导出代码 revision | `fa14edc` |
| 推荐恢复阶段 | `Normalize` |
| Extraction schema | version 4 |
| Bundle 文件数 | 7,382 |
| Payload 大小 | 470,356,357 bytes |
| 压缩包大小 | 约 71.67 MiB |
| Bundle SHA-256 | `e3e13b5e019d297be9b7e76406cc290f5e589f579bf6e263f21bb035c00d7d63` |
| Payload aggregate SHA-256 | `b98d6b746743b426088da6f2001d0be390670fc427cb6fd4d4886e3d516eab2a` |

本 bundle 保存了从筛选后研究队列到 Normalization v8 的完整可恢复状态，包括研究记录、经身份验证的全文、claims、claim hierarchy、evidence anchors、normalization 结果、运行审计、completion report 和恢复所需的状态信息。

## 2. 当前进度摘要

**371 条去重文献 → 109 篇筛选纳入 → 56 篇获得可用全文 → 1,663 个 claim estimates → 8,221 个有效 evidence spans → 1,509 个 protocol-specific claims → 1,075 个目前达到 synthesis-ready 条件的 claims。**

当前 Normalization 已达到 technical complete。Completion Gate 保存了 434 个仍需处理的 protocol-specific claims：9 个缺少必要 PICO code，425 个等待 semantic proposal adjudication。处理这些项目并重新通过 Completion Gate 后，可以进入 Canonicalization。

## 3. 端到端数据漏斗

当前 bundle 实际从筛选后的 109 篇研究开始保存。371 到 109 的变化来自上游 screening 历史。

| 阶段 | 输入 | 输出 | 数量变化与含义 |
|---|---:|---:|---|
| Screening | 371 studies | 109 accepted studies | 262 rejected；109 accepted |
| Full-text gate | 109 studies | 56 usable full texts | 53 篇保留未获得可用全文的 disposition |
| Claim extraction | 56 studies | 1,296 claim families | 一项研究可以产生多个研究发现 |
| Claim hierarchy | 1,296 families | 1,625 estimands | 按 population、outcome、contrast、subgroup、time point 和 analysis 展开 |
| Estimate expansion | 1,625 estimands | 1,663 claim estimates | 同一 estimand 可以包含多个具体估计 |
| Verification | 1,663 claims | 1,663 retained claims | verified 1,503；mismatch 27；unsupported 133；technical failure 0 |
| Evidence anchoring | 1,663 claims | 8,221 evidence spans | valid 8,221；invalid 0 |
| Claim relevance | 1,663 claims | 1,509 protocol-specific claims | out-of-scope 143；uncertain 11 |
| Normalization source ledger | 18,301 source field slots | 17,345 attempted fields | missing 908；not applicable 48 |
| Normalization output | 17,345 attempted fields | 12,559 matched；4,781 provisional；5 explicit-unmapped | invalid、unreachable、pending 和 persistence failure 均为 0 |
| PICO coverage | 1,663 claims | 1,662 claims with at least one PICO code | 1,618 claims 的四个核心 PICO 维度齐全；共 6,598 个 coded facets |
| Completion Gate | 1,509 protocol-specific claims | 1,075 ready；434 not ready | 9 个缺少必要 PICO code；425 个等待 semantic adjudication |

数量减少表示阶段门槛的结果。数量增加表示研究内容被展开为多个 claims、estimands、evidence spans 或 field-value instances。各行的统计单位随阶段变化。

## 4. Screening 与全文门槛

上游 screening 共处理 371 条去重研究记录：

- accepted：109；
- rejected：262。

109 篇 accepted studies 构成本次 paired regression 的固定 Extraction 输入。其中 56 篇通过全文身份、访问和使用条件检查，占 51.4%。其余 53 篇在 bundle 中继续保存为 study records：

| Full-text disposition | Studies |
|---|---:|
| Closed access | 28 |
| License ambiguous | 10 |
| Invalid full text | 7 |
| OA landing page only | 6 |
| Access denied | 2 |
| **合计** | **53** |

这 53 篇研究没有产生 extraction claims。56 篇具有 extraction 输出的研究全部使用 extraction schema version 4。

## 5. Claim extraction、hierarchy 与 verification

56 篇可用全文产生：

- 1,296 个 claim families；
- 1,625 个 estimands；
- 1,663 个 contrast-specific claim estimates。

平均每篇可用全文产生约 23.1 个 claim families、29.0 个 estimands和 29.7 个 claim estimates。不同 outcome、intervention–comparator contrast、subgroup、time point 和 analysis 形成独立的结构化 claim instances。

Verification disposition 为：

| Disposition | Claims |
|---|---:|
| Verified | 1,503 |
| Mismatch | 27 |
| Unsupported | 133 |
| Technical failure | 0 |
| **合计** | **1,663** |

所有 claims 及其 disposition 均保留在 store 中，便于审计和后续人工处理。

## 6. Evidence anchoring

1,663 个 claims 共关联 8,221 个 evidence spans，平均每个 claim 约 4.94 个 spans。当前结果为：

- valid evidence spans：8,221；
- invalid evidence spans：0。

早期无法精确锚定的 evidence spans 已经过确定性修复、定向修复和再次验证。

## 7. Claim relevance

Claim-level relevance disposition 为：

| Relevance disposition | Claims |
|---|---:|
| Protocol-specific | 1,509 |
| Out-of-scope | 143 |
| Uncertain | 11 |
| **合计** | **1,663** |

1,509 个 protocol-specific claims 构成 formal synthesis 的候选范围，占全部 claims 的 90.7%。其余 154 个 claims 继续保存在 bundle 中，支持审计、人工复核和其他研究问题。

## 8. Normalization

六个 normalization dimensions 共形成 18,301 个 source field slots：

- 17,345 个有值字段进入标准化；
- 908 个字段 missing；
- 48 个字段 not applicable。

17,345 个 attempted fields 的最终 disposition 为：

| Normalization disposition | Fields | 比例 |
|---|---:|---:|
| Matched | 12,559 | 72.4% |
| Provisional | 4,781 | 27.6% |
| Explicit-unmapped | 5 | 0.03% |
| Invalid | 0 | 0% |
| Unreachable | 0 | 0% |
| Pending | 0 | 0% |
| Persistence failure | 0 | 0% |

4,781 个 provisional field references 包括 4,654 个 proposed references 和 127 个 quarantined proposal references。

### BioPortal 配对运行

有 BioPortal 的配对实验完成 2,528 次可达 lookup：

- grounded to existing local vocabulary：221；
- no match：46；
- ontology concept found but no acceptable local-vocabulary overlap：2,261；
- unreachable：0。

46 个 no-match 与 2,261 个 no-overlap 形成 2,307 条 LLM fallback paths。BioPortal 实验使 matched normalized fields 从 12,315 增加到 12,559，并使需要 semantic adjudication 的 protocol-specific claims 从 570 降至 425。

## 9. PICO 覆盖与 Completion Gate

1,663 个 claims 中：

- 1,662 个至少获得一个 PICO code，占 99.94%；
- 1,618 个具有完整的 population、intervention、comparator 和 outcome 编码，占 97.3%；
- 共保存 6,598 个 coded PICO facets。

PICO coverage 使用四个核心维度。Normalization ledger 还包括 data source 和 confounders，因此两组统计使用不同分母。

1,509 个 protocol-specific claims 的 synthesis readiness 为：

| Completion status | Claims |
|---|---:|
| Ready | 1,075 |
| Missing required PICO code | 9 |
| Semantic proposal adjudication required | 425 |
| **合计** | **1,509** |

Completion Gate 当前状态为 `blocked`，推荐恢复阶段为 `Normalize`。完成 434 个待处理 claims 后，应重新运行 Completion Gate；通过后进入 Canonicalization。

## 10. 导入后的预期状态

经过验证的 bundle import 会：

1. 将 payload 写入一个新的 store；
2. 将 `state.store_path` 更新为目标 store；
3. 在新 store 中建立本地 checkpoint `normalize/v1`；
4. 将 `normalize/v1` 设置为 active checkpoint；
5. 保存来源 bundle、source checkpoint、checksum、检查结果和 continuation decision；
6. 在 Interface 中显示已有 studies、claims、normalization 状态及下一步 `Normalize`。

正式验收导入检查了除重新生成的 `state.json` 以外的 7,381 个 immutable payload files，共 469,393,055 bytes。缺失文件为 0，SHA-256 mismatch 为 0。

## 11. 使用和共享说明

- 本 bundle 是可恢复的数据 checkpoint，可供 CLI 和 Interface 导入功能使用。
- Bundle 包含文章全文或全文派生文件。共享位置应符合文章许可与项目访问政策。
- `.lecp.zip` 为不可变工件。校验 SHA-256 后再导入。
- 导入目标应使用新的 store 路径，以保留来源 bundle 和现有 store。
- 当前恢复目标是完成 Normalization 的剩余裁定并重新运行 Completion Gate。

