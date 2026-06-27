---
tags: ["development", "glp1", "evidence-synthesis", "build-spec", "y2026"]
created: 2026-06-14T18:05
updated: 2026-06-14T18:05
status: development
title: GLP-1 Living Evidence Synthesis — Build Spec v1
---

## Summary

Technical build spec for the v1 prototype of the **GLP-1 Living Evidence Synthesis** system, derived from the locked design-of-record ([[2026-GLP-1-Evidence-Synthesis-Design-v0]]) via a `/brainstorming` session on 2026-06-14. The design phase is closed and not re-litigated here; this document makes the **build** concrete: a phased plan (P0–P5), the two-layer codebase split with module boundaries and interfaces, the Markdown store schema, the BioPortal-backed canonical-question normalizer, the table-first dashboard, and a recorded roadmap. The system is a standalone GitHub repo (working name **`living-evidence`**) in `~/workspace/`, outside the Obsidian vault.

**Status (2026-06-14):** brainstorming complete. Build-shaping decisions locked (ontology = BioPortal + cache; find-first phase order; per-step agent interfaces; dual import+CLI tool surface; simple LLM-judge baseline reusing existing skills; comprehensive judge on roadmap). Next step: `/writing-plans` for **P0 only** (one phase at a time). This spec lives in the vault next to the design-of-record; P0 copies it into `living-evidence/docs/specs/`.

## Update Log

