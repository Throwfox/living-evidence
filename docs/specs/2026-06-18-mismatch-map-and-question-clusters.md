# Mismatch Map + Same-Question Clusters + Result Comparison — Design

**Status:** approved (design decisions locked 2026-06-18). Build tiered: Tier 1 (data layer) then Tier 2 (dashboard).

**Goal:** Make the question↔design↔data mismatch (P3 "crux") visible and useful: compute a deterministic pairwise translational-distance map across canonical questions; cluster questions that answer essentially the same question; and, per cluster, compare the contributing studies' findings (effect, direction, agreement). Tier 2 renders this as the P4 dashboard.

**Reframe from the build-spec.** The build-spec framed mismatch as per-claim GRADE-indirectness vs "the canonical question answered." But our canonical questions are auto-derived from each claim's own codes, so claim-vs-its-own-question is 0 by construction. The user's intent is **cross-study comparison**, not indirectness-vs-a-target: *see what each study actually asked and compare studies to each other.* So mismatch is a **pairwise distance map across questions** + **clustering** + **result comparison**, not a per-claim indirectness score against a reference PICO.

## Decisions (locked)

1. **Reference frame = pairwise** across canonical questions (no target PICO; user has no reference questions and wants to compare studies to each other).
2. **Per-axis distance = hierarchy-graded** using the vocab `broader`/`narrower` links.
3. **Add same-question clustering + result comparison** as a first-class deliverable (the dashboard's headline view).
4. Build in two tiers: Tier 1 = data layer (`tools/mismatch/`); Tier 2 = the P4 static dashboard.

## Tier 1 — Data layer

### 1.1 Pairwise distance map (`tools/mismatch/compute.py`)

For every unordered pair of canonical questions `(q_a, q_b)` in a store, compute a per-axis distance and a total.

**Facet axes (population, intervention, comparator, outcome) — hierarchy-graded.** Compare the two questions' codes for the axis using the dimension's `Vocab` (broader/narrower hierarchy):
- same code → **0.0**
- one is the other's direct `broader`/`narrower` (1 hop) → **0.25**
- share a common ancestor, or are siblings (≤2 hops up-then-down in the hierarchy) → **0.5**
- both coded, no hierarchy relation → **1.0**
- either code is `None` (uncoded) → **unknown**: excluded from the total and added to `flags` (not scored as 1.0, so missing data never masquerades as max distance).

Hierarchy traversal is bounded (max 2 hops) and acyclic (the vocab `broader`/`narrower` is curated acyclic). A small helper `_hops(code_a, code_b, vocab)` returns `0|1|2|None` (None = unrelated within 2 hops) → mapped to `{0.0, 0.25, 0.5}` / `1.0`.

**Study-system axis — Khoury T0–T4.** Each canonical question's contributing studies have a `study_type`; map to a Khoury tier and take the question's representative tier (the mode, or the lowest/most-experimental tier present — v1 uses the **mode**, ties → lowest). Axis distance = `|tier(q_a) - tier(q_b)| / 4` (normalized to 0–1). Mapping (v1, RWD-centric):

| study_type | Khoury | rationale |
|---|---|---|
| `rct` | T2 | human experimental, to-patients |
| `primary` (observational) | T3 | to-practice / real-world |
| `case_report` | T2 | anecdotal clinical |
| `synthesis` | T4 | aggregated population evidence |
| `narrative_review` / `editorial` | T4 | (rarely admitted; aggregated/opinion) |
| unknown / None | T3 | default observational |

(Stored as `_KHOURY = {...}` in `compute.py`; documented as a tuning knob.)

**Total.** `total = mean(available axis distances)` over the 5 axes, skipping `unknown` facet axes (study-system always available). Equal weights v1. Keep the full per-axis vector AND the total.

**Output (per pair):**
```json
{"q_a": "q_...", "q_b": "q_...",
 "axes": {"population": 0.0, "intervention": 0.25, "comparator": 1.0,
          "outcome": 0.0, "study_system": 0.25},
 "total": 0.3, "flags": ["comparator: provisional code", "..."]}
```

`flags` (surfaced, never scored): an axis used a `provisional` (unvalidated) code; an axis was `unknown` (uncoded); the pair crosses study systems (`study_system > 0`).

### 1.2 Same-question clustering (`tools/mismatch/cluster.py`)

Group questions that answer essentially the same question.
- Build an undirected graph: nodes = canonical questions; edge `(q_a, q_b)` iff `total ≤ threshold` (default `0.25`, configurable). Edge weight = total.
- **Connected components** = clusters (single-linkage; transitive — A~B, B~C ⇒ {A,B,C}). Simple, deterministic, no k to pick.
- A singleton question (no near neighbor) is its own cluster of size 1.
- Threshold is configurable (`config.json mismatch.cluster_threshold`, CLI `--threshold`); default 0.25 (= "differ by at most one 1-hop facet or one Khoury tier").

### 1.3 Per-cluster result comparison

For each cluster, gather every contributing claim (via each member question's `answered_by`) and align their **findings** for comparison. Each row:
```json
{"claim_id": "c_...", "study_id": "s_...", "study_title": "...",
 "question_id": "q_...", "study_type": "primary",
 "effect": "HR", "value": 0.85, "ci": [0.70, 1.03], "direction": "protective",
 "code_status": "validated"}
```
(`effect/value/ci/direction` come from `Claim.finding`; absent → nulls + a flag.)

**Cluster-level agreement summary** (deterministic, from the directions present):
- `concordant` — all non-null directions agree (all protective, or all harmful, or all null-effect).
- `conflicting` — both protective AND harmful directions present.
- `mixed` — some null-effect alongside a single non-null direction, or insufficient/!=. 
- Plus counts: `n_studies`, `n_claims`, `directions: {protective: x, harmful: y, none: z, unknown: w}`.

This is the headline: *"these N studies answer ~the same question; results are concordant/conflicting; here is each study's effect."*

### 1.4 Pipeline surface

- `tools/mismatch/compute.py::build_distance_map(store_dir, vocab_root=None) -> {"pairs": [...]}`.
- `tools/mismatch/cluster.py::build_clusters(store_dir, threshold=0.25, vocab_root=None) -> {"clusters": [...], "threshold": ...}` (each cluster carries its member question_ids, the comparison rows, and the agreement summary).
- Both write a single artifact `mismatch/map.json` (pairs + clusters + comparisons) for the dashboard.
- CLI `mismatch --store [--threshold]` runs compute + cluster, writes the artifact, prints a summary `{pairs, clusters, conflicting_clusters}`.
- Ledger gains a `mismatch` phase + `record_mismatch(state, result, now)` (mirror `record_aggregate`). Add `"mismatch"` to `PHASES` after `"aggregate"`.
- Fail-soft: a question with no codes / no findings still appears (its axes/flags note the gaps); never crashes the map.

### 1.5 Schema touch-points

- No required schema change. The build-spec's per-claim `Claim.mismatch` block is NOT populated by this pairwise design (it was for the abandoned target-PICO framing); leave the field unused/optional. The map artifact is the deliverable.
- Reuses: `CanonicalQuestion` (`key`, `answered_by`, `status`), `Claim.finding` (`effect/value/ci/direction`), `Study.study_type`/`title`, `Vocab` (hierarchy), `read_node`, ledger `PHASES`/`record_*`, CLI subparser pattern.

## Tier 2 — Dashboard (P4)

`tools/dashboard/build.py` reads `mismatch/map.json` + the store and emits a single self-contained static `dashboard.html` (no server; inline CSS/JS; portable — built from scratch, NOT reusing /kb-vis). Views:
1. **Clusters (headline):** one card per cluster — the shared question label, member studies, each study's effect (forest-style rows), and the agreement badge (concordant / conflicting / mixed). The "which studies answer the same question and how their results compare" surface.
2. **Question table:** claim-grain / question-grain rows, filter by any facet code + study_type + status.
3. **Distance map:** the pairwise matrix (or a simple node-link of questions with edges ≤ threshold), per-axis breakdown on hover.

Tier 2 is specified here but planned/built as a separate plan after Tier 1 lands (one phase at a time, per the build-spec).

## Testing (Tier 1)

1. `_hops` / per-axis distance: same→0.0; parent/child (tirzepatide↔glp1-ra)→0.25; siblings (tirzepatide↔semaglutide via glp1-ra)→0.5; unrelated→1.0; uncoded→unknown+flag.
2. Khoury axis: rct(T2) vs primary(T3) → 0.25; same tier → 0.0.
3. `build_distance_map`: total = mean of available axes; uncoded axis excluded; flags populated (provisional/unknown/cross-system).
4. `build_clusters`: two questions within threshold → one cluster; above → two clusters; transitive linkage; singleton stays singleton; threshold configurable.
5. Result comparison: cluster gathers all member claims' findings; agreement = concordant when directions agree, conflicting when protective+harmful both present.
6. CLI `mismatch` writes `mismatch/map.json` + prints summary; ledger `mismatch` phase recorded; `"mismatch"` in PHASES.
7. Fail-soft: a question with uncoded facets / a claim with no finding still appears with flags; no crash.

## Data-revealed refinements (2026-06-18, after Tier-1 live run on glp1-cancer)

The first live run exposed three issues the synthetic unit tests missed; all fixed in Tier 1:

1. **Cluster gate on the outcome axis.** With mean-of-5 axes, two questions differing ONLY on outcome score `1.0/5 = 0.2 < 0.25` and wrongly merged. Outcome is the defining facet of a clinical question. An edge now requires `axes["outcome"] ≤ _OUTCOME_CAP (0.25)` AND `total ≤ threshold`; an uncoded outcome fails the gate (never cluster on an unknown outcome). (`cluster.py::_OUTCOME_CAP`.)
2. **Agreement direction derived from numbers, not free text.** The extractor emits uncontrolled direction prose ("no difference", "reduced risk", "lower risk with liraglutide (increased risk with sleeve gastrectomy)", None) — none matched the original protective/harmful/none buckets, so every cluster read "mixed". `_direction_from_finding(effect, value, ci)` now derives `increase|decrease|none|None` from the CI/value vs the null point (null=1.0 for ratio measures HR/RR/OR/IRR/SHR; null=0.0 for difference/additive measures); CI wins over the point value; a CI spanning/touching null → "none". The comparison rows keep the original free-text `direction` (informative); `_agreement` buckets the derived signal. verdict: conflicting iff increase AND decrease both present; concordant iff ≤1 distinct signed direction and zero unknown; else mixed.
3. **No effect type → indeterminate.** A finding with `effect=None` + a value (e.g. raw incidence 16.1%) was defaulting to ratio null=1.0 and read as "increase", yielding a FALSE "conflicting". Guard: if no effect type, `_direction_from_finding` returns None (we cannot know the null point or whether the value is even an effect estimate).

Live result after fixes: 9 clusters; the thyroid-cancer-incidence cluster (OR 1.22/1.46/1.52, all CIs span 1) reads **concordant "no effect"**; the ARPI-cardiac cluster reads **mixed** (HR 0.26 → decrease; raw 16.1%/1.7% incidence counts → indeterminate); zero false conflicts.

## Future roadmap (recorded, NOT built now)

- **Headline-vs-headline cross-study (SHIPPED `50e7369`):** the dashboard joins each study's A2 headline-fidelity verdict onto its mismatch cluster (`tools/dashboard/build.py::_join_headlines`) — per cluster shows each same-question study's headline verdict, flags `overclaim_on_concordant` (full-text findings agree but a headline oversells) + headline divergence. Ties A2 into A1's clusters.
- **Headline-vs-full-text mismatch (high-value, user-requested):** extract the abstract's headline claim and compare it against the full-text-extracted claims for the same study — detect where the title/abstract overstates what the study actually supports ("where most of the confusion comes from: people read the title/abstract and miss the caveats in the study"). A per-study `headline_fidelity` check; distinct from the cross-study map.
- Target-PICO indirectness mode (if the user later defines reference questions): reuse the same axis distances vs a coded target PICO.
- BioPortal ontology-distance (replace/augment curated-hierarchy hops with MeSH/SNOMED/RxNorm graph distance).
- Weighted axes + tunable Khoury map; clustering methods beyond single-linkage; COMET core-outcome enrichment.
