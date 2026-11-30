# 全文获取、protocol 泛化与三篇工程对照

日期：2026-11-27。代码位于 `../../../living-evidence-next/`；原 10/27 代码和 109 篇项目未覆盖。六个 worker 均已结束；新方案三篇正常完成，旧方案一篇因 reconciliation 截断使用降级结果。

## 已实现的修改

| 项目 | 旧行为 | 当前工作版本 |
|---|---|---|
| 全文获取入口 | 获取与抽取耦合，不便单独重试 | UI 的 Find full text 和 CLI acquire-fulltext 可独立运行，不消耗模型费用 |
| OpenAlex | 落地页没有接入现有 PDF 发现流程；受 Unpaywall 配置路径影响 | 独立启用，落地页接入共享发现与文档校验流程 |
| 来源状态 | 单次回执可能覆盖后续成功或丢失 subset 外诊断 | 逐篇合并最新状态，保留每次审计和不同来源的失败原因 |
| PDF 链接解析 | 抓取 localhost 错链；漏掉明确 PDF 类型的 /download 链接；相对地址基准可能错误 | 拒绝无效地址，识别无 .pdf 后缀的明确 PDF 链接，按最终 URL 与 HTML base 解析 |
| 抽取主题 | extractor/reconciliation/normalization 中有 GLP-1 与癌症固定描述 | 使用当前 protocol；主题变化无需改这类系统 prompt 的固定疾病文字 |
| 编码口径 | 容易混同论文主要结局与项目相关性 | 论文 primary/secondary 和 protocol relevance 明确独立；normalizer 按原 label 与词表映射 |
| 已抽取项目升级 | 旧 study 可能在检查新 prompt/cache 之前被跳过 | 模型、prompt、protocol、分块、标题/类型或渲染正文变化触发重抽 |
| JATS 表格 | 仅处理 body 内表格 | 恢复 floats-group 等 body 外表格；51 篇 XML 中 11 篇恢复共 32 张表 |

Unpaywall 已用用户提供的邮箱配置。最终三篇重试下载到 **1 篇候选 PDF**，但其文件内缺 DOI/PMID，标题完全匹配仍不足以通过当前自动身份门槛，因此 **新增自动校验可用全文为 0/3**。另两篇为无可用文件与 HTTP 403。详见 [最终获取实测](../fulltext_recovery_final_20261127/report.md)。原始快照仍为 57/109 篇有可用来源，候选文件另存待人工确认；未批量重取剩余 52 篇。

## 三篇最终结果

计数写作 raw / curated，仅表示系统产出与现行筛选数量，不表示正确或独立的估计数量。

| PMID | 旧方案 raw / curated | 新方案 raw / curated | 运行情况 |
|---|---:|---:|---|
| 42389160 | 17 / 9 | 38 / 37 | 两臂均完整完成 |
| 39796706 | 70 / 69 | 175 / 137 | 新方案正常；旧方案有一次 judge 截断并降级 |
| 41257737 | 46 / 43 | 60 / 57 | 两臂均完整完成 |

两臂模型实际费用合计 **$17.3867**；未知费用调用 0。新方案三篇均无截断、无解析失败、无 verifier 技术失败，所有计划 chunks 与逐条核验都完成。旧方案 39796706 的截断没有被当成完整响应，最终状态保留为 completed_with_issues。

详细逐阶段计数、模型、输出上限、费用与 hash 见 [机器报告](comparison.md) 和 `comparison.json`。

## 对照保持相同的部分

三个 PMID 为 42389160、39796706、41257737，对应原先 Week 2 #16、#19、#03。两臂使用相同原始 source bytes、同一当前癌症 protocol、相同两种抽取/核验模型和 reconciliation/disagreement judge、相同分块参数、相同 curation policy。每条请求、原始响应、成本和代码/source hash 均保留。

两臂的输出上限统一为抽取 64,000、reconciliation 64,000、verification 2,000。这是本次对照条件，不是历史 provider 默认参数的原样复现。每臂每篇各跑一次，不估计模型随机性。

完整流程的范围是 **dual extract → reconcile → dual verify/分歧 judge → curate**。本次未做 normalization/dashboard 的实时验收，也未执行 MD/gold 正式评分。11/18 的 study-context 卡片方案未合入本轮。

## 对照不同的部分及解释边界

Candidate 包含表格恢复、通用 protocol prompt 和缓存隔离，属于组合修改。39796706 渲染输入从 28,468 字符增加到 44,024；另外两篇渲染文本完全相同。产量差异不能一律归因于表格修复，也不能归因于单一 prompt 句子。

付费运行使用已冻结的 candidate，避免运行中代码漂移。最终工作版本另补了旧项目签名迁移、逐篇状态合并和 URL 检查；这些不改变本次 fresh-store 的模型提示词，另做离线测试及纯缓存回放验证。具体身份见 `manifest.json`、`change_manifest.json`、`render_comparison.json`。

## 已发现、仍需处理的证据问题

**protocol 硬编码移除，不等于 scope 判断已经可靠。** 两臂都出现一般甲状腺疾病、全因死亡被标记 protocol_specific 的现象。模型收到的 scope 是正确的，但会自行扩大结局范围。这是既有语义缺口，不能根据单次对照判断是否由泛化修改引入。

