# Study-Type Ontology Redesign — Design

> **Status (2026-06-21):** Design approved in discussion. NOT yet implemented. Replaces the flat, fallthrough-based `study_type` tier with a grounded two-level ontology (`study_class` + `study_design`) anchored on MeSH Publication Types (PubMed-native) and NCIT concept codes, so human-molecular and non-research papers stop being mis-bucketed as observational primary evidence.

**Goal:** Classify every study by a standard two-level ontology — a top-level `study_class` (interventional / observational / synthesis / preclinical_human / preclinical_animal / basic_invitro / non_research) plus, for the classes where it changes downstream behavior, a `study_design` subcategory carrying a verified NCIT code — detected PubMed-PublicationType-first with an LLM-judge backstop.

**Why now:** Live review of glp1-cancer surfaced two mis-classifications, both caused by the current design: a human-tissue transcriptomic study (TCGA + flow cytometry, no clinical outcome) and a Cancer Discovery *News & Views* item both classified `study_type: primary` and entered the real-world-data (RWD) observational corpus. The current `classify_design_tier` detects only from PublicationType + a few title regexes and **falls through to `primary`** for anything unmatched; empirically 12 of 14 store studies carry only the generic `Journal Article` PublicationType, so the fallthrough swallows molecular, translational, and news papers into the observational bucket. `primary` is not a real study category — it is the absence of a match.

## Decisions (locked in discussion 2026-06-21)

1. **Two separate specs.** This spec covers ONLY the study-type ontology. The unrelated review-overlay gap (text-facet `field_corrections` for relabeling, not just numeric value/CI) is a SEPARATE spec/plan, authored after this one.
2. **Lean classes + key subdesigns.** All seven top-level `study_class` values, but `study_design` subcategories only where they change downstream behavior (risk-of-bias tool + extractor frame routing): `observational` = {cohort, case_control, cross_sectional, case_report}; `synthesis` = {systematic_review, meta_analysis, narrative_review}; `interventional` = {rct, nonrandomized_trial}. `preclinical_human`, `preclinical_animal`, `basic_invitro`, `non_research` stay flat (no sub-design) for now; finer splits (pharmacovigilance, case_series, ex_vivo/in_silico/organoid) are deferred until the corpus needs them (YAGNI).
3. **PubMed-first, judge-backstop detection.** A deterministic MeSH PublicationType map runs first (free, authoritative when present). Everything it leaves unresolved (bare `Journal Article`, the empirical majority) goes to the LLM judge, which assigns `study_class` + `study_design` from title + abstract. This is where observational subtypes and all preclinical/basic classes get resolved — PubMed almost never tags them.
4. **NCIT crosswalk, verified IDs only.** Each class/design maps to a canonical NCIT concept code (the BioPortal-grounded pattern already used by normalize). IDs are taken from the BioPortal NCIT search at implementation time; an ID that does not resolve to an exact NCIT match is left null, never invented.
5. **`study_class` drives screening; `study_design` drives extraction.** RWD focus re-keys on `study_class` (keep `observational` only). The extractor's RoB-tool + frame routing keys on `study_design`.

## The ontology

`study_class` (top level) and `study_design` (subcategory) with NCIT codes confirmed via BioPortal NCIT search 2026-06-21. `[resolve]` = code to confirm at implementation via the BioPortal client (no exact match in the initial search; never invent).

| `study_class` | NCIT | `study_design` | NCIT | RWD focus |
|---|---|---|---|---|
| `interventional` | C98388 | `rct` | C15417 | excluded |
| | | `nonrandomized_trial` | C93043 | excluded |
| `observational` | C16084 | `cohort` | C15208 | **kept** |
| | | `case_control` | C15197 | **kept** |
| | | `cross_sectional` | C53310 | **kept** |
| | | `case_report` | C15362 | kept (low-weight) |
| `synthesis` | — | `systematic_review` | none (no NCIT concept; MeSH PublicationType is the detector) | excluded |
| | | `meta_analysis` | C17886 | excluded |
| | | `narrative_review` | C42729 | excluded |
| `preclinical_human` | C15862 (Translational Research) | *(flat)* | — | excluded |
| `preclinical_animal` | C93130 (Animal Study) | *(flat)* | — | excluded |
| `basic_invitro` | C15263 (In Vitro) | *(flat)* | — | excluded |
| `non_research` | C223335 (Editorial) / C48678 ref | *(flat)* | — | excluded |

`preclinical_human` = human-derived material or data with no clinical outcome: ex-vivo tissue, patient biospecimen -omics, in-silico/bioinformatic mining of human datasets (e.g. TCGA), patient-derived cells/organoids. Distinct from `preclinical_animal` (in-vivo animal models) and `basic_invitro` (cell lines / molecular / biochemical with no human material).

## Schema change

`Study.study_type: str` is replaced by two fields (both optional/defaulted so legacy JSON loads):

```python
study_class: str | None = None     # one of the 7 top-level classes
study_design: str | None = None    # subcategory where applicable, else None
design_code: str | None = None     # NCIT concept code for the resolved class/design (verified; else None)
```

The legacy flat `study_type` is **kept as a derived read-only alias** (`study_type` property → `study_class` when set, else the migrated value) so existing readers (extractor tier routing, dashboard, generate.py) keep working during transition, mirroring how `grade_certainty` was kept derived when `GradeAssessment` landed.

