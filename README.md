# living-evidence

Living evidence-synthesis system for glucagon-like peptide-1 receptor agonist (GLP-1 RA) literature.

GLP-1 confusion is a question-design-data mismatch problem. This system decomposes each study into a structured schema that makes the mismatch explicit, computable, and navigable. The evidence table, knowledge graph, and dashboard are all renderings of one schema.

## Start here: `/living-evidence`

**Always start from the `/living-evidence` skill** (run it inside the Obsidian vault, where the skill is installed and auto-discovered). It is the front door — a thin *host orchestrator* that clarifies intent, runs the FIND pipeline, and tracks workflow state, delegating per-paper intelligence (relevance judging now, extraction later) to this repo's CLI. It owns no business logic; every action is a call to the tested CLI below.

What it does, in order (the full pipeline is built — the skill walks you through it one phase at a time, confirming before each costly step):

1. **Phase 0 — Intent.** **Agrees a project `<slug>`** (hyphenated topic, e.g. `glp1-cancer`), fixes the **location** at `stores/<slug>`, `init`s a `state.json` ledger, interviews you one component at a time (PICOS + numbered inclusion/exclusion), authors a rich `scope_string`, shows the full protocol for explicit confirmation, and persists it with `intent`.
2. **Phase 1 — Find + Screen.** Searches PubMed + ClinicalTrials.gov (RWD-observational focus by default), dedups, runs the **dual-reviewer relevance judge** (two model families + tiebreaker), then the **fail-closed citation gate**; writes the store. Presents accepted / rejected / queued.
3. **Phase 2 — Extract.** Resolves full text (PMC open-access XML, or a PDF you drop in `fulltext/`), runs the **dual-extractor + verification judge**, and decomposes each study into `Claim` nodes (grain = outcome × population × intervention) with GRADE / RWE / estimand / synthesis structure.
4. **Phase 3 — Review.** Generates a self-contained review HTML; you approve / reject / flag / correct each claim against its evidence panel. Decisions persist in a content-keyed overlay that **survives re-find/re-extract**.
5. **Phase 4 — Synthesize.** `normalize` (canonical codes on facets, grounded in verified **BioPortal** ontology ids before the LLM) → `canonicalize` (roll into CanonicalQuestions) → `mismatch` (cross-study distance map + same-question clusters, the "crux") → `fidelity` (headline-vs-full-text overclaim audit) → `dashboard` (self-contained `dashboard.html`, 4 tabs).
6. **Phase 5 — Refresh.** `refresh` re-runs the whole chain incrementally (new papers since last run, re-extract only what changed) to keep the synthesis living.

At any point, `status` reports the phase table, counts, decisions, and the single recommended next action; `decide` logs material choices to the ledger (audit trail).

> A project is one **slug** = one **store** = one `state.json`. The slug and store location are chosen *before* any search.

## Layout

- `src/living_evidence/tools/` — framework-agnostic Python (schema, pipeline, sources, state ledger, CLI). No LLM/HTTP dependency.
- `src/living_evidence/agent/` — swappable LLM backend (OpenRouter relevance judges now; pi later). The `/living-evidence` skill is the current orchestration layer over this.
- [`docs/specs/webapp-design.md`](docs/specs/webapp-design.md) — current Webapp architecture, user workflow, route responsibilities, backend integrations, persistence, and local-development notes.
- [`docs/checkpoint-transfer-user-guide.md`](docs/checkpoint-transfer-user-guide.md) — operator instructions for checkpoint-bundle export and import through the CLI and Web Interface.
- `stores/<slug>/` — per-project Markdown data store: `studies/`, `_queue/`, `_rejected/`, `trials/`, and `state.json`. Gitignored (data, not code).
- `docs/specs/` — design and build specs.

## Setup

Works on macOS and Linux. You need Python 3.12 or newer (`brew install python@3.12`, or `sudo apt install python3.12 python3.12-venv`).

```bash
git clone https://github.com/Throwfox/living-evidence.git
cd living-evidence
./scripts/install.sh          # builds .venv and the citation gate's own venv, creates config.json
source .venv/bin/activate
pytest                        # about 1,260 tests, offline, under a minute
```

Then put your API keys in `config.json` (gitignored). The script is safe to run again: it reuses the environments and never overwrites `config.json`.

To install by hand instead: `pip install -e ".[dev]"` into a Python 3.11+ environment, then build the citation gate's environment as described below.

`config.json` keys:

```json
{
  "ncbi_api_key": "…",
  "openrouter_api_key": "…",
  "citation_verify_cmd": ["python3", "-m", "living_evidence.tools.digest.cite_gate_launcher"],
  "cite_verify_home": "./skills/citation-verify",
  "relevance_judge": {
    "reviewer_a_model": "anthropic/claude-haiku-4.5",
    "reviewer_b_model": "google/gemini-3-flash-preview",
    "tiebreaker_model": "anthropic/claude-sonnet-4.6",
    "tiebreaker_enabled": true
  }
}
```

