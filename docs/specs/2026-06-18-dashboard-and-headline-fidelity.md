# P4 Dashboard + Headline-vs-Full-Text Fidelity — Design

**Status:** approved (scope + 4 design decisions locked with the user 2026-06-18). Build tiered: A2 data layer first (it produces an artifact the dashboard renders), then the dashboard (A1) which renders both the mismatch map and the fidelity artifact.

**Goal:** Two deliverables.
- **A1 — P4 dashboard.** A single self-contained static `dashboard.html` (no server, inline CSS/JS, built from scratch, NOT reusing /kb-vis) that renders the P3 mismatch artifact: the same-question clusters + result comparison (headline view), a question table, and the pairwise distance map.
- **A2 — Headline fidelity.** A new post-extract phase that extracts each study's *headline claim* from its title + abstract conclusion and tests it against the study's *full-text-extracted claims*, flagging where the title/abstract overstates what the study supports. Surfaced as the dashboard's 4th tab.

A2 targets the failure the user named: "people read the title/abstract and miss the caveats in the study."

## Locked decisions

1. **Headline source = title + abstract conclusion.** One LLM call over `Study.title` + `Study.body` (the abstract) extracts the headline claim(s).
2. **Verdict grain = per-headline-claim mapping.** Decompose the headline into claims; map each to the study's supporting full-text claims; verdict per headline claim ∈ `supported | overclaim | unsupported | caveat_omitted`. Study-level rollup is the worst verdict present.
3. **Viz = 4th tab in the same dashboard** (`Clusters | Questions | Distance map | Headline fidelity`).
4. **A2 = new `fidelity` ledger phase**, reuses stored full-text claims + the stored abstract; LLM judge fail-open (mirrors extractor/verifier); re-runnable.

## Data realities (from the live glp1-cancer store, drive fail-soft requirements)

- All 16 studies have `title` + `body` (abstract). A2's headline source is intact.
- The store is a working/dev store: 13 claims across 4 `study_id`s, but **one claim references a study node that does not exist** (`s_1ddc41c84f`). Both A1 and A2 MUST be fail-soft on dangling references (resolve by id, fall back to the id as label, never crash).
- `mismatch/map.json` shape: `{pairs:[...], clusters:[...], threshold}`. Clusters already carry `comparison` rows and `agreement.verdict`. `study_title`/`study_type` in those rows can be `null` (the dangling-ref case) — the dashboard resolves what it can from the store and labels the rest by id.

---

## A2 — Headline fidelity (data layer)

### Schema (`tools/schema/models.py`, all new fields optional → JSON back-compat)

```python
class HeadlineClaim(BaseModel):
    text: str                                   # the headline assertion, as stated/paraphrased
    effect: str | None = None                   # if the headline names one (HR/OR/RR/"reduced"/...)
    direction: str | None = None                # free-text direction as the headline frames it
    population: str | None = None
    outcome: str | None = None
    mapped_claim_ids: list[str] = Field(default_factory=list)   # full-text claims that bear on it
    verdict: str | None = None                  # supported|overclaim|unsupported|caveat_omitted
    rationale: str | None = None

class HeadlineFidelity(BaseModel):
    verdict: str | None = None                  # study rollup; worst of headline_claims, or "unjudged"
    headline_claims: list[HeadlineClaim] = Field(default_factory=list)
    source: str = "title+abstract"
    fetched: str | None = None                  # provenance of the compared full-text claims: full-text|abstract|mixed|none
    judged_at: str | None = None
    note: str | None = None                     # e.g. "no full-text claims to compare"; "judge unreachable"
```

Add `Study.headline_fidelity: HeadlineFidelity | None = None`. Register nothing new in `NODE_MODELS` (HeadlineFidelity is embedded, not a node).

