# Full-text acquisition and protocol-driven extraction

This working copy extends the 2026-10-27 unified workspace. The engineering pilot and its source/code manifests are in `../extraction-qa/results/full_pipeline_20261127/`.

## Full-text acquisition

The extraction page has a separate **Find full text** action. It does not require an extraction-model key or create claims. The CLI equivalent is:

```bash
PYTHONPATH=src python -m living_evidence.tools.schema.cli acquire-fulltext \
  --store /absolute/path/to/store --config /absolute/path/to/config.json
```

Repeat `--study-id s_...` to retry selected studies. Omit it to check all accepted studies. OpenAlex is enabled by the production CLI/UI independently of `unpaywall_email`. Unpaywall uses the contact email in that configuration. Landing-page candidates pass through the existing document/identity/license checks.

`fulltext/acquisition.json` is the latest run receipt; its counts describe that run's scope. `fulltext/status.json` merges the latest per-study checks from acquisition and extraction, preserving diagnoses outside a selected retry. Immutable run records remain under `_audit/runs/`. Finding a source leaves it pending extraction; it does not mark extraction complete. A download/access failure remains an unresolved source.

## Protocol and cache behavior

Extraction reads the saved protocol scope unless an explicit caller scope is supplied. Extractor and reconciliation prompts are domain neutral. The paper's `outcome.is_primary` is independent of `claim_relevance`: a paper-primary result can be outside a project's protocol.

Model, prompt, scope, title, study type, chunking configuration, and rendered source content identify extraction results. A real extractor with no saved signature, a changed recipe, or changed rendered text triggers re-extraction. A successful study commit saves the new signature. Human review overlays retain their existing handling.

Normalization maps a source label using its dimension and vocabulary; it does not decide whether a claim belongs in the protocol. The generic normalization prompt removes the former fixed GLP-1/cancer task description.

The JATS renderer now includes tables outside `body`, including `floats-group`. Original source files are unchanged.

## Test boundaries and remaining work

The three-paper pilot runs dual extraction, reconciliation, dual source verification with a disagreement judge, and curation. Its candidate snapshot is immutable. Later source-status and cache-upgrade fixes in this working copy are checked separately and by cache-only replay. The paid experiment keeps identical model/output limits across arms; it is a bundle comparison, not an isolated prompt experiment or exact replay of historical provider defaults.

Observed claim-level relevance errors remain: a model can broaden a cancer protocol to general thyroid outcomes or all-cause mortality. Source verification does not validate protocol eligibility, and curated counts are not accuracy estimates. These outputs require scope review before scientific synthesis.

Not included: automatic persistent retry scheduling, Europe PMC integration, supplementary-file/image extraction, the 11/18 study-context-card experiment, production deployment, or formal gold-standard evaluation. MD review and the completed/adjudicated gold set are prerequisites for the planned accuracy evaluation.
