# Webapp Design

**Status:** describes the current implementation<br>
**Audience:** contributors maintaining the Living Evidence Webapp

## 1. Purpose and scope

The Webapp is a browser-based interface for operating a Living Evidence project. It provides project setup, a guided research-protocol wizard, controls for running the evidence pipeline, status and history views, and access to generated Review and Dashboard artifacts.

It is a thin UI over the existing Python pipeline, not a second implementation of evidence processing. Pipeline logic and durable project data remain in `tools/` and `stores/<slug>/`; the Webapp collects input, calls those existing functions, records results in the shared state ledger, and renders them.

## 2. Technology and application shape

- **Server:** FastAPI, started through the `living-evidence-ui` console script.
- **Rendering:** Jinja2 server-rendered HTML templates under `src/living_evidence/webapp/templates/`.
- **Interaction:** HTML forms and ordinary page navigation. Most stage operations execute synchronously in the request handler; there is no background-job queue or separate frontend application.
- **Persistence:** project directories under the configured stores root; project status is read from and written to the existing `state.json` ledger.
- **Pipeline boundary:** Web routes call Python functions in `living_evidence.tools.*` directly. They do not shell out to the CLI for normal stages. Some integrations, notably citation verification, are subprocess-backed by the pipeline itself.

Application construction lives in `webapp/app.py`. `create_app(stores_root, config_path)` sets the stores root, configuration path, and Jinja template directory on `app.state`, then registers the route modules: `home`, `overview`, `protocol`, `stages`, and `checkpoints`. The default module-level application uses `stores` and `config.json`; the CLI entry point accepts `--stores-root`, `--config`, `--host`, and `--port`.

```text
Browser
  │ GET pages / POST form data / file uploads
  ▼
FastAPI route handlers ──────── Jinja templates
  │                               │
  ├── tools pipeline functions    └── rendered HTML
  ├── agent/provider adapters
  ├── state ledger + checkpoints
  └── project files in stores/<slug>/
```

## 3. User-facing workflow

The sidebar groups smaller pipeline phases into tasks that are easier to understand:

| User task | Webapp page(s) | Main output |
|---|---|---|
| Project library | `/` | List, create, or delete projects |
| Overview | `/store/{slug}` | Recommended next action, evidence counts, grouped Phase status, attention items, and links to available resources |
| Define the question | `/store/{slug}/protocol` | Confirmed research protocol and search query |
| Find & screen | `/store/{slug}/find` | Accepted studies, citation-review queue, rejected studies, trials, and run counts |
| Extract evidence | `/store/{slug}/extract` | Structured Claim nodes from available full text; supports manual full-text upload |
| Review claims (optional) | `/store/{slug}/review` | Generated review page and import of human review decisions |
| Synthesize evidence | `/normalize`, `/canonicalize`, `/mismatch` | Normalized vocabulary, canonical questions, distance map and clusters |
| Check fidelity | `/store/{slug}/fidelity` | Headline-versus-evidence assessment |
| Explore evidence | `/store/{slug}/dashboard` | Generated, self-contained evidence dashboard |
| History & recovery | `/store/{slug}/checkpoints` | Checkpoint listing, restore, and optional downstream replay |

The Overview presents user tasks alongside a more detailed Phase status check. For example, Find & screen groups the internal `find`, `digest`, `judge`, and `gate` records; the sidebar does not expose these as separate user tasks. `aggregate` is the ledger phase associated with the Canonicalize page. Dashboard availability is derived from the generated `dashboard.html` artifact.

This is the recommended workflow, not a global route-level lock: pages can be opened directly, while individual pipeline completion gates enforce important downstream prerequisites.

## 4. Route and page responsibilities

The router modules are the source of truth for endpoint behavior. The following is a functional index, not a substitute for their implementation.