- `citation_verify_cmd` is mandatory — the gate is fail-closed (see next section).
- `relevance_judge` configures the dual-reviewer judge. If `openrouter_api_key` is absent, `find` runs with judging disabled (nothing is screened out). If the block is omitted, the CLI falls back per-key to the model trio above.

## Citation gate (required dependency)

`find` will not accept a study unless its identifiers verify against authoritative sources — the gate is **fail-closed**: an unverifiable citation is queued, never silently accepted, and the pipeline refuses to run if the gate is unreachable. Verification is delegated to the **`citation-verify`** tool, vendored in this repo at [`skills/citation-verify/`](skills/citation-verify/) (its own self-contained Python package + tests).

The repo never imports it directly. `citation_verify_cmd` shells out to `cite_gate_launcher`, which resolves the tool's location (via `cite_verify_home` in `config.json`, or `$CITE_VERIFY_HOME`) and pins the tool's **own** virtualenv interpreter so its compiled deps load regardless of which Python invoked the pipeline. One-time setup:

```bash
# 1. Build the citation-verify tool's own venv (it is a separate package and
#    needs Python 3.12+). scripts/install.sh has already done this; by hand:
cd skills/citation-verify
python3.12 -m venv .venv && .venv/bin/pip install -e .
cd ../..

# 2. Point the gate at it (already set in config.example.json)
#    config.json: "cite_verify_home": "./skills/citation-verify"

# 3. The tool reads the NCBI key from <OBSIDIAN_VAULT>/config.json.
#    With no Obsidian vault, point it at THIS repo (where config.json lives):
export OBSIDIAN_VAULT="$(pwd)"
```

**Windows (PowerShell):** the venv puts executables in `Scripts\` (not `bin/`), `&&` is not a valid separator in Windows PowerShell 5.1, and `export` becomes `$env:`:

```powershell
# 1. Build the citation-verify tool's own venv (it is a separate package)
cd skills\citation-verify
python -m venv .venv
.venv\Scripts\python.exe -m pip install -e .
cd ..\..

# 2. Point the gate at it (already set in config.example.json)
#    config.json: "cite_verify_home": "./skills/citation-verify"

# 3. The tool reads the NCBI key from <OBSIDIAN_VAULT>/config.json.
#    With no Obsidian vault, point it at THIS repo (where config.json lives):
$env:OBSIDIAN_VAULT = $PWD.Path
```

Smoke-test the gate standalone:

```bash
skills/citation-verify/.venv/bin/cite-verify "PMID:38564681"
```

**Windows (PowerShell):**

```powershell
skills\citation-verify\.venv\Scripts\cite-verify.exe "PMID:38564681"
```

If you want to run the rest of the pipeline without the gate while developing, you can stub `citation_verify_cmd` to a command that emits a passing JSON verdict — but never ship results produced with the gate stubbed.

The Find page includes a read-only offline preview with synthetic sample records for local UI development. It makes no external service calls and does not save data to the project store. The preview is only for checking the Find page layout; use the normal workflow for actual evidence synthesis.

## Bundled skills

[`skills/`](skills/) holds the Claude Code skills that drive this repo, so a collaborator gets the full workflow, not just the CLI:

- [`skills/living-evidence/`](skills/living-evidence/) — the **front-door orchestrator** (`/living-evidence`): clarifies intent, sequences the phases, tracks state, and shells the CLI below. Its `SKILL.md` hardcodes `REPO="$HOME/workspace/living-evidence"`; adjust that to your clone path.
- [`skills/citation-verify/`](skills/citation-verify/) — the citation gate above. Usable on its own (`cite-verify`, `cite-verify lint <doc.md>`) for any markdown citation pass.

The CLI runs standalone without either skill; the skills are the ergonomic layer.

## Direct CLI (under the hood; the skill drives these)

The skill shells these through the repo venv; you can run them directly for testing.

```bash
source .venv/bin/activate
LE() { python -m living_evidence.tools.schema.cli "$@"; }

SLUG=glp1-cancer
STORE="stores/$SLUG"
mkdir -p "$STORE"

# Phase 0–1: intent + find/screen
LE init "$STORE" --query "glp-1 cancer"
LE intent --store "$STORE" --from /tmp/le-protocol.json     # protocol JSON w/ scope_string
LE find "glp-1 cancer" --store "$STORE" --config config.json --retmax 25
#   -> {"accepted": N, "queued": M, "rejected": R, "total": T, "trials": X}

# Phase 2–3: extract + review
LE extract --store "$STORE" --config config.json            # -> {studies_extracted, claims, needs_fulltext, …}
LE review-ui --store "$STORE" && open "$STORE/review-$SLUG.html"
LE reviews import reviews-$SLUG.json --store "$STORE"       # after marking in the UI

