# 最终全文获取实测

日期：2026-11-27。使用最终 working code、用户指定的 Unpaywall 联系邮箱和独立测试 store；未修改原 109 篇项目，未调用模型。

| PMID | 最终状态 | 结果 |
|---|---|---|
| 40716637 | oa_landing_only | Unpaywall/OpenAlex 检查落地页后仍无可用文档 |
| 42202888 | access_denied | 已发现公开仓库 PDF，但服务器返回 HTTP 403 |
| 39033874 | identity_ambiguous | 合法公共 PDF 下载成功；标题完全匹配，但文件中未找到 DOI/PMID，保留为待身份确认 |

**新增下载到的候选 PDF：1 篇；新增自动校验可用全文：0 篇；模型费用：$0。** Unpaywall 与 OpenAlex 下载的是同一论文的候选文件，不能算两篇。原快照仍为 57/109 篇有可用来源；本次没有批量重跑其余 52 篇。

39033874 的首次失败有两层原因：页面的 `citation_pdf_url` 错指 localhost；同页另有明确 `type="application/pdf"` 的合法 `/download` 链接，却被旧 parser 的 `.pdf` 后缀条件漏掉。最终版本支持明确 PDF 类型的无后缀链接，并按真实重定向后的 URL 与 HTML base 解析相对路径。没有猜改域名或放松 DOI/license 校验。

候选 PDF 保存在 [下载文件](_audit/runs/acquire-fulltext-20261127T232025Z-d3c65d06/fulltext-candidates/s_81c3486ee9-doi-1.pdf)。原始仓库页和下载地址由本次审计记录保留；两个独立来源均返回目标 DOI，自动身份检查记录 `title_similarity=1.0`、`title_header_coverage=1.0`、无 identifier conflicts，但 PDF 内没有 exact identifier match，所以 `extraction_allowed=false`。这份文件可交给 MD/人工核对版本、作者和目标研究后再纳入。

完整证据：`fulltext/acquisition.json`、`fulltext/status.json`、`_audit/runs/acquire-fulltext-20261127T232025Z-d3c65d06/`。之前两次回执保留为历史，不能将其 invalid_source_url 当成此篇最终状态。