| Route group | Endpoints | Responsibility |
|---|---|---|
| `home.py` | `GET /`, `POST /stores`, `POST /stores/{slug}/delete` | Enumerate projects; initialize a project and ledger; delete a project after exact-name confirmation |
| `overview.py` | `GET /store/{slug}`, `GET /store/{slug}/files/{filename}`, `GET /store/{slug}/api/claims-view` | Summarize workflow and evidence; serve generated HTML artifacts; return a read-only Claim projection |
| `protocol.py` | `GET/POST /store/{slug}/protocol`, plus `/narrow`, `/pico/apply`, `/pico/refine-done`, `/import`, `/confirm` | Guide, refine, import, and save a protocol |
| `stages.py` | `GET/POST /store/{slug}/{find,extract,review,normalize,canonicalize,mismatch,fidelity,dashboard}` | Render each stage page and invoke its pipeline runner; includes Find queue decisions, full-text ingestion, Review generation/import |
| `checkpoints.py` | `GET /store/{slug}/checkpoints`, `POST .../restore`, `POST .../replay` | List snapshots, create a safety snapshot before restore, and optionally re-run downstream stages |

The Claim projection endpoint accepts `granularity=contrast_specific` or `granularity=outcome_population`; it uses `claims.hierarchy.view_projection` and explicitly does not mutate scientific storage.

## 5. Pipeline and backend integrations

| Stage | Implementation called by Webapp | External services and behavior |
|---|---|---|
| Protocol assist | `tools.intent.refine.refine_picos`; `webapp.drafting.OpenRouterProtocolDrafter` | OpenRouter can suggest/refine PICOS, draft a PubMed query, and draft criteria. Query and criteria have deterministic fallbacks if the key is absent or drafting is unreachable. The user reviews and confirms the values before they are saved. Protocol JSON import validates against the `Protocol` model. |
| Find & screen | PubMed and ClinicalTrials.gov source adapters; `tools.pipeline.find_digest.run_find_digest` | PubMed uses optional `ncbi_api_key`; ClinicalTrials.gov is queried when the configured design/focus allows it. `citation_verify_cmd` is mandatory: the citation gate is fail-closed and unverifiable citations are queued. The OpenRouter dual-reviewer relevance judge is optional; without it, relevance judging is disabled rather than treated as a citation-verification pass. |
| Extract | `tools.pipeline.extract_run.run_extract`; `tools.ingest.run.run_ingest` for manual uploads | Requires `openrouter_api_key` for the configured dual extractor. A verifier can be disabled by config; full-text acquisition can use NCBI and Unpaywall configuration. Uploaded files are stored under `fulltext/ingest`, ingested, then extraction is re-run. |
| Review | `tools.review.generate.generate_review_html`; `tools.review.reviews_io.import_reviews` | Generates a standalone HTML review page. Decisions are exported from that page and explicitly imported into the project; import updates the content-keyed review overlay and records a `reviews-import` checkpoint. Review is optional. |
| Normalize | `tools.pipeline.normalize_run.run_normalize`; normalizer construction via the shared CLI helper | Uses the configured LLM backend (`openrouter`, `openai`, `anthropic`, or `claude-cli` for normalization) and can be configured BioPortal-first. Required API key depends on the selected backend. A completion gate can block Canonicalize until normalization is complete, unless the pipeline's explicit incomplete override is used. |
| Canonicalize | `tools.canonical.rollup.build_canonical_questions` | Creates PICO-grained CanonicalQuestion navigation while retaining compatibility boundaries for quantitative estimates. Supports role and hierarchy options and an explicit incomplete-normalization override with reason. |
| Mismatch | `tools.mismatch.compute.build_distance_map`, `tools.mismatch.cluster.build_clusters`; optional `picos_filter` | Writes pair distances and same-question clusters to `mismatch/map.json`; the threshold controls cluster strictness. The separate filter mode writes `mismatch/filter.json`. |
| Fidelity | `tools.fidelity.run.run_fidelity` | Uses the configured OpenRouter fidelity judge when a key is available. Without a key, the current Webapp supplies `FakeFidelityJudge`; this is not a live LLM assessment. |
| Dashboard | `tools.dashboard.build.build_dashboard` | Builds a self-contained `dashboard.html` artifact from current project data. |