# Phase 4: synthesize
LE normalize     --store "$STORE" --config config.json --bioportal
LE canonicalize  --store "$STORE"
LE mismatch      --store "$STORE"
LE fidelity      --store "$STORE" --config config.json
LE dashboard     --store "$STORE" && open "$STORE/dashboard.html"

# Phase 5: living refresh (steady state)
LE refresh --store "$STORE" --config config.json            # incremental; --full forces all phases

LE status --store "$STORE" --format text                    # where are we / next action (any time)
```

**Windows (PowerShell):** activate script lives in `Scripts\`, define `LE` as a function, and use `Invoke-Item` instead of `open`:

```powershell
.venv\Scripts\Activate.ps1
function LE { python -m living_evidence.tools.schema.cli @args }

$SLUG = "glp1-cancer"
$STORE = "stores/$SLUG"
New-Item -ItemType Directory -Force -Path $STORE | Out-Null

# Phase 0–1: intent + find/screen
LE init $STORE --query "glp-1 cancer"
LE intent --store $STORE --from "$env:TEMP\le-protocol.json"   # protocol JSON w/ scope_string
LE find "glp-1 cancer" --store $STORE --config config.json --retmax 25

# Phase 2–3: extract + review
LE extract --store $STORE --config config.json
LE review-ui --store $STORE
Invoke-Item "$STORE\review-$SLUG.html"
LE reviews import reviews-$SLUG.json --store $STORE

# Phase 4: synthesize
LE normalize     --store $STORE --config config.json --bioportal
LE canonicalize  --store $STORE
LE mismatch      --store $STORE
LE fidelity      --store $STORE --config config.json
LE dashboard     --store $STORE
Invoke-Item "$STORE\dashboard.html"

# Phase 5: living refresh (steady state)
LE refresh --store $STORE --config config.json              # incremental; --full forces all phases

LE status --store $STORE --format text                      # where are we / next action (any time)
```

- Accepted (gate-verified, judge-relevant) studies land in `stores/<slug>/studies/`; off-topic in `_rejected/` (with a `relevance.reason`); citation-unverifiable in `_queue/`.
- The relevance judge is **fail-OPEN** (a study is kept and marked unjudged on judge outage); the citation gate is **fail-CLOSED** (unverifiable → `_queue/`). Opposite roles.
- `normalize --bioportal` grounds facet codes in verified BioPortal ontology ids before the LLM fallback (needs `bioportal_api_key`; degrades to LLM-only with a warning if absent). One-time bulk crosswalk backfill of the whole vocab: `LE crosswalk --config config.json`.

### Live smoke (manual, not in CI)
With valid keys and network, `find` hits PubMed + ClinicalTrials.gov and the OpenRouter judge live. Tests never touch the network (adapters use an injected fetcher; the judge and gate are faked via an injected `post` / `FakeGate`).

## Status

Full pipeline **P0–P5 shipped**, plus a post-P5 interactive-review UX track. **566 tests** (offline). Built:

- **P0** schema spine · **P1** find + digest · **P1.5** publication-primary pivot · **P1.6/P1.7** single → dual-reviewer relevance judge · state ledger + `/living-evidence` skill
- **P2** EXTRACT (PMC full-text/PDF, dual-extractor + verification judge, claim decomposition) · extraction schema **Tier-1** (GRADE/Synthesis/5-attr estimand/RWE) + **Tier-2** (RCT methods/Transparency)
- **P3** normalization **Tier-1** (vocab + LLM coding + CanonicalQuestion rollup) + **Tier-2** (validate-only enums, list coding, dual-normalizer, BioPortal crosswalk) · **mismatch map + same-question clusters** (the crux) · RWD design-focus presets
- **P4** dashboard (`dashboard.html`) + headline-fidelity audit + headline-vs-headline cross-study
- **P5** living/incremental `refresh`
- **BioPortal full normalizer backend** — verified ontology-id grounding before the LLM fallback (live-validated)

Post-P5 (the interactive-review UX track):

- **PDF ingestion** — PyMuPDF full-text extraction for non-PMC papers dropped in `fulltext/`
- **Progress tracking** — stage- and per-item progress frames on long-running phases (extract/normalize/fidelity/refresh) surfaced through `status`
- **Interactive in-session review** — `review-queue` (tiered/grouped flagged claims) + `reviews record` (merge-safe single-verdict overlay writes)
- **Study-type ontology** — 2-level `study_class`/`study_design` classifier driving class-based screening + a Layer-2 judge backstop
- **Text-facet corrections** — relabel text facets with `was`-lineage, then re-normalize from the corrected label
- **Review-UI normalization transparency** — facet code chips/ontology links, full-text locator, vocab panel + `LE vocab promote` (provisional-only, dry-run default)

Deferred (explicit-request-only): comprehensive mismatch-aware judge, target-PICO/weighted-axes/ontology-distance mismatch, COMET core-outcomes, scheduler, graph-DB backend, multi-domain corpus, rct-extractor/synthesis-ingestion/trial-surveillance. See `docs/specs/` + `docs/plans/`.
