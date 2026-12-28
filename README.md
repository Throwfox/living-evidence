<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/logo/logo-wordmark-dark.svg">
  <img src="assets/logo/logo-wordmark.svg" alt="Living Evidence Synthesis" width="414">
</picture>

**Build a review of the published evidence on a clinical question, and keep it up to date.**

[Live dashboard](https://glp1.living-evidence.fyi/) · [App demo](#try-it-online) · [Quick start](#quick-start) · [Documentation](#documentation) · [Team](#team)

[![CI](https://github.com/Throwfox/living-evidence/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/Throwfox/living-evidence/actions/workflows/ci.yml)
![Version 1.0 beta](https://img.shields.io/badge/version-1.0%20beta-2F9E6E)
![Python 3.12 or newer](https://img.shields.io/badge/python-3.12%2B-112E45)
[![License: MIT](https://img.shields.io/badge/license-MIT-3E5667)](LICENSE)

Living Evidence finds the studies on a clinical question, reads their full texts and pulls out every estimate they report. It then sorts the estimates by the question each one answers: which patients, which drug, compared with what, and which outcome. For each question you see the studies side by side, each number with the passage it came from. When new papers appear, a refresh reads only the new ones and updates the review.

Evidence on a treatment often looks contradictory because studies answer different questions, with different patients, comparators, designs and data. Living Evidence keeps those differences in view instead of pooling the studies into one number.

[![A question page of the GLP-1 RA and cancer dashboard: the studies of thyroid cancer with GLP-1 RAs versus DPP-4 inhibitors, each with its hazard ratio on one scale, and for the selected study its population, data, design and the sentence the number was taken from.](docs/images/dashboard-question.png)](https://glp1.living-evidence.fyi/)
<sub>A question page of the live dashboard: the studies side by side, and where the selected study's number comes from.</sub>

## Try it online

The first use case is glucagon-like peptide-1 receptor agonists (GLP-1 RA) and cancer risk, built from 109 studies read in full. Two versions run on it, and both have a **How to read** tour.

| | What you can do | Access |
|---|---|---|
| **[Evidence dashboard](https://glp1.living-evidence.fyi/)** | Search the clinical questions, open one, and compare its studies, with where each number comes from. | Open to everyone |
| **[Demo of the app](https://demo.living-evidence.fyi/)** | Go through the whole web app on the same review, read-only: every step from the protocol and the search to the dashboard. | On request: email [daihao@iu.edu](mailto:daihao@iu.edu?subject=Living%20Evidence%20demo%20access) |

For research use. The dashboard reports what published studies found; it is not medical advice.

## Highlights

- **Side by side, never pooled.** Each question lists one estimate per study, on one scale for each kind of ratio. Hazard, risk, odds and rate ratios are never mixed.
- **Every number has its source.** Each estimate keeps the passage, table or figure it was taken from, and each study's abstract is checked against the findings from its full text.
- **Models read, rules group.** Two models screen the records, extract the findings, map the terms and classify the estimates, and a third settles disagreements. Fixed rules, not a model, decide which estimates answer which question.
- **People make the calls.** Each step lists what needs a person, ranked by its effect on the dashboard. Decisions and corrections are kept when the steps run again.
- **Costs come first.** Every paid step shows its estimate and runs only after you confirm. A project budget stops the runs when it is used up, and work already paid for is reused.
- **Any clinical topic.** The question comes from your protocol and the grouping from a profile file. Profiles ship for diabetes and obesity drugs with cancer and with fracture.

## How it works

A project goes through ten steps, from a protocol to a dashboard. In the web app each step has its own page; on the command line each step is a command.

| Step | What happens | Done by |
|---|---|---|
| **Protocol** | You set out the question: PICOS, inclusion and exclusion criteria, and the scope. | You, with a model to suggest sharper wording if you want |
| **Find & screen** | Searches PubMed (and ClinicalTrials.gov when trials are included), removes duplicates and screens every record. A study is accepted only after its identifiers are verified. | Two models and a tiebreaker, then a citation check |
| **Full text** | Collects open full text from PubMed Central and open-access copies, and the PDFs you upload. | Free |
| **Extract** | Records every estimate each paper reports, with where it was printed. An estimate printed in several places is kept once. | Two models and a judge |
| **Abstract check** | Checks that the results in each title and abstract match the findings from the full text. | A model |
| **Standardize terms** | Maps every population, drug, comparator and outcome to SNOMED CT, RxNorm and ATC. | Two models and a judge, choosing from the vocabulary |
| **Classify estimates** | Labels each estimate: main, sensitivity or subgroup analysis, how fully it is adjusted, and which way round the ratio is. | Two models and a judge |
| **Group by question** | Groups the estimates into clinical questions (population, drug class, comparator, outcome) and picks one per study. | Fixed rules, no model, no cost |
| **Dashboard** | One page per question with its studies side by side: as a file, in the app, or as a public website. | Free |
| **Refresh** | Finds the papers added to PubMed since the last run and takes only those through the steps. | The same models, for new work only |

[The steps in detail](docs/pipeline.md) explains each step and the rules behind the grouping.

## Quick start

You need macOS or Linux, Python 3.12 or newer, and an [OpenRouter](https://openrouter.ai/keys) key for the steps that call models.

**1. Install**

```bash
git clone https://github.com/Throwfox/living-evidence.git
cd living-evidence
./scripts/install.sh      # builds the environments and creates config.json
```

**2. Add your key.** Open `config.json` and set `"openrouter_api_key"`. The file is git-ignored; never commit it.

**3. Start the web app**

```bash
source .venv/bin/activate
living-evidence-ui        # opens http://127.0.0.1:8000/
```

**4. In the app**, open **Setup** to check the key, the citation check and the vocabulary index; each problem comes with a one-line fix. Standardize terms and Group by question need the free [Athena vocabularies](docs/setup.md#the-athena-vocabularies), and Setup has a button that builds their index from your download. Then **Create a project**, write the protocol and go through the steps. A paid step shows its estimate and runs only when you press **Confirm and run**.

Every setting in `config.json` is explained in [Setup](docs/setup.md).

## Using the web app

The web app is the easiest way to run a review. It runs the same pipeline as the command line, one page per step, on your own computer.

- **Project page.** The steps in pipeline order with their status (done, to run, out of date, waiting), the next step, the budget and the spend by step.
- **Step pages.** A paid step shows its estimate, from a dry run with no model calls. Once you confirm, it runs in the background with a progress bar, so you can leave the page and come back, or cancel before the next model call.
- **Simple and Detailed.** Simple, shown first, says where the step stands in one line and lists what needs a person, ranked by its effect on the dashboard. Detailed shows everything at once.
- **Full text.** What the automatic search found, the PDFs you uploaded, and the studies still missing, each with the reason.
- **Dashboard.** The same pages as the public dashboard, marked "Internal view", with each study's whole passage, your notes, and buttons to mark it reviewed, flag it, or check or extract it again. **Build public site** makes the public version.
- **Back up & share.** One file to send to a colleague, backups you can restore, and **Open a shared project** for a file someone sent you.

The app answers only on your own computer and asks for no sign-in. To open it from another computer, run a read-only copy for visitors, or read about every page in detail, see the [web app guide](docs/web-app.md).

## Using the command line

Every step is also a command, for scripts and servers. Add `--dry-run` to a paid command to see what it would cost without calling a model.

```bash
source .venv/bin/activate
STORE=stores/glp1-fracture

living-evidence init "$STORE" --query "GLP-1 RA and fracture risk"
living-evidence intent --store "$STORE" --from protocol.json    # question, PICOS, criteria, scope
living-evidence budget --store "$STORE" --set 50                # stop all model calls at $50
living-evidence find --query-file query.txt --store "$STORE" --config config.json --dry-run
living-evidence find --query-file query.txt --store "$STORE" --config config.json
living-evidence acquire-fulltext   --store "$STORE" --config config.json
living-evidence extract            --store "$STORE" --config config.json
living-evidence abstract-check     --store "$STORE" --config config.json
living-evidence standardize-terms  --store "$STORE" --config config.json --profile diabetes-drugs-fracture
living-evidence classify-estimates --store "$STORE" --config config.json
living-evidence group-by-question  --store "$STORE" --config config.json
living-evidence dashboard          --store "$STORE"
living-evidence refresh            --store "$STORE" --config config.json   # later: new papers only
living-evidence status             --store "$STORE" --format text          # where it stands, what is next
```

The [command line guide](docs/command-line.md) has every command, this run with its cost, the same commands for Windows, and how to open a shared project.

## Documentation

| Guide | What it covers |
|---|---|
| [Setup](docs/setup.md) | Installing, keys, every setting in `config.json`, the Athena vocabularies, the citation check |
| [Web app](docs/web-app.md) | Every page of the app, runs, sharing, opening it from another computer, the read-only copy |
| [Command line](docs/command-line.md) | The commands phase by phase, a full run on a new topic, Windows |
| [The steps in detail](docs/pipeline.md) | What each step does, the rules that group estimates into questions, corrections by hand |
| [Cost controls](docs/cost-controls.md) | Dry runs, caps and budgets, and what is never paid for twice |
| [Backing up and sharing a project](docs/checkpoint-transfer-user-guide.md) | Backups and one-file project bundles |
| [The public site](docs/public-site.md) | Publishing a dashboard as a website |
| [The public demo server](docs/demo-server.md) | Running a read-only copy of the app for visitors |
| [Development](docs/development.md) | Repository layout, tests, design documents |

## Status

**Version 1.0 beta**, December 2026. The pipeline runs end to end, from the search to the dashboard. It has been tested on two topics: GLP-1 RA and cancer (the review online) and GLP-1 RA and fracture (a new search, run end to end for $9.40 in model calls). About 2,700 tests run in CI on Python 3.11 and 3.12.

## Team

Living Evidence is built in the lab of [Jiang Bian](https://medicine.iu.edu/faculty/69099/bian-jiang) at Indiana University School of Medicine and the Regenstrief Institute.

- **Jiang Bian**, principal investigator
- **Hao Dai**, project lead
- **Haoran Ding**, **Mengshan Zhao** and **Shilpa Gopal**, contributors

For questions, demo access or a collaboration, email [daihao@iu.edu](mailto:daihao@iu.edu).

<!-- When the preprint is posted, add a "Citing Living Evidence" section here. -->

## License

[MIT](LICENSE). The Athena vocabularies (SNOMED CT, RxNorm, ATC) have their own licenses and are not part of this repository. The dashboard's font, Hanken Grotesk, is under the [SIL Open Font License](src/living_evidence/tools/dashboard/site/assets/fonts/OFL.txt).