Configuration is read from the configured JSON file by the route helpers. Relevant settings include API keys, `citation_verify_cmd`, source focus/design settings, the relevance-judge model trio, extraction/verifier models and chunking, normalization backend and resilience, and fidelity-judge model. `config.example.json` documents the available keys and defaults.

## 6. State, data, and generated artifacts

One project is one slug and one store directory:

```text
stores/<slug>/
  state.json                 # ProjectState: protocol, phase status, counts, decisions, checkpoints
  studies/                   # accepted Study nodes
  claims/                    # extracted Claim nodes
  trials/                    # trial records
  _queue/                    # unresolved citation-gate cases
  _rejected/                 # rejected records
  fulltext/                  # acquired and user-supplied source material
  review-<slug>.html         # generated Review UI
  reviews/<slug>.json        # content-keyed review overlay (after import)
  dashboard.html             # generated evidence dashboard
  mismatch/                  # map.json and optional filter.json
  _checkpoints/<phase>/vN/   # immutable phase snapshots
```

Schema nodes are persisted as JSON by the schema I/O layer; state and derived machine outputs include JSON files. Do not treat generated HTML or JSON reports as the canonical source of evidence: the schema nodes and project ledger are authoritative, and reports are rebuildable views.

Most pipeline-stage POST handlers follow the same sequence: validate the store and form input; call a pipeline function; record the result with the corresponding `record_*` ledger function; save state; create a checkpoint with `checkpoint_after`; render the stage result and next-step guidance. Review import has its own persistence sequence and records a `reviews-import` checkpoint. Dashboard generation writes the HTML artifact and records the current protocol version when the required phases are complete; it does not create a checkpoint.

Checkpoints snapshot the store by phase and version. The checkpoint catalog remains available after restore, while `active_checkpoints` records the selected snapshot independently. Legacy ledgers fall back to their recorded phase versions, and missing catalog entries are recovered from snapshots on disk. A phase that did not exist in the restored workspace has no active version. There are no isolated stage branches. Restore creates a pre-restore safety snapshot, restores the chosen snapshot, and then offers downstream replay as a separate action. Replay uses the same stage runner helpers as normal stage pages and stops at the first error.

The generated Review workspace defaults to system-flagged claims and retains an
All claims view. It offers awaiting-verdict, human-flagged, and decided views;
study navigation follows the active claim filter. The payload includes
`review_reasons` and pre-rendered `fulltext_html`. Markdown is rendered with
`markdown-it-py` (CommonMark plus tables, raw HTML disabled); quote highlighting
uses DOM text nodes to preserve the document structure. Raw source text remains
in the payload for the global locator and fallback display.

