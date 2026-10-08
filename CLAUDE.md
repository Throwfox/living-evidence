# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

A living evidence-synthesis system for GLP-1 RA literature. The thesis (README): GLP-1 confusion is a **question–design–data mismatch** problem, so every study is decomposed into one structured schema that makes the mismatch explicit and computable. The evidence table, knowledge graph, mismatch map, and dashboard are all *renderings of that one schema*.

## Commands

```bash
pip install -e ".[dev]"                 # requires Python >=3.11
cp config.example.json config.json      # fill in API keys (gitignored)
pytest                                   # ~570 tests, fully offline (no network)

pytest tests/test_extractor.py                       # one file
pytest tests/test_cli.py::test_find_writes_store     # one test
pytest -m smoke                          # opt-in tests that touch real PDFs/network; auto-skip if assets absent
pytest -m "not smoke"                    # explicitly exclude them (they already auto-skip)
```

There is no separate lint/format config; correctness is enforced by the test suite.

The CLI is the product. It is a single argparse entry point — every capability is a subcommand:

```bash
python -m living_evidence.tools.schema.cli <subcommand> ...   # or the `living-evidence` console script
```

Subcommands: `init`, `intent`, `find`, `extract`, `normalize`, `canonicalize`, `mismatch`, `fidelity`, `dashboard`, `refresh` (the P0–P5 pipeline); plus `status`, `decide`, `validate`, `read`, `rescreen`, `crosswalk`, `ingest`, `review-ui`, `review-queue`, `vocab promote`, `reviews import|record`. See the README for a full end-to-end run.

Note: this repo is developed on Unix; README examples use bash and a `.venv`. On Windows use the Bash tool for those, or translate paths.

## Architecture — the parts that span files

**Two hard layers, deliberately separated (keep them separated):**

- `src/living_evidence/tools/` — **framework-agnostic Python**: schema, pipeline orchestration, sources, state ledger, CLI. No LLM and no HTTP dependency. This is what the test suite covers exhaustively.
- `src/living_evidence/agent/` — **swappable LLM backend** (OpenRouter today). Everything here sits behind the `IntelligenceAgent` Protocol in [interfaces.py](src/living_evidence/agent/interfaces.py). Step granularity is intentionally fine so the backend can be replaced cheaply.

**The CLI orchestrates; the skill shells the CLI.** The `/living-evidence` skill (in `skills/living-evidence/`) is a thin host that clarifies intent and sequences phases — it owns no business logic and every action is a call to a tested CLI subcommand. When adding a capability, add a CLI subcommand with tests; do not push logic into the skill.

**The schema is the spine.** [schema/models.py](src/living_evidence/tools/schema/models.py) defines pydantic node types — `Study`, `Claim`, `CanonicalQuestion`, `Trial` — each tagged with a `node_type` literal. Nodes persist as **Markdown files with YAML frontmatter** via [schema/mdio.py](src/living_evidence/tools/schema/mdio.py) (`read_node`/`write_node`), not a database. The **claim grain is outcome × population × intervention** — one study produces multiple `Claim` nodes. Downstream tools (`normalize`, `canonicalize`, `mismatch`, `fidelity`, `dashboard`) all read and enrich these same nodes.

**The store is per-project and gitignored.** One **slug** = one **store dir** (`stores/<slug>/`) = one `state.json`. A store holds `studies/`, `_queue/`, `_rejected/`, `trials/`. Data, not code — everything under `stores/*` is gitignored.

**The state ledger drives the workflow.** [state/ledger.py](src/living_evidence/tools/state/ledger.py) defines `ProjectState` with a fixed `PHASES` tuple, the screening `Protocol`/`Picos`, dated `Decision`s, and source watermarks. Pipeline runs map their result dicts back onto phase status via `record_*` functions; `status` renders the phase table + the single recommended next action.

**Two gates with opposite failure policies — do not conflate them:**
- **Citation gate — fail-CLOSED.** `find` will not accept a study whose identifiers don't verify. Verification is delegated to the vendored **`citation-verify`** package at `skills/citation-verify/` (its own package, own venv, own tests). This repo **never imports it** — [digest/cite_gate_launcher.py](src/living_evidence/tools/digest/cite_gate_launcher.py) shells out via `citation_verify_cmd` and pins the tool's own interpreter. Unverifiable → `_queue/`. `find` refuses to run if `citation_verify_cmd` is unset (the gate is mandatory); an unreachable gate at run time queues each affected study (fail-closed) rather than aborting.
- **Relevance judge — fail-OPEN.** The dual-reviewer judge ([find/relevance.py](src/living_evidence/tools/find/relevance.py), agent side in `agent/dual_reviewer_judge.py`) screens for topical fit; on judge outage a study is kept and marked unjudged, and one reviewer failing no longer discards the other's verdict (a single-reviewer verdict is kept, flagged, and never rejects). Off-topic → `_rejected/` with a reason.

**Review decisions are content-keyed and survive re-runs.** The review overlay ([review/](src/living_evidence/tools/review/)) keys human verdicts to claim content, so approve/reject/flag/correct decisions persist across re-find and re-extract. Writes are merge-safe single-verdict operations.

## Testing conventions (important — mirror these)

Tests **never touch the network**. Adapters take an **injected fetcher**; the LLM judge/extractor take an injected `post`; the citation gate is faked via `FakeGate`. When you add anything that hits PubMed / ClinicalTrials.gov / OpenRouter / BioPortal, thread the dependency through as a parameter so it can be faked — do not hardcode a real client. Reserve the `smoke` marker for the rare test that genuinely needs a real PDF or network (it auto-skips when the asset is absent).

## Config

`config.json` (gitignored; see `config.example.json`) holds `ncbi_api_key`, `openrouter_api_key`, `bioportal_api_key`, the mandatory `citation_verify_cmd` + `cite_verify_home`, the `relevance_judge` model trio (reviewer A / reviewer B / tiebreaker), and `models` (classify/extract). With no `openrouter_api_key`, `find` runs with judging disabled rather than failing.

## Where to read more

`docs/specs/` (design + build specs, dated) and `docs/plans/` (implementation plans, dated) document every phase and feature. Start with `docs/specs/build-spec-v1.md`.