**Verdict vocabulary (per-headline-claim):**
- `supported` — the headline is borne out by ≥1 full-text claim with matching direction/magnitude.
- `overclaim` — a full-text claim exists but the headline overstates it (stronger effect, drops the CI/uncertainty, generalizes the population/outcome).
- `unsupported` — no full-text claim supports the headline assertion.
- `caveat_omitted` — the headline is technically supported but omits a material caveat present in the full-text claims (subgroup-only, null primary, significant limitation).

**Study rollup** (`HeadlineFidelity.verdict`): worst present, ordering `unsupported > overclaim > caveat_omitted > supported`. If there are no full-text claims to compare, or the judge is unreachable → `unjudged` (with `note`).

### Judge (`tools/fidelity/judge.py` + `agent/openrouter_fidelity.py`)

- `FidelityJudge` Protocol: `judge(title, abstract, claims) -> HeadlineFidelity | None` (None = unreachable → fail-open).
- `FakeFidelityJudge` — deterministic, no network; configurable canned result for tests.
- `OpenRouterFidelityJudge` — one LLM call. Input: title, abstract, and a compact rendering of the study's full-text claims (facets P/I/C/O + finding effect/value/CI/direction + provenance). Output (JSON): decomposed headline claims, each with `mapped_claim_ids`, `verdict`, `rationale`. Fail-open: any error/empty → return `None`. Reuses the OpenRouter client/config pattern of the extractor/verifier (`fidelity_judge` config block, per-key fallback to the extraction model).
- System prompt forbids inventing claim ids (must map only to provided ids) and instructs the four-verdict rubric above; instructs that when the full-text was itself only an abstract (`provenance.fetched == "abstract"`), it should still compare title-vs-abstract framing and note `fetched`.

### Pipeline (`tools/fidelity/run.py`)

