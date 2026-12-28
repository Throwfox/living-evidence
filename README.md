<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/logo/logo-wordmark-dark.svg">
  <img src="assets/logo/logo-wordmark.svg" alt="Living Evidence Synthesis" width="414">
</picture>
 
# living-evidence
 
Living Evidence builds a review of the published evidence on a clinical question and keeps it up to date. You describe the question. It searches multiple data sources, screens the records, reads the full texts, pulls out every estimate the studies report, maps their terms to standard vocabularies, and groups the estimates by clinical question. When new papers appear, it runs again and adds them, so the review does not go out of date once it is written.
 
Evidence on a treatment often looks contradictory because studies answer different questions, with different designs and data. Living Evidence breaks each study down into one structured record, so these differences can be seen and compared. For each question, it lists the studies side by side and shows where in the paper each number comes from. It never pools them into one number. The evidence table, the knowledge graph and the dashboard all show that record.
 
- **Models read, rules group.** Models screen the records, extract the findings, map the terms and classify the estimates, each time with two models and a third to settle disagreements. Fixed rules, not a model, decide which estimates answer which question.
- **Every number can be checked.** Each estimate keeps the passage, table, or figure it was taken from, and the abstract of each study is checked against its findings.
- **Costs are shown first.** Every step that calls a model shows its estimated cost and runs only when you confirm, and a project budget stops the runs once it is used up.
- **Any topic.** The question comes from the protocol you write, and the grouping from a profile file. Profiles ship for diabetes and obesity drugs with cancer and with fracture.
 
## See it online
 
The first use case is glucagon-like peptide-1 receptor agonists (GLP-1 RA) and cancer risk. Two versions run on it, and both have a **How to read** tour.
 
| | Address | What it shows | Access |
|---|---|---|---|
| **Dashboard** | <https://glp1.living-evidence.fyi/> | Each clinical question with its studies side by side, and for every number, where in the paper it comes from. Nothing is pooled. | Open to everyone |
| **Demo of the app** | <https://demo.living-evidence.fyi/> | The whole web app, read-only, on the same review: every step from the protocol and the search to the dashboard. Nothing can be run or changed. | On request: email [daihao@iu.edu](mailto:daihao@iu.edu) |
 