**Back-compat migration** (read-time, no forced re-extract): a study with only the legacy `study_type` maps `primary → observational` (design None), `case_report → observational/case_report`, `synthesis → synthesis` (design None), `rct → interventional/rct`, and the existing excluded tiers (`narrative_review → synthesis/narrative_review`, `editorial → non_research`). A migration helper normalizes on read; a re-classify/re-extract overwrites with the judge's finer label.

## Detection (two layers)

### Layer 1 — deterministic MeSH PublicationType map (`tools/sources/design.py`)
`classify_design_tier` is replaced by `classify_study(pub_types, title) -> (study_class, study_design, design_code) | None`. It maps the MeSH PublicationTypes PubMed actually emits:
- `Randomized Controlled Trial` / `Clinical Trial[, Phase …]` / `Controlled/Pragmatic/Adaptive/Equivalence Clinical Trial` → `interventional/rct` (the existing `_RCT_PT` set, minus target-trial-emulation which is observational).
- `Meta-Analysis` → `synthesis/meta_analysis`; `Systematic Review` → `synthesis/systematic_review`; bare `Review` → `synthesis/narrative_review`.
- `Case Reports` → `observational/case_report`.
- `Editorial` / `Comment` / `Letter` / `News` → `non_research`.
- The existing synthesis/case/RCT/TTE title backstops are retained.
- **No match (incl. bare `Journal Article`) → returns `None`** (NOT a fallthrough to a real class). `None` means "PubMed did not resolve this — ask the judge."

### Layer 2 — LLM judge backstop (`agent/`)
When Layer 1 returns `None`, the relevance/screening judge is asked to emit `study_class` + `study_design` from title + abstract, constrained to the ontology's controlled values. This already-present judge call (dual-reviewer relevance judge) gains a study-type classification field; a dedicated lightweight classifier is NOT added (YAGNI — the judge already reads title+abstract). Fail-OPEN: if the judge is unreachable or returns an out-of-vocab value, the study is kept with `study_class=None` and `needs_review=True` (a human assigns it), never silently dropped.

## RWD focus integration

`FOCUS_PRESETS` re-keys on `study_class`: `rwd` keeps `observational` only (excludes interventional, synthesis, all preclinical, non_research); `all` keeps observational + interventional + synthesis (excludes only preclinical + non_research — the prior "junk excluded" behavior, now also dropping non-research/preclinical which were previously mis-kept). `resolve_excluded_tiers` / `resolve_focus_name` operate on classes. Code kept and toggleable, as today. The CT.gov trial stream stays gated on the focus name.

## Error handling
- Layer 1 returns `None` (not a guess) for anything PubMed leaves generic; Layer 2 resolves it.
- Judge unreachable / out-of-vocab class → keep study, `study_class=None`, `needs_review=True` (fail-OPEN; never drop on classification failure).
- An NCIT code that does not resolve to an exact match at implementation → `design_code=None`, never invented (consistent with the BioPortal-grounded normalize rule).
- Legacy stores with only `study_type` migrate on read; a store is never rewritten implicitly — re-classify is an explicit re-run.

## Testing (TDD, offline fixtures)
1. `classify_study` maps each MeSH PublicationType to the right (class, design) — RCT, Meta-Analysis, Systematic Review, Case Reports, Editorial/Comment/Letter/News, bare Review.
2. `classify_study` returns `None` for bare `Journal Article` (no fallthrough to a class).
3. Title backstops still fire (systematic review / meta-analysis / case report / RCT, TTE excluded from RCT).
4. The judge-backstop path: given a Layer-1 `None` + a fake judge returning `preclinical_human`, the study gets that class; out-of-vocab judge value → `study_class=None`, `needs_review=True`.
5. Back-compat migration: legacy `primary`/`case_report`/`synthesis`/`rct`/`editorial` map to the new class/design; `study_type` alias property returns the expected value.
6. RWD focus on classes: `observational` kept; `preclinical_human`, `non_research`, `interventional`, `synthesis` excluded under `rwd`; `all` keeps observational+interventional+synthesis.
7. The CD8+ thyroid fixture (TCGA/flow-cytometry, PubType `Journal Article`) → Layer 1 `None` → judge `preclinical_human` → excluded under `rwd`. The news-item fixture → `non_research` → excluded.
8. NCIT `design_code` is populated for a resolved design (e.g. cohort→C15208) and `None` for an unresolved one.

## Out of scope (YAGNI / deferred)
- Finer subdesigns: pharmacovigilance, case_series-vs-case_report, preclinical_human ex_vivo/in_silico/organoid splits — add when the corpus needs them.
- Per-class extractor prompt overhaul (RoB-2 / ROBINS-I / AMSTAR routing by `study_design`) — the extractor already routes by the legacy tier; a finer routing pass is a later extractor change, not this spec.
- A standalone classifier model — the existing judge call carries the classification.
- The text-facet `field_corrections` relabel fix — separate spec.
- Live BioPortal lookups at classify time — codes are a static curated crosswalk table resolved once at implementation.

## Reused interfaces
`classify_design_tier` → `classify_study` in `tools/sources/design.py` (same module, same `_RCT_PT`/`_SYNTHESIS_PT`/title-regex machinery); `FOCUS_PRESETS`/`resolve_excluded_tiers`/`resolve_focus_name` (re-keyed to classes); the dual-reviewer relevance judge in `agent/` (gains a study-type classification field); the BioPortal NCIT search client (`agent/bioportal.py`) to resolve the crosswalk codes once; the `Study` model + the derived-alias pattern from `grade_certainty`/`GradeAssessment`; `run_find_digest` screening path. No new dependency.