例如 baseline 42389160 的 9 条 curated 中仅 2 条 outcome 是 thyroid cancer，其余 7 条为一般甲状腺结局或全因死亡；同篇定量 hypothyroidism 与死亡结果却被排除为 out_of_scope，显示标签不一致。Candidate 也出现以“GLP-1 治疗的一般健康结局相关”为由保留死亡结果。

Verifier 检查原文支持，不检查 protocol 纳入。`verified` 和 `curated` 都不能直接解读为科学质量合格。另有 thyroid cancer 定性结果获 verifier 支持却因 invalid_source_anchor 被剔除，需核对原文跨度；暂不认定是误删。

下一轮优先用这些真实误判作负例，强化逐 claim 的 population/intervention/comparator/outcome/design 条件校验，防止仅因药物相同就认定相关；对照检查 paper primary/secondary、效应量类型、比较方向、亚组/时间窗、重复与 source anchor。不能把癌症词表再写死回平台。

41257737 的 curated 中，finding.value 非空的条数从 22 到 31，但主分析胰腺癌 HR 1.031 [0.952, 1.116] 在两臂都保留了两条，analysis_id 或文字不同。因此这不是 22→31 个独立效应。候选版新增了独立的早期 30–210 天 composite HR 1.216 [1.126, 1.313]；旧版只在其他 claim 的引文中带到该数值。这是可人工核对的抽取差异，不是已通过 gold 的新增正确率。

可核对条目：[早期 composite](candidate/41257737/store/curated_claims/c_28ca5f954f.json)、[胰腺癌表格条目](candidate/41257737/store/curated_claims/c_54a637210e.json)、[同一估计的正文条目](candidate/41257737/store/curated_claims/c_69dbd3be38.json)。

上述 composite 包含急性胰腺炎、慢性胰腺炎和胰腺癌；即使该数值抽对，也不能直接作为单独的胰腺癌 HR 纳入分析。

## 离线与界面验证

最终工作代码 **1,258 项测试通过，3 项 deselected**：两项已在原版本复现的失败（dashboard CLI 旧 fidelity tab 断言、checkpoint preview 的 normalize 文字断言）以及一项网络 smoke；7 条依赖弃用 warnings。新增获取流程另有上述真实网络实测，界面已检查到 0/3 来源、三种诊断与独立获取按钮。合并 patch 在原代码上 dry-run 成功。

最终交付版本还完成了三篇 fresh-store **纯缓存回放**：643 次请求全部命中缓存，0 次联网、$0 新费用；raw/curated 科学字段、claim IDs、筛选决定、阶段计数及原文 hash 均与冻结 candidate 一致。Python 源码 SHA 为 `183c2dca55da847e01dbcde94a180404d7239936ba7ac3ba8ad43d7ef9945fe8`。见 [最终回放报告](../final_working_replay_20261127_final/replay_summary.md)。这验证实现一致性，不验证科学正确性。

## MD 与 gold 返回后的正式评估

补齐并裁决 gold 后冻结评估集与 protocol，明确哪些结局属于分母；按效应量、PICO、比较方向、分析集/时间窗进行一对一匹配，禁止同一条模型结果重复计中。分别报告全文可得性、抽取漏失、scope 误分类、核验/anchor 筛选损失、重复、成本与失败率。

历史 45% 及 40%→67% 是宽松数值匹配结果，不能继续称严格 recall。三篇已经用于开发，只能作工程诊断；正式准确率需要补齐、裁决后的 gold 和明确的独立评估安排。

当前尚未实现定时重试队列、Europe PMC 新适配器、自动附录/图像抽取或 study-context 卡片，也未进行生产部署。

## 下一轮抽取的工程计划

先在开发集解决 scope、估计身份和输出体积，再扩大运行。通用 scope 规则须同时检查 protocol 已限定的 P/I/C/O/设计条件；未限定的维度不应擅自加限制。论文-primary 但 protocol 外的结局不能纳入；论文-secondary 但命中 protocol 的结局可以纳入。混合结局不能把整个 composite 的 HR 直接当作癌症分量的 HR；定义不足时进入 uncertain/人工复核。用另一个非癌症 protocol 做交叉测试，确保没有换一种形式写死癌症。

以源文中的比较、分析集/亚组、时间窗、效应量及分析设定确定独立估计，再处理表格/正文复述；不能只因数值相同就去重，也不能只因 analysis_id 文字不同就保留重复。新增 study-context 卡片前，同时验证 verifier 对展开标签和原始引文的处理。

本次 ledger 显示 reconciliation 是主要瓶颈：candidate 39796706 的 5 次 judge 请求延迟合计约 23.18 分钟、费用约 $3.5125（同一 worker 顺序请求；不是六个 worker 的总 walltime）。最大一次完成输出为 61,247 tokens，约占 64,000 上限的 95.70%；输入也达约 10 万 tokens。旧方案同篇一次输出达到 64,000 后被拒绝并降级。下一轮需用按表/行分块与紧凑的估计记录减少重复研究级字段，并确认没有丢行、合并不同分析或丢失来源跨度；保留截断即失败的测试门槛。

逐 claim verification 可考虑有界并行，但必须保留相同请求、逐条收据、分歧 judge、失败归因和最终提交门槛，单独做等价性与限流测试后再启用。本轮没有中途改变调用顺序或并发策略。
