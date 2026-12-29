# Setup

Living Evidence works on macOS and Linux. You need Python 3.12 or newer (`brew install python@3.12`, or `sudo apt install python3.12 python3.12-venv`).

## 1. Install

`main` holds the current version:

```bash
git clone https://github.com/Throwfox/living-evidence.git
cd living-evidence
./scripts/install.sh          # builds .venv and the citation gate's own venv, creates config.json
source .venv/bin/activate
pytest                        # about 2,700 tests, offline, about a minute
```

To install a fixed release instead, add `--branch` and its tag to `git clone`; the
[tags](https://github.com/Throwfox/living-evidence/tags) list them. In a clone you already have,
`git pull`, then run `./scripts/install.sh` again. The script is safe to run again: it reuses the
environments and never overwrites `config.json`. To install by hand instead: `pip install -e ".[dev]"` into a
Python 3.11+ environment, then build the citation gate's environment as described in
[The citation gate](#the-citation-gate).

## 2. Add your OpenRouter key

Every paid step (screening, extraction with its check against the abstracts, `standardize-terms`,
`classify-estimates`) calls models through OpenRouter. Create a key at https://openrouter.ai/keys
and put it in `config.json` (git-ignored; never commit it) as `"openrouter_api_key"`. An NCBI key
(https://www.ncbi.nlm.nih.gov/account/) is optional and raises PubMed's rate limit.

## 3. Download the Athena vocabularies

`standardize-terms` and `group-by-question` need the Athena vocabularies and their index: see
[The Athena vocabularies](#the-athena-vocabularies) below. Opening a dashboard someone else built
does not need them.

## The settings in config.json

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
| `relevance_judge` | The two screening models and their tiebreaker. Without `openrouter_api_key`, `find` runs with screening off and nothing is screened out, unless these models are on a model server. |
| `extract` | The two models that read each paper and the judge that reconciles them; the same three verify the findings unless a `verify` block names others. |
| `extract.numeric_claims_only` | `true` leaves out findings reported in words only. The built-in default, when the setting is absent, is `false`. |
| `standard_vocab` | Where the Athena files and their index are. |
| `synthesis` | `code`: the models for `standardize-terms`. `label`: the models for `classify-estimates`. `profile`: the default grouping profile. |
| `model_servers` | Sends the listed models to another OpenAI-compatible server instead of OpenRouter. One entry for each server: `base_url`, `api_key`, `models` and, if wanted, `timeout` in seconds and `max_parallel`. These models cost $0 unless `pricing` gives them a price, and `openrouter_api_key` is not needed when every model in use is on such a server. |
| `workers`, inside `extract`, `relevance_judge`, `fidelity_judge`, `synthesis.code` or `synthesis.label` | How many studies, records, terms or estimates the step works on at the same time. It changes how long the step takes, not what it asks or what it costs. Without the setting it is 1 for extraction, screening and the check against the abstracts, and 8 for `standardize-terms` and `classify-estimates`. With more than 1, `extract` also asks the two models that read a passage at the same time. |
| `max_parallel`, inside an entry of `model_servers` | The most calls that server gets at the same time, whatever the number of workers. The default is 4. When a server answers that it gets too many requests, all workers wait before they send it another. The app and a command in a terminal each count their own calls. |
| `openrouter_max_parallel` | The same limit for OpenRouter. The default is 4. |

- **Every paid command prints the settings it will use** before it starts, defaults included, on
  stderr. The web app shows them beside the estimate.
- **A setting nothing reads is reported**, by every command that takes `--config` and on the web
  app's Setup page, so a misspelt name is not silently ignored. Names that start with `_` are
  comments.
- A value left as `REPLACE_ME` counts as not set; it is never sent to a service.
- Changing the extraction settings does not re-extract anything (see [Cost controls](cost-controls.md)).
- Settings for the older `normalize` and `crosswalk` commands (`llm_backend`, `normalize`,
  `bioportal_api_key`, `openai_api_key`, `anthropic_api_key`) go in a `"legacy"` block. The main
  path does not use them.

## The citation gate

The citation gate is required and on by default. `find` will not accept a study unless its
identifiers verify against authoritative sources. The gate is **fail-closed**: an unverifiable
citation is queued, never silently accepted. Verification is delegated to the **`citation-verify`**
tool, vendored in this repo at [`skills/citation-verify/`](../skills/citation-verify/) (its own
Python package, environment and tests). The pipeline never imports it; it runs it as a subprocess.

The gate needs no configuration. `scripts/install.sh` builds the tool's environment, and `find`
runs it with the same interpreter that runs `living-evidence`, reading keys from the same
`config.json`.

Before it searches or pays for any screening, `find` (and `refresh`) checks that the gate can
start. If it cannot, the command stops with `citation gate cannot start: …` and nothing is
searched or screened. The usual fix is to run `./scripts/install.sh` again.

A gate can start and still be unable to verify anything (no network, a cache directory it cannot
write). So after the search and before the first screening call, `find` also makes one real lookup
through the gate, and stops with `citation gate cannot verify: …` if it gets no verdict.

Check the gate on its own with a real lookup (uses the network, costs nothing):

```bash
python -m living_evidence.tools.digest.cite_gate_launcher --self-check
python -m living_evidence.tools.digest.cite_gate_launcher "PMID:38564681"
```

Optional overrides in `config.json`: `cite_verify_home` (a different copy of the tool) and
`citation_verify_cmd` (a different gate command altogether, used exactly as given). To build the
tool's environment by hand:
`cd skills/citation-verify && python3.12 -m venv .venv && .venv/bin/pip install -e .`

The tool can also be used on its own (`cite-verify`, `cite-verify lint <doc.md>`) to check the
citations in any markdown file.

## The Athena vocabularies

`standardize-terms` and `group-by-question` need the OHDSI Athena vocabularies. They are large and
licensed, so they are not in this repository and must never be committed (`athena/` and `.cache/`
are git-ignored).

1. Create a free account at https://athena.ohdsi.org and open **Download**.
2. Select these four vocabularies: **SNOMED**, **RxNorm**, **RxNorm Extension**, **ATC**. Others
   do no harm but are not used.
3. Download the ZIP when the email arrives and unzip it into `athena/` at the top of this
   repository. The files used are `CONCEPT.csv`, `CONCEPT_SYNONYM.csv` and `CONCEPT_ANCESTOR.csv`.
   Keep `VOCABULARY.csv` too if it is in the ZIP: it carries the release version.
4. Build the index (about a minute; the result is about 300 MB), with the button on the web app's
   Setup page or on the command line:

```bash
living-evidence vocab-index build     # reads athena/, writes .cache/athena-index.sqlite
living-evidence vocab-index info      # which release the index holds
```

To keep the files elsewhere, set `standard_vocab.athena_dir` and `standard_vocab.index_path` in
`config.json`. Relative paths start at the folder that holds `config.json`. `vocab-index info`
reports the release from `VOCABULARY.csv` when present, and otherwise the latest concept date of
each vocabulary.