`run_fidelity(store_dir, judge) -> dict`:
- Iterate every study node. Gather the study's full-text claims by reading `claims/*.json` where `claim.study_id == study.study_id` (do NOT trust only `Study.claims` — resolve from the claims dir so dangling/again-extracted claims are caught; fail-soft on a claim that won't load).
- A study with zero resolvable claims → `headline_fidelity = HeadlineFidelity(verdict="unjudged", note="no full-text claims to compare", fetched="none")`. Do NOT call the judge.
- Otherwise call `judge.judge(...)`. On `None` → `unjudged` + note "judge unreachable" (fail-open). On a result → set rollup verdict from the per-claim verdicts.
- Persist `study.headline_fidelity` back to the study node (via the store's write path, preserving content identity).
- Write artifact `fidelity/map.json`: `{"studies":[{study_id,title,year,study_type,verdict,fetched,note,headline_claims:[...]}], "counts":{...}}`. Sorted worst-verdict-first.
- Return summary `{studies, supported, overclaim, unsupported, caveat_omitted, unjudged}`.
- Fail-soft throughout: one study erroring never aborts the run (record it `unjudged` + note, continue).

### CLI + ledger

- `fidelity --store [--config]`: builds the judge from config (OpenRouter when `openrouter_api_key` present; else `FakeFidelityJudge` producing all-`unjudged`, and warn the judge is off), runs `run_fidelity`, writes the artifact, records the ledger phase, prints the summary JSON.
- Ledger: add `"fidelity"` to `PHASES` immediately after `"extract"` → `(... "extract", "fidelity", "normalize", "aggregate", "mismatch")`. Add `record_fidelity(state, result, now)` mirroring `record_extract`/`record_aggregate`.

### Out of scope for A2 v1 (future)

- Review-overlay confirmation of fidelity verdicts (the mismatch/claims overlay pattern) — recorded, not built now.
- Cross-study headline comparison (A2 is per-study).

---

## A1 — Dashboard (P4)

`tools/dashboard/build.py::build_dashboard(store_dir, out_path=None) -> dict`. Emits one self-contained `dashboard.html` (inline CSS + JS, no external network, no server; portable single file; built from scratch). Data is injected as a single `<script type="application/json" id="data">…</script>` blob; a small vanilla-JS app renders tabs from it. CLI `dashboard --store [--out]` writes the file (default `<store>/dashboard.html`) and prints `{path, tabs, counts}`.

**Inputs (all fail-soft — a missing input disables its tab with a notice, never crashes):**
- `mismatch/map.json` → tabs 1–3.
- `fidelity/map.json` → tab 4.
- the store nodes (`studies/`, `claims/`, `canonical_question/`) → label/title/code resolution; dangling refs fall back to the id.

**Tabs:**

1. **Clusters (headline view).** One card per cluster (multi-question clusters first; singletons collapsed into a compact list). Card shows: the member question label(s) (resolved from `CanonicalQuestion.label`, else the question id), an **agreement badge** (`concordant`=green, `conflicting`=red, `mixed`=amber), and a forest-style row per `comparison` entry — study title (resolved, else study id), `effect value [lo, hi]` rendered as a mini horizontal CI bar against the null line, the derived direction, a `code_status` pill (validated/provisional), and flag markers. Counts in the card header (`n_studies`, `n_claims`). This is the "which studies answer the same question and how their results compare" surface.

2. **Question table.** One row per canonical question: label, facet codes (population/intervention/comparator/outcome), study_system, status (validated/provisional), n studies, n claims. Client-side filter inputs: free-text over facet codes, a study_type filter, a status filter. Sortable by n studies.

3. **Distance map.** A pairwise matrix of canonical questions; cell color encodes `total` distance (low=near=dark, high=far=light, `null`=grey/"uncoded"); clicking/hovering a cell shows the per-axis breakdown (`population/intervention/comparator/outcome/study_system`) and the pair's flags. A note states the cluster threshold. (Matrix over node-link: deterministic, no layout engine, self-contained.)

4. **Headline fidelity.** One card per study from `fidelity/map.json`, worst-verdict-first. Card header: study title + a study-rollup verdict badge (`overclaim`=red, `unsupported`=dark red, `caveat_omitted`=amber, `supported`=green, `unjudged`=grey). Body: each headline claim on the left (its text + framed effect/direction), the mapped full-text claims on the right (effect/value/CI), a per-claim verdict badge, and the rationale (inline or on hover). The `fetched`/`note` shown when set (e.g. "abstract-only", "no full-text claims").

**Not a ledger phase** (it is a render, like `review-ui`) — no `PHASES` entry.

### Testing

A2:
1. `FakeFidelityJudge` deterministic; `run_fidelity` sets `study.headline_fidelity`, rollup = worst verdict (ordering test: a study with one `overclaim` + one `supported` → `overclaim`).
2. Study with no claims → `unjudged` + note "no full-text claims"; judge NOT called.
3. Judge returns `None` (unreachable) → `unjudged` + note "judge unreachable" (fail-open, study still written).
4. Dangling claim ref / unloadable claim → run continues, study recorded, no crash.
5. CLI `fidelity` writes `fidelity/map.json` (sorted worst-first) + ledger `fidelity` phase recorded; `"fidelity"` in `PHASES` after `"extract"`.

A1:
6. `build_dashboard` writes a single self-contained `dashboard.html`; the file contains the injected JSON and no external `http(s)://` resource references; counts in the blob match the store.
7. Fail-soft: missing `fidelity/map.json` → file still builds, tab 4 shows the "not yet run" notice; missing `mismatch/map.json` → tabs 1–3 show the notice.
8. Label resolution: a cluster comparison row with `study_title: null` resolves to the study's title when the node exists, else to the study id (no blank cells).
9. CLI `dashboard --store` prints `{path, tabs, counts}` and the path exists.

## Future roadmap (recorded, not built)

- Fidelity review-overlay confirmation (human accept/override of verdicts, content-keyed like the claims overlay).
- Dashboard distance-map node-link alternative; saved filter views; export.
- Cross-study headline comparison; headline-vs-headline divergence across studies answering one question (ties A2 into A1's clusters).