| Date | Update / Decision |
|------|-------------------|
| [[#2026-06-14]] | **Build spec created from `/brainstorming`: phases reordered find-first; BioPortal normalizer; dual import+CLI tool surface; pi/OpenRouter agent backends; simple-judge baseline + comprehensive-judge roadmap.** |

## Scope (v1)

- **Anchor domain:** GLP-1 receptor agonist (GLP-1 RA) and cancer, broadly — incident cancer risk, cancer-specific outcomes/mortality, and outcomes in cancer patients (immune checkpoint inhibitor context included but not sufficient). Several canonical questions, not one. Feeds EVOLV-ICI.
- **Volume:** ~20–40 studies across all three tiers (trials / real-world evidence (RWE) / preclinical).
- **End-to-end target:** find → digest → extract → normalize → md store → table-first dashboard with the mismatch column populated.
- **Deferred to v2 (unchanged from design):** graph database, knowledge-graph (KG) view, translational evidence ladder, multi-domain corpus beyond cancer, agent-framework re-platform, Core Outcome Measures in Effectiveness Trials (COMET) outcome enrichment.

## Phases

Find-first sequence. Each phase is its own spec → `/writing-plans` → build cycle.

| Phase | Name | Ships | Exit criterion |
|---|---|---|---|
| **P0** | Schema spine | Repo scaffold, two-layer skeleton, md schema for study/claim/canonical-question, md reader/writer (`mdio`), schema validator, folder layout, git conventions, dual import+CLI surface stub. No network, no large language model (LLM). | Hand-author a study + claim + question md → validate → read back round-trip. |
| **P1** | FIND + DIGEST | PubMed + ClinicalTrials.gov adapters; cross-source dedup → `work` node; digest (full-text → abstract fallback, Methods/Results segmentation); `citation_verify` gate on every identifier. | Run find over the cancer slice → produces a deduped, citation-verified candidate queue of `work` nodes. |
| **P2** | EXTRACT | Study-type classify (routes frame + risk-of-bias (RoB) tool); tier-field extraction with structured-output schema validation; claim decomposition (per `outcome × population`); simple extraction/finding LLM-judge reused from `/lit-extract` + `/lit-search`. | Found studies → validated study + claim md files, every extracted field carrying a quote span + confidence. |
| **P3** | Normalizer + mismatch (the crux) | BioPortal client + local cache; facet normalizers (drug→RxNorm/ATC, population→MeSH/SNOMED, outcome→MeSH/SNOMED); deterministic facet-tuple key → canonical-question nodes + auto-merge; mismatch facet-distance computer (5 sub-axes); human review queue for new question assignments + low-confidence + judgment fields. | Claims land on shared canonical-question nodes; mismatch fields populated; preclinical falls back to provisional label nodes in `_queue/`. |
| **P4** | Table dashboard | Build step: md store → JSON → standalone static table view; filter by any facet + mismatch verdict; mismatch column populated. | The v1 "aha": trials + RWE + preclinical visible on the same canonical question at different translational distances. |
| **P5** | Living / incremental | Watermark pulls per source; scheduled refresh (launchd/cron); versioned `work` node + supersede logic; git event-log conventions; re-extraction triggers (schema evolves, or full text replaces abstract). | New studies ingested incrementally; re-ingest supersedes prior claim records with version bump. |

**P0–P4 = a working demo on the cancer slice. P5 makes it living.**

## Architecture

### Two-layer split (portability is a hard requirement)

- **Layer 1 — `tools/` (framework-agnostic Python):** everything deterministic or an API client. Pure, importable, unit-testable, no LLM dependency. **Every tool module is exposed BOTH as importable Python AND as a thin CLI (argparse, JSON in / JSON out)** — the `citation_verify` pattern. This makes portability language-agnostic, not just framework-agnostic.
- **Layer 2 — `agent/` (swappable orchestration):** every step requiring intelligence sits behind an interface in `agent/interfaces.py`. Sequencing of steps is deterministic glue in a runner; the intelligence steps are the only swappable surface.

### Folder layout

```
~/workspace/living-evidence/
  pyproject.toml
  config.example.json          # bioportal_api_key, ncbi_api_key, openrouter_api_key, model ids
  docs/specs/                  # per-phase specs (this spec copied here at P0)
  src/living_evidence/
    tools/                     # LAYER 1 — pure, import + CLI
      sources/   pubmed.py  clinicaltrials.py  dedup.py
      digest/    fetch.py   gate.py            # gate wraps citation_verify
      schema/    models.py  validator.py  mdio.py
      normalize/ bioportal.py  facets.py  canonical.py
      mismatch/  compute.py
      dashboard/ build.py  static/
    agent/                     # LAYER 2 — swappable
      interfaces.py            # abstract contracts for intelligence steps
      claude_code/             # current impl: CC dynamic workflows / skills
  store/                       # md data store, git-tracked (git = versioning + event log)
    studies/   claims/   questions/   _queue/
  tests/
```

### Agent layer — per-step interfaces

Interfaces are **per-intelligence-step single calls** (not coarse pipeline calls), each one bounded LLM call → structured output → validated object. Finer granularity = cheaper backend swap.

```
classify(study_text)            -> study_type code            # routes frame + RoB tool
extract(text, frame, schema)    -> tier fields                # each field {label, code, quote, confidence}
propose_facet_label(facet_text) -> candidate label/code       # normalize step; BioPortal-validated
judge(field, quote)             -> confidence / in-scope / flag
```

**Backends:**

| Backend | Status | Drives tools via |
|---|---|---|
| Claude Code dynamic workflows / skills | now (v1) | import or CLI |
| Python + OpenRouter loop | near-term standalone | import (least friction — tools are Python; reuse `/lit-extract` `_openrouter_call.py`) |
| `pi` harness ([earendil-works/pi](https://github.com/earendil-works/pi), TypeScript) | optional later | shell out to tool CLIs (JSON) |

`pi` is TypeScript, so it cannot import the Python tools — it drives them through the CLI surface. This is the reason the dual import+CLI surface is a P0 requirement.

### Two LLM-judge roles (distinct)

1. **Extraction/finding judge** — "Is this field correctly extracted, quote-grounded, in-scope?" The `/lit-extract` extractor+judge pattern + `/lit-search` screening reconciliation. **Reused in v1 as the baseline** — this is the `judge()` interface step. Simple but real.
2. **Clinical-adjudication judge** — `rob_rating`, `grade_certainty`, unstated intercurrent-event-strategy detection. **v1: human-flagged `null`, never LLM-filled.** Roadmap: comprehensive LLM-as-judge with human-in-loop oversight.

## Markdown Store Schema

Three interlocking node types. Provenance rail baked in: every extracted field is `{label, code, quote, confidence}`; a `null` field is a signal, not a failure. Every identifier passes `citation_verify` before it lands.

### `store/studies/<work_id>.md` — versioned work node

```yaml
node_type: study
work_id: w_<hash>                 # stable across versions/sources
study_type: rwe.retrospective_cohort   # taxonomy code → routes frame + RoB tool
study_system: human               # human | in-vivo | in-vitro | in-silico
venue_type: peer-reviewed-journal # + preprint | conference-abstract | trial-registry | secondary-reanalysis
peer_review_status: peer-reviewed
report_completeness: 0.8          # derived: null-field density (sparsity = maturity signal)
identifiers: {pmid: ..., doi: ..., nct: ...}   # each citation_verify-passed
sources:                          # cross-source dedup members (find stage)
  - {venue: journal,  id: "pmid:...", date: ...}
  - {venue: preprint, id: "doi:...",  date: ...}
year: 2024
version: 1
superseded_by: null
provenance: {fetched: full-text|abstract, retrieved_at: ...}
claims: [c_..., c_...]            # child claim ids
```

### `store/claims/<claim_id>.md` — grain = outcome × population

```yaml
node_type: claim
claim_id: c_<hash>
work_id: w_<hash>                 # parent study
frame: PICO+estimand              # routed by study_system
# L1 question — every field {label, code, quote, confidence}; null = signal
intervention: {label: semaglutide, code: "ATC:A10BJ06", quote: "...", confidence: 0.9}
comparator:   {label: placebo, code: "...", quote: "...", confidence: 0.8}
outcome:      {label: incident CRC, code: "MeSH:D015179", level: clinical, quote: "...", confidence: 0.9}
population:   {label: T2D adults, code: "MeSH:D003924", quote: "...", confidence: 0.9}
estimand:                         # human comparative only
  intercurrent_event_strategy: null   # null = SIGNAL (unstated) → human flag
  time_zero: ...
  causal_contrast: ITT|per-protocol
# L2 design
rob_tool: ROBINS-I                # routed by study_type
rob_rating: null                  # JUDGMENT → human queue in v1
# L3 data asset (FDA fit-for-purpose)
data_asset: {relevance: ..., reliability: ..., source: claims|EHR, linkage: ...}
# L4 finding
finding: {effect: HR, value: 0.85, ci: [0.70, 1.03], direction: protective, quote: "..."}
# L5 certainty + mismatch
grade_certainty: null             # JUDGMENT → human queue
answers: [q_<hash>]               # canonical-question node(s)
mismatch:                         # vs the canonical question answered
  population: 0.0
  intervention: 0.0
  comparator: 0.4
  outcome: 0.0
  study_system: {khoury: T3}
  flags: [unstated_intercurrent_event_strategy]   # judgment items surfaced, not scored
```

### `store/questions/<question_id>.md` — canonical question (first-class node)

```yaml
node_type: canonical_question
question_id: q_<hash>             # = deterministic hash of the facet-code tuple below
key:                              # the tuple that auto-merges duplicates
  population: "MeSH:D003924"
  intervention: "ATC:A10BJ06"
  comparator: "..."
  outcome: "MeSH:D015179"
  study_system: human
label: "Semaglutide vs placebo on incident colorectal cancer in T2D adults"  # LLM, human-reviewed
status: validated|provisional     # provisional = sitting in _queue
answered_by: [c_..., c_...]
```

## Canonical-Question Normalizer (P3 crux)

- **`tools/normalize/bioportal.py`** — BioPortal REST client (`bioportal.bioontology.org`), one API key (`bioportal_api_key` in vault `config.json`), local cache layer mirroring `citation_verify`'s `cache.py`. Resolves MeSH, SNOMED CT, RxNorm, ATC, MedDRA via the `ontologies=` filter.
- **`tools/normalize/facets.py`** — maps an LLM-proposed facet label to a controlled code through BioPortal; deterministic.
- **`tools/normalize/canonical.py`** — `question_id` = deterministic hash of the normalized facet-code tuple. Same codes → same node → auto-merge. Preclinical (no clean code) → provisional node keyed on LLM label, parked in `store/_queue/`.
- **Note:** COMET core-outcome-sets are not a BioPortal ontology → v1 codes outcomes against MeSH/SNOMED in BioPortal; COMET enrichment is a roadmap item.
- **Merge tightness** is a tuning problem (too loose → near-duplicate nodes; too tight → distinct questions collapse) — surfaced via the human queue, tuned during P3.

## Mismatch Model

Per design-of-record ([[2026-GLP-1-Evidence-Synthesis-Design-v0]] → Mismatch Model): mismatch = Grading of Recommendations Assessment, Development and Evaluation (GRADE) indirectness, decomposed into 5 deterministic facet-distance sub-axes (population / intervention / comparator / outcome / study-system). Study-system distance tagged via the Khoury T0–T4 translational spectrum. Deterministic distances computed fully; judgment fields flagged for human review, never adjudicated solo in v1. `tools/mismatch/compute.py` implements the deterministic axes.

## Dashboard (P4)

- **`tools/dashboard/build.py`** — reads the md store, emits a single JSON data file.
- **`tools/dashboard/static/`** — standalone static HTML/JS table view (no server required; portable). Table-first, redesigned from scratch (NOT reusing `/kb-vis`).
- Claim-grain rows; filter by any facet + mismatch verdict; **mismatch column populated** (the headline v1 surface).
- KG view + translational evidence ladder are v2.

## Roadmap (recorded)

1. **Comprehensive LLM-as-judge** — beyond the v1 simple extraction/finding judge: multi-perspective / adversarial verification of extractions, AND extension into clinical-adjudication fields (`rob_rating`, `grade_certainty`, unstated-estimand detection) with human-in-loop oversight.
2. **Standalone agent backend** — Python + OpenRouter loop first; optionally `pi` (TS) via tool CLIs.
3. **Graph database** — Kuzu/Neo4j when scale demands (md + git sufficient for v1).
4. **KG view + translational evidence ladder** — the v2 dashboard surfaces.
5. **Multi-domain corpus** — beyond GLP-1-and-cancer.
6. **COMET outcome enrichment** — once outcomes need core-outcome-set coding beyond MeSH/SNOMED.
7. **Extraction-schema expansion (do immediately after P2 MVP)** — the v1 per-claim field set (frame, P/I/C/O facets, finding, estimand, data_asset) is the minimum. Expansion must be driven by a **dedicated literature review of reporting standards and frameworks**, NOT a single framework. Target Trial Emulation (TTE) is one input among several — also survey, at minimum, STROBE and RECORD/RECORD-PE (observational + routinely-collected data), STaRT-RWE (real-world evidence study templates), the ICH E9(R1) estimand framework, CONSORT (trials), GRACE and the ENCePP guide (pharmacoepi quality), and PRISMA-family items for synthesis-tier studies. From that review, derive the union of extractable, evidence-bearing fields — e.g., analytical approach/design, follow-up period, eligibility/grace-period and population nuances, treatment-strategy detail, confounding-adjustment method, and bias/quality descriptors — and reconcile them into the Claim schema. Scope this as a research pass right after the P2 extract MVP lands, before broad extraction runs.

## Open Items

- **Resolved this session:** ontology approach (BioPortal + cache); phase order (find-first); agent interface granularity (per-step); tool surface (dual import+CLI); judge baseline vs roadmap; repo name (working = `living-evidence`).
- **Remaining (tune during build):** exact seed set of cancer-domain canonical questions; in-vitro ad-hoc field set (stabilize before ingesting mechanistic studies); canonical-question merge tightness.

## Notes

### 2026-06-14
#### `/brainstorming` build-plan session
Turned the locked design-of-record into this build spec. Key build decisions: (1) ontology normalization resolves via BioPortal REST + local cache (single key, hosts MeSH/SNOMED/RxNorm/ATC/MedDRA); (2) phases reordered **find-first** (P0 schema spine → P1 find+digest → P2 extract → P3 normalizer+mismatch → P4 dashboard → P5 living); (3) `tools/` exposed as **both importable Python and thin CLI** so future agent backends in any language can drive them; (4) agent interfaces are **per-intelligence-step single calls** for cheap backend swap; (5) agent backends: CC now → Python+OpenRouter → optional `pi` (TS) via CLI; (6) **two distinct judge roles** — simple extraction/finding judge reused from `/lit-extract` + `/lit-search` is the v1 baseline, comprehensive judge (incl. clinical adjudication) is roadmap.
