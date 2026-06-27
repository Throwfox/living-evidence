# Normalization (Canonical Coding) Layer — Design

> **Status (2026-06-18):** Design approved; **Tier 1 IMPLEMENTED + SHIPPED (`b01a6a0`)** — vocab store+loader (broader/narrower hierarchy), single-LLM `FieldNormalizer` (fail-OPEN), `run_normalize` over the 4 PICO facets, `CanonicalQuestion` rollup, `normalize`/`canonicalize` CLI + ledger phases, review-UI code-confirm overlay, vocab seeding. Ran LIVE on glp1-cancer. This is the canonical-coding layer (roadmap "P3 canonical questions / BioPortal"). Remaining = Tier 2 (validate-only enum coding, confounder/data-source coding, crosswalk backfill, dual-normalizer+judge) + BioPortal ontology backend — future roadmap, NOT yet built.

**Goal:** Populate canonical codes on every codeable field of a claim so that claims describing the same concept (e.g. a "MACE" outcome, a "GLP-1 RA" intervention) aggregate together in the dashboard, even though their verbatim labels differ across studies — while preserving the verbatim labels (provenance) and the existing label-based claim grain (legitimately-distinct claims survive).

**Why now:** Live data shows the problem concretely. In the ARPI/CV study (`s_1a0d8f6a8c`), three claims carry `code=None` and the intervention "GLP-1 RA" is phrased two different ways *within the same study*, producing two `claim_id`s. Across 17 studies the fragmentation is total — the dashboard can only group on free-text labels, which never match. Normalizing the vocabulary approach before broad extraction runs avoids re-coding hundreds of claims later.

**Decisions locked (in discussion 2026-06-18):**
- **Vocabulary = Hybrid:** curated per-field lists now, each entry carrying an optional crosswalk to external ontology ids (SNOMED/MedDRA/RxNorm/ATC/ICD-O), filled opportunistically.
- **Mechanism = LLM-map + human-confirm:** a normalizer LLM proposes the canonical code; the review UI confirms/overrides; decisions persist via the existing content-keyed overlay.
- **Grain = separate canonical layer:** `claim_id`/`content_key` stay label-based (distinct timing/definition claims survive); codes populate `Facet.code`; aggregation happens above, grouping claims into `CanonicalQuestion` nodes keyed on codes. No re-keying of existing claims.
- **Scope = everything codeable:** all four PICO facets + the already-controlled fields + the free-text method lists (confounders, data source).
- **Recommendations accepted:** a *separate* `normalize` CLI phase (extract → normalize → review, re-runnable without re-extracting); start *single-LLM*, add dual+judge later if accuracy needs it (the P1.6 → P1.7 path).

---

## 1. Vocabulary store (hybrid, curated + crosswalk)

A new top-level `vocab/` directory, one JSON file per codeable dimension:
`vocab/outcomes.json`, `vocab/interventions.json`, `vocab/populations.json`, `vocab/comparators.json`, `vocab/data_sources.json`, `vocab/confounders.json`, plus the already-controlled enum dimensions captured as fixed lists for validation (`vocab/effect_measure.json`, `vocab/ice_strategy.json`, `vocab/causal_contrast.json`, `vocab/comparator_type.json`, `vocab/outcome_level.json`).

Each entry:

```json
{
  "code": "MACE",
  "label": "Major adverse cardiovascular events",
  "definition": "Composite cardiovascular endpoint, typically CV death + nonfatal MI + nonfatal stroke (study-defined; components vary).",
  "synonyms": ["major adverse cardiac events", "MACE", "major adverse cardiovascular events"],
  "crosswalk": {"snomed": null, "meddra": null},
  "composite": ["cv-death", "nonfatal-mi", "nonfatal-stroke"],
  "broader": ["ctcae-cardiac-ge2"],
  "narrower": [],
  "status": "validated"
}
```

- **Open-world:** the normalizer maps a label to an existing entry **or proposes a new `provisional` entry** when nothing fits (a closed list would force-misclassify novel concepts). A human confirm promotes `provisional` → `validated`.
- **Composite endpoints (MACE):** `composite` lists the component codes the vocab considers canonical; a study's *own* stated component set is captured on the claim (§4) when it differs — the vocab entry is the canonical anchor, the claim records the study-specific definition.
- **Hierarchy (`broader` / `narrower`):** an entry may declare is-a / subset links to other codes in the same dimension. This is **distinct from `composite`**: `composite` decomposes an endpoint into its constituent events; `broader`/`narrower` records that one canonical concept is nested inside a wider one. Grounded example — the ARPI/CV study (`s_1a0d8f6a8c`) reports **MACE** (4 events: coronary revascularization + ischemic stroke; 2-yr incidence 1.7%) and **grade ≥2 CTCAE cardiac events** (25 events: arrhythmia, thromboembolic; 2-yr incidence 16.1%) as *separate* outcomes — NOT equal — but the MACE events are a *subset of* the broader CTCAE-cardiac category. So `MACE.broader = ["ctcae-cardiac-ge2"]`. The two stay distinct codes (the significant GLP-1 association, SHR 0.26, is on grade ≥2 events, not MACE — collapsing them would mis-attribute it); the link only lets the dashboard optionally roll a narrow row up into its broader bucket without conflating the two. Hierarchy is acyclic, human-curated (the normalizer may *suggest* a link as `provisional`, never auto-commit), and optional — absence means "no known relation," not "disjoint."
- **Crosswalk** is optional per entry and filled opportunistically; this is what makes the layer "hybrid" — curated for immediate aggregation, ontology-linked for later interoperability/publication.