You can use it in two ways: the [web app](#opening-the-web-app) or the [command line](#command-line). Both run the same steps. The results can also be shown to others, as a [public website](docs/public-site.md) or as a [read-only copy of the app](docs/demo-server.md).
 
## The steps
 
A project goes through six phases, one at a time. Every step that costs money shows its estimate first.
 
1. **Phase 0, intent.** A project gets a `<slug>` (a hyphenated topic, such as `glp1-cancer`), which fixes the location at `stores/<slug>`. `init` creates the `state.json` ledger. The protocol sets out each part of the question (PICOS, and numbered inclusion and exclusion criteria) and a detailed `scope_string`; `intent` saves it.
2. **Phase 1, find and screen.** Searches PubMed for observational real-world studies, or PubMed and ClinicalTrials.gov when `design_screen.focus` is `all`. Removes duplicates, runs the **dual-reviewer relevance judge** (two model families and a tiebreaker), then the **fail-closed citation gate**, and writes the store. Shows what was accepted, rejected and queued.
3. **Phase 2, extract.** Finds the full text (PMC open-access XML, or a PDF you put in `fulltext/`) and runs **two extractors and a verification judge**. Each study becomes `Claim` nodes, one per outcome × population × intervention, with their GRADE, RWE, estimand and synthesis structure.
4. **Phase 3, review.** Writes one HTML file in which you approve, reject, flag or correct each claim beside its evidence. Decisions are tied to the content of a claim, so they **survive a new search or extraction**.
5. **Phase 4, check, standardize, classify, group.** `abstract-check` (each study's abstract against its extracted findings) → `standardize-terms` (SNOMED CT, RxNorm and ATC for every finding, from an Athena vocabulary index) → `classify-estimates` (each estimate's analysis type, adjustment and direction) → `group-by-question` (clinical questions, one estimate per study; nothing is pooled) → `dashboard`. See [From findings to questions](#from-findings-to-questions) below. The older `normalize`, `canonicalize` and `mismatch` commands still exist but are no longer on this path.
6. **Phase 5, refresh.** `refresh` searches for papers added since the last run, screens and extracts the new ones, then runs the steps of Phase 4 again. Studies, standard terms and estimate classes already paid for are kept and reused; only new or changed findings reach a model.
 
At any point, `status` shows the phases (only results this project holds), the counts, the decisions and the recommended next action. `decide` records a decision in the ledger, as an audit trail.
 
> A project is one **slug** = one **store** = one `state.json`. The slug and store location are chosen *before* any search.
 
## Layout
 
- `src/living_evidence/tools/`: Python that depends on no framework, LLM or HTTP library (schema, pipeline, sources, state ledger, CLI).
- `src/living_evidence/agent/`: the LLM backend, which can be swapped (OpenRouter today).
- [`docs/specs/webapp-design.md`](docs/specs/webapp-design.md): the web app's architecture, user workflow, routes, backend integrations, persistence, and notes for local development.
- [`docs/checkpoint-transfer-user-guide.md`](docs/checkpoint-transfer-user-guide.md): backing up a project, sharing it as one file, and opening a shared one, in the web app and on the command line.
- `stores/<slug>/`: the data of one project as JSON files: `studies/`, `claims/`, `_queue/`, `_rejected/`, `_excluded/` (findings of studies excluded by hand), `trials/`, `state.json`, and after synthesis `standard_codes/`, `estimate_labels/`, `synthesis/`. Gitignored (data, not code).
- `docs/specs/`: design and build specs.
 
## Setup
 
Works on macOS and Linux. You need Python 3.12 or newer (`brew install python@3.12`, or `sudo apt install python3.12 python3.12-venv`).
 
**1. Install the release.** Install from the `v1.0-beta.2` tag: `main` is still at `v0.9` and does
not have the synthesis steps.
 
```bash
git clone --branch v1.0-beta.2 https://github.com/Throwfox/living-evidence.git
cd living-evidence
./scripts/install.sh          # builds .venv and the citation gate's own venv, creates config.json
source .venv/bin/activate
pytest                        # about 2,070 tests, offline, under a minute
```
 
In a clone you already have: `git fetch --tags && git checkout v1.0-beta.2`, then run
`./scripts/install.sh` again. The script is safe to run again: it reuses the environments and
never overwrites `config.json`. To install by hand instead: `pip install -e ".[dev]"` into a
Python 3.11+ environment, then build the citation gate's environment as described below.
 
**2. Add your OpenRouter key.** Every paid step (screening, extraction, the abstract check,
`standardize-terms`, `classify-estimates`) calls models through OpenRouter. Create a key at https://openrouter.ai/keys and put it
in `config.json` (gitignored; never commit it) as `"openrouter_api_key"`. An NCBI key
(https://www.ncbi.nlm.nih.gov/account/) is optional and raises PubMed's rate limit.
 
**3. Download the Athena vocabularies** for `standardize-terms` and
`group-by-question`, and build their index: see
[The Athena vocabulary download](#the-athena-vocabulary-download) below. Opening a dashboard
someone else built does not need them.
 
The example config already holds the settings the pipeline uses; normally only the keys need
filling in:
 
```json
{
  "openrouter_api_key": "…",
  "ncbi_api_key": "…",
  "unpaywall_email": "you@example.org",
  "models": {"intent": "anthropic/claude-sonnet-4.6"},
  "design_screen": {"focus": "rwd"},
  "relevance_judge": {
    "reviewer_a_model": "anthropic/claude-haiku-4.5",
    "reviewer_b_model": "google/gemini-3-flash-preview",
    "tiebreaker_model": "anthropic/claude-sonnet-4.6",
    "tiebreaker_enabled": true
  },
  "extract": {
    "extractor_a_model": "anthropic/claude-haiku-4.5",
    "extractor_b_model": "google/gemini-3-flash-preview",
    "judge_model": "anthropic/claude-sonnet-4.6",
    "numeric_claims_only": true
  },
  "standard_vocab": {"athena_dir": "athena", "index_path": ".cache/athena-index.sqlite"},
  "synthesis": {
    "profile": "diabetes-drugs-cancer",
    "code": {"model_a": "openai/gpt-6-luna", "model_b": "anthropic/claude-haiku-5.5", "judge_model": "openai/gpt-6.1-terra"},
    "label": {"model_a": "openai/gpt-6-luna", "model_b": "anthropic/claude-haiku-5.5", "judge_model": "openai/gpt-6.1-terra"}
  }
}
```
 
| Setting | What it decides |
|---|---|
| `models.intent` | The question-refinement model (`intent-refine` and the Protocol page). It does not screen or extract. The older name, `models.classify`, still works. |
| `design_screen.focus` | `rwd` (default) keeps observational real-world studies and searches PubMed only; `all` also keeps trials and reviews and searches ClinicalTrials.gov. |
| `relevance_judge` | The two screening models and their tiebreaker. Without `openrouter_api_key`, `find` runs with screening off and nothing is screened out. |
| `extract` | The two models that read each paper and the judge that reconciles them; the same three verify the findings unless a `verify` block names others. |
| `extract.numeric_claims_only` | `true` leaves out findings reported in words only. The built-in default, when the setting is absent, is `false`. |
| `standard_vocab` | Where the Athena files and their index are. |
| `synthesis` | `code`: the models for `standardize-terms`. `label`: the models for `classify-estimates`. `profile`: the default grouping profile. |
 
- **Every paid command prints the settings it will use** before it starts, defaults included, on
  stderr. The web app shows them beside the estimate.
- **A setting nothing reads is reported**, by every command that takes `--config` and on the web
  app's Setup page, so a misspelt name is not silently ignored. Names that start with `_` are
  comments.
- A value left as `REPLACE_ME` counts as not set; it is never sent to a service.
- Changing the extraction settings does not re-extract anything (see [Cost controls](#cost-controls)).
- Settings for the older `normalize` and `crosswalk` commands (`llm_backend`, `normalize`,
  `bioportal_api_key`, `openai_api_key`, `anthropic_api_key`) go in a `"legacy"` block. The main
  path does not use them.
 
## Citation gate (required, on by default)
 
`find` will not accept a study unless its identifiers verify against authoritative sources. The gate is **fail-closed**: an unverifiable citation is queued, never silently accepted. Verification is delegated to the **`citation-verify`** tool, vendored in this repo at [`skills/citation-verify/`](skills/citation-verify/) (its own Python package, environment and tests). The pipeline never imports it; it runs it as a subprocess.
 
The gate needs no configuration. `scripts/install.sh` builds the tool's environment, and `find` runs it with the same interpreter that runs `living-evidence`, reading keys from the same `config.json`.
 
Before it searches or pays for any screening, `find` (and `refresh`) checks that the gate can start. If it cannot, the command stops with `citation gate cannot start: …` and nothing is searched or screened. The usual fix is to run `./scripts/install.sh` again.
 
A gate can start and still be unable to verify anything (no network, a cache directory it cannot write). So after the search and before the first screening call, `find` also makes one real lookup through the gate, and stops with `citation gate cannot verify: …` if it gets no verdict.
 
Check the gate on its own with a real lookup (uses the network, costs nothing):
 
```bash
python -m living_evidence.tools.digest.cite_gate_launcher --self-check
python -m living_evidence.tools.digest.cite_gate_launcher "PMID:38564681"
```
 
Optional overrides in `config.json`: `cite_verify_home` (a different copy of the tool) and `citation_verify_cmd` (a different gate command altogether, used exactly as given). To build the tool's environment by hand: `cd skills/citation-verify && python3.12 -m venv .venv && .venv/bin/pip install -e .`
 
The Find page includes a read-only offline preview with synthetic sample records for local UI development. It makes no external service calls and does not save data to the project store. The preview is only for checking the Find page layout; use the normal workflow for actual evidence synthesis.
 
## From findings to questions
 
After extraction, four commands check the findings and turn them into questions with one estimate
per study:
 
```bash
living-evidence abstract-check     --store stores/<slug> --dry-run   # what it would cost
living-evidence abstract-check     --store stores/<slug>
living-evidence standardize-terms  --store stores/<slug> --dry-run
living-evidence standardize-terms  --store stores/<slug>
living-evidence classify-estimates --store stores/<slug> --dry-run
living-evidence classify-estimates --store stores/<slug>
living-evidence group-by-question  --store stores/<slug>             # no model, no cost
living-evidence dashboard          --store stores/<slug>
```
 
| Step | Command | Older name, still accepted | Written to |
|---|---|---|---|
| Abstract check | `abstract-check` | `fidelity` | `fidelity/` |
| Standardize terms | `standardize-terms` | `code` | `standard_codes/` |
| Classify estimates | `classify-estimates` | `label` | `estimate_labels/` |
| Group by question | `group-by-question` | `synthesize` | `synthesis/` |
 
The folders, the ledger phases and the spend totals keep the older names, so existing projects and
bundles open as before.
 
- **`repeats`** (free, and run by `extract` itself on the studies it just read) keeps one finding per estimate. A paper prints one estimate in its abstract, results, a table and a figure. Findings of one study with the same comparison, population, outcome, measure, value, interval, time window and analysis are one estimate; so are two that differ only in decimals, or where one lacks the interval. The others move to `repeats/` with where each was printed, and `--undo` puts them back. When only one bound of the interval differs it is a conflict: the kept one is the interval the estimate can belong to, then the one printed most often, then a table or figure over running text. A finding can also note another number printed beside it: `--finding c_... --mark conflict` says the paper prints that one result with two values, and `--mark different` that the note is about another result. With `--same-as c_...`, `--mark conflict` also sets the finding aside. When no finding holds the second value, write it down with `--other "HR 0.91 (0.84-0.99)" --other-place "results text"`; the `--note` is shown on the dashboard. The dashboard names the other value of every conflict. Pairs whose descriptions leave a doubt are only listed. `--dry-run` counts and changes nothing; `--list` shows what to look at; `--same-as` and `--mark` record a decision. The web app has the same lists on the Extract page.
- **`abstract-check`** checks that the results stated in each study's title and abstract match its extracted findings. Background, recommendations and sample descriptions are not judged. A result is supported, overclaimed, or missing a caveat. When no finding backs it, a second call looks in the stored full text and tells apart a result that was not extracted, one the paper gives only in words, and one the paper's text does not report; a passage counts only if it is really in the paper, otherwise the result stays "unsupported". It does not resume: running it again checks every study again and pays again. `--study-id s_...` checks one study again and keeps the other results. `abstract-results` lists what was found, worst first, with the findings compared and the studies whose results are only in words; `abstract-review s_... --note "..."` marks a study as reviewed and `--flag` also marks it on the dashboard. Both are free, and the notes are kept in `reviews/<slug>.json` when the check runs again. The web app shows the same list on the Abstract check page.
- **`standardize-terms`** maps the population, intervention, comparator and outcome of every finding to SNOMED CT, RxNorm and ATC. Two models split each term and pick among candidates retrieved from the vocabulary; a third settles disagreements. Each distinct term is mapped once and cached, so a rerun pays only for new terms. Output: `standard_codes/`, one file per claim.
- **`classify-estimates`** records, for each numeric finding, whether it is a main, sensitivity or subgroup analysis, how fully it is adjusted, whether the authors call it primary, and which way round the ratio is. It reads the extracted fields and the quoted sentence, not the article. Output: `estimate_labels/`, with `reviewed: false` on every record.
- **`group-by-question`** groups findings into clinical questions (population group × drug class × comparator class × outcome group), expresses every ratio as the index drug versus the comparator, and picks one estimate per study, question and kind of ratio by fixed rules. Which arm a ratio is relative to comes from the finding's own wording; failing that, from the study's design when it makes a single comparison; failing that, from the study's other findings on the same comparison, when all the clear ones have the same reference arm (marked "inferred from the study's other findings"). Otherwise the estimate is left out. A ratio whose name says it is crude ("Crude HR", "uOR") counts as unadjusted whatever the models said. Hazard, risk, odds and rate ratios are kept apart and never compared with each other. An outcome that counts cancer together with something else (cirrhosis or liver cancer, cancer or death) is a question of its own, "Composite outcome including liver cancer", and never stands for the cancer; benign and malignant tumours together are kept apart in the same way. Groups made only of cancers stay cancer questions. When a finding's population names no condition, the one in the study's own eligibility text is used, or type 2 diabetes when everyone was starting a diabetes drug; both are marked on the dashboard. A term the models could not settle can be settled by a person with `term-decision` (kept in `reviews/term-decisions.json`, used by this step, and untouched by reruns); `--means leave_out` leaves it without a code on purpose. The Standardize terms page has buttons for the same. `first-authors` looks up each included study's first author at PubMed (free, kept in `first-authors.json`), so studies are named "Kanwal 2024"; the web app does this when it builds the dashboard. Nothing is pooled. Terms or classes recorded for an earlier version of a finding are not used. Output: `synthesis/synthesis.json`.
- **`dashboard`** writes `dashboard.html`, one file that opens without the app and without the internet. It has an index of the questions and a page for each. The index opens on the questions where at least two studies give the same kind of ratio for any GLP-1 RA; under "Also show" you can add the questions with one study, those without a comparable ratio (HR, RR, OR or IRR), and those that mix GLP-1 RAs with other drugs. Search reads the words it knows (a cancer, a drug, a comparison, a population) into filters, and the address of the page holds them. A drug can be any GLP-1 RA, GLP-1 RAs with tirzepatide, or one drug. A question's page has one list and one scale for each kind of ratio, the main estimate of every study with labels for what limits it, the study's other estimates under Analysis, and for the selected study where the number comes from and why it was picked. Tables and plots can be saved. Nothing is pooled, and studies are never counted for or against. The page says so when the question groups are older than the findings, standard terms, estimate classes or grouping rules they were built from; run `group-by-question` again.
- **`export-site`** (free) writes the same questions as a public website to `public-site/<project>/`: no internal notes, reviewer actions, costs or IDs, and passages of at most 20 words (`public_site.passage_words` in `config.json`). The folder is checked for anything private before it is kept, and nothing is put online. [docs/public-site.md](docs/public-site.md) says how to publish it, locked first.
 
Every step page has two views, chosen with the switch at its top and remembered by the browser. **Simple**, shown first, says where the step stands in one line and lists what needs a person, ranked by its effect on the dashboard, with buttons to act; the lists are folded below. A step that still has to run shows its cost unfolded. **Detailed** shows everything at once. `summary <step>` prints the same as JSON (`--format text` to read it); it is free and changes nothing.
 
Every step page lists what the step saved, with filters: records and decisions (Find & screen), studies with their full text, findings and cost (Extract), terms with both models' answers (Standardize terms), and estimates with each model's reason (Classify estimates). `results <step>` prints the same as JSON (`--needs-look` for the terms or estimates worth checking). All of it is read from the project's files and costs nothing.
 
`screening` prints the flow of records, PRISMA style. `--exclude s_...` or `--include s_...` with `--note` changes a decision by hand: an excluded study's findings move to `_excluded/`, an included one must still pass the citation check, later searches keep the decision, and `--undo s_...` takes it back. Run `group-by-question` again afterwards. `--counts SCREENED INCLUDED EXCLUDED` adds the counts of a search this project did not run; the flow marks them as entered by hand.
 
A mistake in a finding's wording is corrected with `reviews record KEY approve --kind estimate --correct "comparator.label=..."` (KEY is the finding's `review_keys.estimate`), then `reviews apply`, which writes the corrections to the findings the later steps read. A number is corrected the same way (`--correct "finding.value=0.87 CI 0.81-0.95"`). An estimate classified wrongly is corrected with `reviews label --finding c_... --analysis-type sensitivity`. All are free. Run the steps after Extract again; they redo only what changed.
 
`status` and the web app say which of these comes next. The design is in [`docs/specs/2026-12-01-synthesis-design.md`](docs/specs/2026-12-01-synthesis-design.md).
 
Grouping lists (population groups, drug classes, comparators, outcome groups, the index drug) live in a profile file. `diabetes-drugs-cancer` ships and is the default. For another topic pass `--profile <name or path>` to `standardize-terms` or `group-by-question` once: the project remembers it, and later runs (including `refresh`) use it. `synthesis.profile` in `config.json` sets a default for projects that have not named one.
 
### The Athena vocabulary download
 
`standardize-terms` and `group-by-question` need the OHDSI Athena vocabularies. They are large and licensed, so they are not in this repository and must never be committed (`athena/` and `.cache/` are git-ignored).
 
1. Create a free account at https://athena.ohdsi.org and open **Download**.
2. Select these four vocabularies: **SNOMED**, **RxNorm**, **RxNorm Extension**, **ATC**. Others do no harm but are not used.
3. Download the ZIP when the email arrives and unzip it into `athena/` at the top of this repository. The files used are `CONCEPT.csv`, `CONCEPT_SYNONYM.csv` and `CONCEPT_ANCESTOR.csv`. Keep `VOCABULARY.csv` too if it is in the ZIP: it carries the release version.
4. Build the index (about a minute; the result is about 300 MB):
 
```bash
living-evidence vocab-index build     # reads athena/, writes .cache/athena-index.sqlite
living-evidence vocab-index info      # which release the index holds
```
 
To keep the files elsewhere, set `standard_vocab.athena_dir` and `standard_vocab.index_path` in `config.json`. Relative paths start at the folder that holds `config.json`. `vocab-index info` reports the release from `VOCABULARY.csv` when present, and otherwise the latest concept date of each vocabulary.
 
## Cost controls
 
Model calls cost money, so three things guard them. The web app shows the same dry-run estimate before every paid step and runs it only after you confirm; its runs stop at the project budget and record their spend. `--max-cost` is command-line only.
 
- **Nothing is extracted again just because the software or the model settings changed.** `extract` pays for a study only when it is new, its last extraction was incomplete, or its full text is new or changed. Studies extracted with an earlier version or recipe are kept as they are; `--reextract-outdated` redoes them.
- **Dry run.** `living-evidence extract --store stores/<slug> --dry-run` lists the studies that would be extracted, the model calls that would be made and the estimated cost. It calls no model, uses no network and writes nothing. `abstract-check`, `standardize-terms` and `classify-estimates` have the same option, and `find --dry-run` counts the records in PubMed (free) and prices screening them.
- **Find screens every record.** `find` and `refresh` screen every record PubMed has for the search, so check the dry run of a new search first. `--retmax N` screens at most N and says how many it left out; a `refresh` limited that way keeps its search date, so the rest are not lost. PubMed returns at most 10,000 records for one search; a larger one is refused.
- **One study again.** `living-evidence extract --store stores/<slug> --study-id s_... --dry-run` prices reading one study again; without `--dry-run` it reads the whole stored text afresh and replaces that study's findings. Afterwards the study needs `abstract-check --study-id`, `standardize-terms`, `classify-estimates` and `group-by-question` again.
- **Caps.** `--max-cost USD` on `find`, `extract`, `abstract-check`, `standardize-terms`, `classify-estimates`, `normalize` and `refresh` stops a run once its model calls have cost that much. `living-evidence budget --store stores/<slug> --set 50` caps the whole project, and `status` shows what has been spent. A run that reaches a cap exits with code 3. `extract` keeps the studies and chunks it finished and continues from there when run again; the other stages start again from the beginning, so raise the cap before re-running them.
 
Spend is what OpenRouter reports for each call (the `claude-cli` backend for `normalize` has no per-call cost and is not counted). Estimates use averages recorded on this project's October 2026 extraction runs, so treat them as approximate.
 
## Opening a shared project (the GLP-1 × cancer bundle)
 
A project can be shared as one file (`.lecp.zip`). It holds the findings, their standard terms and estimate classes, the question groups, the dashboard and the saved
model answers, so opening it needs no model calls and no Athena download:
 
```bash
living-evidence checkpoint-bundle-import path/to/GLP-1-x-Cancer__dashboard__v1__….lecp.zip \
    --target-store stores/glp1-cancer
open stores/glp1-cancer/dashboard.html     # Linux: xdg-open; Windows: Invoke-Item
living-evidence status --store stores/glp1-cancer --format text
```
 
In the web app, use **All projects → Open a shared project** instead, and upload the file or choose
it from `checkpoint-bundles/`; the project then opens on its dashboard, where **Project steps** leads to the steps.
 
Nothing is extracted again on import: `extract` and `classify-estimates` dry runs on the imported store show
no calls to make, and so does `standardize-terms` once the Athena index is built. Bundles contain article full text: share them only through storage
approved for that, never through git (`checkpoint-bundles/` is git-ignored). To make one:
`living-evidence share --store stores/<slug>`, or **Back up & share** in the web app.
 
## A small topic, end to end
 
The commands below are the ones used to test this release on a new topic (GLP-1 RA and fracture
risk, PubMed limited to recent publications). Every paid step has a dry run; the project budget
stops the whole run at a cap.
 
```bash
LE() { python -m living_evidence.tools.schema.cli "$@"; }
STORE=stores/glp1-fracture
 
LE init "$STORE" --query "GLP-1 RA and fracture risk"
LE intent --store "$STORE" --from protocol.json          # research question, PICOS, inclusion/exclusion, scope
LE budget --store "$STORE" --set 50                      # stop everything at $50 of model calls
 
LE find --query-file query.txt --store "$STORE" --config config.json --dry-run   # records found, cost
LE find --query-file query.txt --store "$STORE" --config config.json
LE acquire-fulltext --store "$STORE" --config config.json  # free: fetch open full text first ...
LE extract --store "$STORE" --config config.json --dry-run # ... so the dry run can price the extraction
LE extract  --store "$STORE" --config config.json
LE abstract-check     --store "$STORE" --config config.json --dry-run   # then without --dry-run
LE standardize-terms --store "$STORE" --config config.json --profile diabetes-drugs-fracture --dry-run
LE standardize-terms --store "$STORE" --config config.json --profile diabetes-drugs-fracture
LE classify-estimates --store "$STORE" --config config.json --dry-run
LE classify-estimates --store "$STORE" --config config.json
LE group-by-question  --store "$STORE" --config config.json      # uses the profile the project remembers
LE dashboard  --store "$STORE" && open "$STORE/dashboard.html"
```
 
On that topic the search returned 24 records; 11 were accepted, 6 had open full text and were
extracted (169 findings), and the whole run cost $9.40. Studies without open full text are listed
by `extract` with recovery routes; drop a PDF in `$STORE/fulltext/` to include one.
 
## The citation tool
 
[`skills/citation-verify/`](skills/citation-verify/) holds the citation gate described above, as its own package. It can also be used on its own (`cite-verify`, `cite-verify lint <doc.md>`) to check the citations in any markdown file.
 
## Command line
 
Run the commands through the repository's virtual environment:
 
```bash
source .venv/bin/activate
LE() { python -m living_evidence.tools.schema.cli "$@"; }
 
SLUG=glp1-cancer
STORE="stores/$SLUG"
mkdir -p "$STORE"
 
# Phase 0–1: intent + find/screen
LE init "$STORE" --query "glp-1 cancer"
LE intent --store "$STORE" --from /tmp/le-protocol.json     # protocol JSON w/ scope_string
LE find "glp-1 cancer" --store "$STORE" --config config.json --dry-run   # then without --dry-run
#   -> {"accepted": N, "queued": M, "rejected": R, "total": T, "trials": X}
 
# Phase 2–3: extract + review
LE extract --store "$STORE" --config config.json            # -> {studies_extracted, claims, needs_fulltext, …}
LE review-ui --store "$STORE" && open "$STORE/review-$SLUG.html"
LE reviews import reviews-$SLUG.json --store "$STORE"       # after marking in the UI
 
# Phase 4: check, standardize, classify, group (see "From findings to questions" above)
LE abstract-check     --store "$STORE" --config config.json --dry-run   # then without --dry-run
LE standardize-terms  --store "$STORE" --config config.json --dry-run   # then without --dry-run
LE classify-estimates --store "$STORE" --config config.json --dry-run   # then without --dry-run
LE group-by-question  --store "$STORE" --config config.json
LE dashboard     --store "$STORE" && open "$STORE/dashboard.html"
 
# Phase 5: living refresh (steady state)
LE refresh --store "$STORE" --config config.json            # new papers since the last run, through to the dashboard
 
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
LE find "glp-1 cancer" --store $STORE --config config.json --dry-run   # then without --dry-run
 
# Phase 2–3: extract + review
LE extract --store $STORE --config config.json
LE review-ui --store $STORE
Invoke-Item "$STORE\review-$SLUG.html"
LE reviews import reviews-$SLUG.json --store $STORE
 
# Phase 4: check, standardize, classify, group (see "From findings to questions" above)
LE abstract-check     --store $STORE --config config.json --dry-run   # then without --dry-run
LE standardize-terms  --store $STORE --config config.json --dry-run   # then without --dry-run
LE classify-estimates --store $STORE --config config.json --dry-run   # then without --dry-run
LE group-by-question  --store $STORE --config config.json
LE dashboard     --store $STORE
Invoke-Item "$STORE\dashboard.html"
 
# Phase 5: living refresh (steady state)
LE refresh --store $STORE --config config.json              # new papers since the last run, through to the dashboard
 
LE status --store $STORE --format text                      # where are we / next action (any time)
```
 
- Accepted (gate-verified, judge-relevant) studies land in `stores/<slug>/studies/`; off-topic in `_rejected/` (with a `relevance.reason`); citation-unverifiable in `_queue/`.
- The relevance judge is **fail-OPEN** (a study is kept and marked unjudged on judge outage); the citation gate is **fail-CLOSED** (unverifiable → `_queue/`). Opposite roles.
- (Older path, off the default pipeline.) `normalize --bioportal` grounds facet codes in verified BioPortal ontology ids before the LLM fallback (needs `bioportal_api_key`; degrades to LLM-only with a warning if absent). One-time bulk crosswalk backfill of the whole vocab: `LE crosswalk --config config.json`.
 
### Live smoke (manual, not in CI)
With valid keys and network, `find` hits PubMed + ClinicalTrials.gov and the OpenRouter judge live. Tests never touch the network (adapters use an injected fetcher; the judge and gate are faked via an injected `post` / `FakeGate`).
 
## Opening the web app
 
The web app runs the same pipeline as the command line, one page per step, on your own computer.
 
```bash
source .venv/bin/activate
living-evidence-ui      # opens http://127.0.0.1:8000/ in your browser (the next free port if 8000 is taken)
```
 
It answers only on this computer and asks for no sign-in. Ctrl+C stops it; `--port 8765` picks
the port and `--no-open` leaves the browser closed.
 
- **Setup** (left menu) checks what the pipeline needs: the OpenRouter key (it says whether the
  key is set and never shows it), the citation gate, the Athena index (with a button that builds
  it from your download) and the grouping profile. Each problem comes with a one-line fix.
- **All projects** lists each project with its next step and spend. **Open a shared
  project** opens a package someone sent you, uploaded or from `checkpoint-bundles/`, as a new project.
- **The project page** shows the steps in pipeline order with their status (done, to run, out of
  date, waiting), the next step, whether the question groups are current, the budget and the spend by
  step, and the grouping profile: cancer, fracture, or a profile file you upload.
- **Each step has its own page**: Protocol, Find & screen, Full text, Extract, Abstract
  check, Standardize terms, Classify estimates, Group by question, Dashboard, and Refresh. A paid step shows its estimate first, from the same
  dry run as the command line and with no model calls, and runs only when you press **Confirm and
  run**. Find and Refresh count the PubMed records for free before they estimate, and a run
  screens every record counted (PubMed returns at most 10,000 for one search); both start from
  the search last run in the project.
- **Runs** go on in the background with a progress bar, so you can leave the page and come back.
  One run per project at a time. **Cancel** stops a run before its next model call (Full text:
  before its next study). Extract, Standardize terms and Classify estimates keep finished work,
  so running them again continues where they stopped; Find, Abstract check and Refresh start over and pay again, and their
  Cancel button and summary say so. A paid run also stops when the project budget is used up;
  free steps run whatever the budget.
- **Full text** is where full text is collected. It lists what the automatic search found, the
  PDFs you uploaded, and the studies still missing with the reason. Fetching open full text is free;
  you can also upload a PDF you have access to. Extract, run from the app, reads only what is
  collected here, so its estimate covers everything it will extract. (The `extract` command also
  looks online for missing full text.)
- **Dashboard** opens the same pages as `dashboard.html` inside the app, marked "Internal view". There each
  study also has its whole passage with a link to the finding, your notes, and the buttons Mark reviewed, Flag on
  dashboard, Check again and Extract again (the last two show their cost and ask first). **All findings** lists every
  finding in use, also those in no question, with the reason. The step's page has the button **Build public site**.
- **Back up & share** makes one file to send to a colleague, saves backups you can restore, opens
  shared projects, and lists everything saved with its size.
 
To open the app from another computer, start it with `--host 0.0.0.0` (or the machine's address);
it then asks for a sign-in. Create the first account with
`living-evidence auth create-admin --db auth.sqlite3 --email <your email> --name "<your name>"`,
which asks for a password. The session cookie is sent over HTTPS only; on a plain-HTTP local
network add `--no-cookie-secure`. The app is built for one person, not as a shared service.
 
**A public, read-only copy:** `living-evidence-ui --demo` starts the app without sign-in and refuses
everything that would run or change something. Its pages leave out costs, paths, notes and long
passages, and serve no full text. [docs/demo-server.md](docs/demo-server.md) sets it up on a server.
 
**How to read** on the dashboard starts a short tour. Its text, and that of the demo's tour of the
step pages, is in `src/living_evidence/tools/dashboard/site/tour.json`.
 
## Status
 
**v1.0-beta.2** (December 2026): the pipeline runs end to end on a local install, from search to a
synthesis dashboard. About 2,600 tests, all offline.
 
- **Find and screen:** PubMed search, dual-reviewer relevance judge, fail-closed citation gate.
- **Extract:** full text from PubMed Central, open-access DOI or a PDF in `fulltext/`; two
  extractors, a reconciling judge and claim-level verification. Existing studies are not
  extracted again unless asked.
- **From findings to questions:** abstract check, standard terms (SNOMED CT, RxNorm, ATC from an
  Athena download), estimate classes, questions by population × drug class × comparator × outcome group, one
  estimate per study and kind of ratio, every ratio as the index drug versus the comparator,
  no pooling. Profiles ship for diabetes and obesity drugs with cancer and with fracture.
- **Cost:** dry runs, `--max-cost`, project budgets, spend by command in `status`.
- **Refresh:** new papers since the last run, through to the dashboard.
- **Web app:** the same pipeline, one page per step, on your own computer: estimates and
  confirmation before paid steps, background runs with cancel, the dashboard with a click from
  any estimate to its finding and study. See "Opening the web app".
- **Online:** the GLP-1 RA and cancer dashboard at <https://glp1.living-evidence.fyi/>, open to
  everyone, and a read-only demo of the app at <https://demo.living-evidence.fyi/>, on request
  ([daihao@iu.edu](mailto:daihao@iu.edu)). See [See it online](#see-it-online).
 
Tested on two topics: GLP-1 RA and cancer (an imported store of 109 studies, 1,415 findings)
and GLP-1 RA and fracture (a new search; see "A small topic, end to end").
 

 