Review counters combine saved project verdicts with browser drafts. Direct review saves reuse the review import overlay and checkpoint workflow. Project-local terminology is recorded in `_audit/terminology.json`; term edits and field mapping decisions have revision checks and separate saves. Advanced management and its two exports cover PICO, data-source and confounder dimensions.
See [the operator walkthrough](../checkpoint-transfer-user-guide.md#24-review-the-imported-evidence)
for the exact counter meanings and persistence boundaries.

Generated Review and Dashboard pages are static artifacts embedded in their respective Webapp stage pages using an iframe. The web route refreshes Review artifacts from current project data when served. Standalone downloaded copies remain snapshots. Rebuild Dashboard to update its generated artifact. The generated-file route only serves the allowlisted dashboard and project Review HTML files, with cache revalidation headers.

## 7. Interaction and error-handling conventions

- Use FastAPI form parsing for browser submissions and `UploadFile` for file uploads.
- Use `TemplateResponse` for rendered pages and `RedirectResponse` (303) after operations intended to use Post/Redirect/Get.
- Wizard answers travel in hidden form fields between steps; there is no server-side session store. Confirming the wizard writes a `Protocol` and search query to `state.json`.
- Store lookup is centralized in route helpers and returns 404 when the slug has no project ledger.
- Invalid parameters use explicit HTTP errors; pipeline exceptions generally surface unless a route has a specific expected translation (for example, a normalization gate conflict).
- Keep network clients and pipeline behavior in existing adapters/functions. The Webapp should orchestrate them rather than implement a second copy of business logic.
- Stage runners are synchronous today. Long-running searches and model calls therefore occupy the request until they finish.

## 8. Local development

From the repository root:

```bash
pip install -e ".[ui]"
cp config.example.json config.json   # configure keys needed for live operations
living-evidence-ui
```

The default address is `http://127.0.0.1:8000`. `config.json` is local configuration and should not be committed. For a local layout check, Find includes a synthetic, read-only offline preview; it makes no source/API calls and does not save demo records to the project.

Focused Webapp tests live in `tests/webapp/` and cover project home, Overview, protocol wizard/import, stage pages, Find triage, Claim views, canonicalization roles, version selection, and checkpoint restore/replay. Pipeline and generated-page tests live alongside the broader `tests/` suite.

## 9. Current limitations and contributor guidance

1. **Synchronous execution:** Find, Extract, and synthesis operations run in the web request. There is no job queue, progress polling, or cancellation.
2. **External-service dependency:** live stages need the relevant configuration and services. The offline Find preview is only a UI preview and does not simulate the whole pipeline.
3. **Explicit Review round-trip:** Review decisions can be saved through the same-origin direct-save endpoint, which persists the overlay and records a checkpoint. Export/import remains available for offline handoff.
4. **Shared mutable store:** checkpoint restore replaces store content. It is a recovery mechanism, not branching or concurrent multi-user version control.
5. **Local-tool posture:** the current app is designed as a local workflow UI, not a multi-user service with authentication, authorization, or job isolation.
6. **Generated artifact freshness:** template changes require rebuilding the corresponding project artifact before users see them.

When changing the Webapp, keep the pipeline in `tools/`, preserve the state-ledger and checkpoint conventions, update the corresponding Jinja template and focused tests, and document any intentional change in the workflow or external-service behavior here.

## 10. Code map

| Concern | Location |
|---|---|
| App factory, router registration, CLI entry point | `src/living_evidence/webapp/app.py` |
| Project selection and lifecycle | `src/living_evidence/webapp/routes/home.py` |
| Overview, Phase status, generated-file serving, Claim projection | `src/living_evidence/webapp/routes/overview.py` |
| Protocol wizard and import | `src/living_evidence/webapp/routes/protocol.py` |
| Stage page handlers and pipeline orchestration | `src/living_evidence/webapp/routes/stages.py` |
| Checkpoint restore and replay | `src/living_evidence/webapp/routes/checkpoints.py` |
| Protocol LLM drafting and deterministic fallback | `src/living_evidence/webapp/drafting.py` |
| Checkpoint version display helpers | `src/living_evidence/webapp/versioning.py` |
| Shared layout and navigation | `src/living_evidence/webapp/templates/base.html` |
| Stage and wizard templates | `src/living_evidence/webapp/templates/stages/`, `templates/protocol/` |
| Webapp behavior tests | `tests/webapp/` |

## Protocol changes and result freshness

Saving a changed confirmed protocol (including its search query) creates a whole-store
`protocol` checkpoint before the change. Existing evidence and generated pages remain
available, while phase statuses reset to pending (Extract is blocked), source watermarks
are cleared, and `protocol_changed_at` records the change. The next extraction reprocesses studies under the new scope and uses a protocol-specific chunk-cache namespace, so old cached drafts do not silently bypass the update. Unchanged Webapp saves are no-ops.
Project pages warn when retained results predate the plan, and stale generated HTML is
served with a historical-results notice. A dashboard is recommended as current only
when its recorded protocol version matches the plan after a change.

The wizard carries a baseline of the research question and PICO alongside draft answers.
When users return to PICO and change that scope, they choose **Regenerate & review** or
**Keep & edit manually** before continuing. Regeneration updates the query, inclusion,
exclusion, and scope together; nothing is persisted until final confirmation. Explicit
AI refinement from the confirmation page already regenerates those dependent fields.

Restore retains the complete checkpoint catalog, including the pre-restore safety
snapshot, and restores the selected scientific state and active snapshot pointers.
The immutable snapshot files themselves are never rewritten.