Loader: `tools/normalize/vocab.py` — `load_vocab(dimension) -> Vocab`, `Vocab.match(label) -> entry|None` (exact + synonym lookup, used as a cheap pre-filter before the LLM), `Vocab.add_provisional(entry)`, `Vocab.codes() -> set`. Vocab files are committed (versioned, human-editable).

## 2. What gets coded ("everything codeable", three handling classes)

| Field | Class | How |
|---|---|---|
| `outcome`, `population`, `intervention`, `comparator` (the 4 facets) | **LLM-mapped** | normalizer proposes `Facet.code` from the dimension vocab |
| `Finding.effect` (HR/OR/RR), `estimand.intercurrent_event_strategy`, `estimand.causal_contrast`, `RWE.comparator_type`, `outcome.level` | **Validate-only** | value is already a canonical token; the pass checks membership in the fixed vocab and flags (`needs_review`) if absent — no LLM, no new storage |
| `RWE.confounders[]`, `RWE.data_source_name` | **LLM-mapped (follow-on)** | normalizer maps each to `confounders.json` / `data_sources.json`; codes stored in a claim-level `codes` map (§3) |

## 3. Schema deltas (minimal)

- **Facets:** `Facet.code` already exists (currently `None`) — it becomes the canonical code for the four PICO facets. **No model change.**
- **Non-facet coded fields:** add an optional claim-level map rather than a `.code` on every sub-model:
  ```python
  # on Claim:
  codes: dict[str, str] = Field(default_factory=dict)   # field-path -> canonical code, e.g.
                                                          # {"rwe.data_source_name": "optum-clinformatics",
                                                          #  "rwe.confounders[0]": "age", ...}
  code_status: str | None = None   # "provisional" | "validated" — rollup gating (derived)
  ```
  This keeps the schema flat and avoids touching `RWEMethods`/`Estimand`. Already-controlled fields are NOT stored here (their value is the code).
- **Composite components on the claim** (when a study states them):
  ```python
  # on Claim (optional):
  outcome_components: list[str] = Field(default_factory=list)  # study-stated component codes for a composite outcome
  ```
- **CanonicalQuestion / QuestionKey** already exist — no change; the rollup builds `QuestionKey` from codes.
- All new fields optional/defaulted → existing JSON nodes load unchanged (same back-compat rule as Tier-1).

## 4. Normalizer pass (`agent/` + `tools/normalize/`)

- `tools/normalize/normalizer.py`: `FieldNormalizer` Protocol + `FakeNormalizer` (test). `normalize(label, dimension, vocab) -> {code, confidence, proposed_new: entry|None}`.
- `agent/openrouter_normalizer.py`: single-LLM backend. Prompt carries the dimension's vocab (codes + labels + synonyms + definitions) and the verbatim label; returns the best code, a confidence, and — when nothing fits — a proposed new entry `{code, label, definition, synonyms}` (status defaults `provisional`).
- **Fail-OPEN** (consistent with extractor/verifier): a `NormalizerUnreachable` leaves `code=None` + `needs_review`, never drops the claim.
- **Cheap pre-filter:** `Vocab.match` resolves exact-/synonym-hits without an LLM call; the LLM is invoked only for unmatched labels.
- Single-LLM to start; the Protocol allows a later `DualNormalizer` + judge with zero pipeline change (mirrors P1.6 → P1.7).

## 5. Phase, CLI, ledger

- New pipeline `tools/pipeline/normalize_run.py`: `run_normalize(store, normalizer, vocabs)` iterates claims, codes each codeable field, writes `Facet.code` / `Claim.codes`, sets `needs_review` on any unmapped/out-of-vocab field, appends newly-proposed `provisional` vocab entries. Returns counts `{claims_coded, fields_coded, proposed_new, needs_review, unmapped}`.
- New CLI command `normalize --store --config` (alongside `extract`, `review-ui`).
- Ledger: add a `normalize` phase to `PHASES`; `record_normalize(state, result)`; `next_action` progression becomes extract → **normalize** → review → aggregate.
- Re-runnable independently of `extract` (coding iterates without re-fetching/re-extracting).

## 6. Review + persistence

- Extend `generate.py` claim payload with each facet's `code` + the `codes` map + `proposed_new` flags; the review UI renders, per facet, `label → [proposed code ▾] [confirm] [override] [+ new entry]`.
- Extend the content-keyed overlay (`tools/review/overlay.py` + `reviews_io.py`) to carry **code confirmations**: a review entry may set `codes`/`Facet.code` overrides keyed by `content_key` + field-path, applied at read time exactly like the existing value corrections. Confirmed codes survive re-normalization and re-extraction (content-key identity).
- A human "confirm new entry" action promotes the `provisional` vocab entry to `validated` (writes back to the vocab file).

## 7. Aggregation (`CanonicalQuestion` rollup)

- `tools/canonical/rollup.py`: `build_canonical_questions(store)` groups claims by their facet codes into `CanonicalQuestion` nodes — `QuestionKey` = (population, intervention, comparator, outcome) codes + `study_system`; `answered_by` = the contributing `claim_id`s.
- A `CanonicalQuestion` is `provisional` until every component code is `validated` (else `provisional`); the dashboard reads these nodes and can show validated-only or include-provisional.
- **Hierarchical roll-up (optional, off by default):** because outcome codes can carry `broader`/`narrower` links (§1), the rollup can OPTIONALLY also emit a coarser `CanonicalQuestion` keyed on a broader outcome code, whose `answered_by` is the union of its own claims plus those of its `narrower` codes — so a "any grade ≥2 cardiac event" view can include the MACE claims without merging the two distinct codes. The fine-grained (exact-code) questions remain the default and primary; the rolled-up view is a derived convenience the dashboard can request, never a replacement.
- New CLI `canonicalize --store`; ledger phase `aggregate`.
- The dashboard (future) reads `canonical_question/*.json` — one row per question, with the pooled/contrasting findings of its `answered_by` claims.

## 8. Vocab seeding (bootstrap)

- One-time `normalize --seed`: extract the distinct labels across the current store's claims, have the LLM cluster them into proposed `provisional` vocab entries per dimension, merge with standard starter lists (GLP-1 agents + ATC `A10BJ`; common cancer sites + ICD-O; MACE + CTCAE cardiac grades; common confounders). A human reviews the seed once; entries promote to `validated`.
- Worked example (ARPI study after coding): claim 2 → `outcome.code = MACE`; claims 1 & 3 → `outcome.code = ctcae-cardiac-ge2`; all three intervention labels → `intervention.code = glp1-ra` (ATC crosswalk `A10BJ`). The three claims stay distinct (timing differs); the dashboard groups each outcome with its matches across all studies.

## 9. Build tiering

- **Tier 1 (core aggregation):** vocab store + loader (§1), schema deltas (§3), single-LLM normalizer + `normalize` phase/CLI/ledger (§4–5) for the **4 PICO facets only**, review-UI code surfacing + overlay code confirmations (§6), `CanonicalQuestion` rollup + `canonicalize` (§7), seeding (§8). This makes the dashboard aggregate on the PICO grain.
- **Tier 2 (depth):** validate-only coding of the controlled fields (§2 row 2 — cheap), free-text list coding of `confounders`/`data_source_name` (§2 row 3), crosswalk backfill, dual-normalizer + judge.
  - **SHIPPED (`97816e5`):** 2a validate-only (`tools/normalize/validate.py::validate_controlled_fields` for `Finding.effect`/`RWE.comparator_type`/`outcome.level`, folded into `run_normalize`; estimand enums stay validated at claim-build) + 2b list coding (`confounders`/`data_sources` curated vocabs; `confounders[]` + `data_source_name` mapped via shared `_resolve_code` into `Claim.codes["rwe.*"]`). **ALSO SHIPPED:** crosswalk backfill (`3acb375` — `tools/normalize/crosswalk.py` + verified `agent/bioportal.py` BioPortal REST client, `crosswalk` CLI; ids API-read only, never invented; needs `config.bioportal_api_key`) + dual-normalizer + judge (`10b00c0` — `agent/dual_normalizer.py` two reviewers + tiebreaker, `config normalize.dual`, `_build_normalizer` CLI helper). Full Tier-2 complete.

## 10. Non-goals / open points

- The dashboard itself is out of scope here (this layer produces the `CanonicalQuestion` nodes it will read).
- External ontology *API* integration (live BioPortal lookups) is deferred; crosswalk ids are hand/LLM-filled into vocab entries for now.
- Effect-size pooling / meta-analytic synthesis across a `CanonicalQuestion`'s claims is a later analytic layer, not this coding layer.
- Open: whether `provisional` vocab entries auto-merge when two studies propose near-duplicate new codes (proposed: surface near-duplicates in review, human merges — no auto-merge in Tier 1).
</content>
