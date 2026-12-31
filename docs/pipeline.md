# The steps in detail

This page explains what each step does and the rules behind it. The same steps run in the
[web app](web-app.md), one page per step, and on the [command line](command-line.md), one command
per step. What guards the model calls is in [Cost controls](cost-controls.md).

## The phases

A project goes through six phases, one at a time. Every step that costs money shows its estimate
first.

1. **Phase 0, intent.** A project gets a `<slug>` (a hyphenated topic, such as `glp1-cancer`),
   which fixes the location at `stores/<slug>`. `init` creates the `state.json` ledger. The
   protocol sets out each part of the question (PICOS, and numbered inclusion and exclusion
   criteria) and a detailed `scope_string`; `intent` saves it.
2. **Phase 1, find and screen.** Searches PubMed for observational real-world studies, or PubMed
   and ClinicalTrials.gov when `design_screen.focus` is `all`. Removes duplicates, runs the
   **dual-reviewer relevance judge** (two model families and a tiebreaker), then the
   **fail-closed citation gate**, and writes the store. Shows what was accepted, rejected and
   queued.
3. **Phase 2, extract.** Finds the full text (PMC open-access XML, or a PDF you put in
   `fulltext/`) and runs **two extractors and a verification judge**. Each study becomes `Claim`
   nodes, one per outcome × population × intervention, with their GRADE, RWE, estimand and
   synthesis structure. Each study is then checked against its abstract: is every numeric result
   printed there among the findings?
4. **Phase 3, review.** Writes one HTML file in which you approve, reject, flag or correct each
   claim beside its evidence. Decisions are tied to the content of a claim, so they **survive a new
   search or extraction**.
5. **Phase 4, standardize, classify, group.** `standardize-terms` (SNOMED CT, RxNorm and ATC for
   every finding, from an Athena vocabulary index) → `classify-estimates` (each estimate's analysis type,
   adjustment and direction) → `group-by-question` (clinical questions, one estimate per study;
   nothing is pooled) → `dashboard`. See [From findings to questions](#from-findings-to-questions)
   below. The older `normalize`, `canonicalize` and `mismatch` commands still exist but are no
   longer on this path.
6. **Phase 5, refresh.** `refresh` searches for papers added since the last run, screens and
   extracts the new ones, then runs the steps of Phase 4 again. Studies, standard terms and
   estimate classes already paid for are kept and reused; only new or changed findings reach a
   model.

At any point, `status` shows the phases (only results this project holds), the counts, the
decisions and the recommended next action. `decide` records a decision in the ledger, as an audit
trail.

## Screening decisions

Accepted (gate-verified, judge-relevant) studies land in `stores/<slug>/studies/`; off-topic ones
in `_rejected/` (with a `relevance.reason`); citation-unverifiable ones in `_queue/`. The relevance
judge is **fail-open** (a study is kept and marked unjudged on judge outage); the citation gate is
**fail-closed** (unverifiable → `_queue/`).

`screening` prints the flow of records, PRISMA style. `--exclude s_...` or `--include s_...` with
`--note` changes a decision by hand: an excluded study's findings move to `_excluded/`, an
included one must still pass the citation check, later searches keep the decision, and
`--undo s_...` takes it back. Run `group-by-question` again afterwards.
`--counts SCREENED INCLUDED EXCLUDED` adds the counts of a search this project did not run; the
flow marks them as entered by hand.

## From findings to questions

After extraction, three commands turn the findings into questions with one estimate per study, and
`dashboard` writes them out:

```bash
living-evidence standardize-terms  --store stores/<slug> --dry-run   # what it would cost
living-evidence standardize-terms  --store stores/<slug>
living-evidence classify-estimates --store stores/<slug> --dry-run
living-evidence classify-estimates --store stores/<slug>
living-evidence group-by-question  --store stores/<slug>             # no model, no cost
living-evidence dashboard          --store stores/<slug>
```

| Step | Command | Older name, still accepted | Written to |
|---|---|---|---|
| Standardize terms | `standardize-terms` | `code` | `standard_codes/` |
| Classify estimates | `classify-estimates` | `label` | `estimate_labels/` |
| Group by question | `group-by-question` | `synthesize` | `synthesis/` |
| Check against the abstracts, part of Extract | `completeness-check` | `fidelity`, `abstract-check` | `fidelity/` |

The folders, the ledger phases and the spend totals keep the older names, so existing projects and
bundles open as before.

- **`repeats`** (free, and run by `extract` itself on the studies it just read) keeps one finding per estimate. A paper prints one estimate in its abstract, results, a table and a figure. Findings of one study with the same comparison, population, outcome, measure, value, interval, time window and analysis are one estimate; so are two that differ only in decimals, or where one lacks the interval. The others move to `repeats/` with where each was printed, and `--undo` puts them back. When only one bound of the interval differs it is a conflict: the kept one is the interval the estimate can belong to, then the one printed most often, then a table or figure over running text. A finding can also note another number printed beside it: `--finding c_... --mark conflict` says the paper prints that one result with two values, and `--mark different` that the note is about another result. With `--same-as c_...`, `--mark conflict` also sets the finding aside. When no finding holds the second value, write it down with `--other "HR 0.91 (0.84-0.99)" --other-place "results text"`; the `--note` is shown on the dashboard. The dashboard names the other value of every conflict. Pairs whose descriptions leave a doubt are only listed. `--dry-run` counts and changes nothing; `--list` shows what to look at; `--same-as` and `--mark` record a decision. The web app has the same lists on the Extract page.
- **The check against the abstracts** looks for results the extraction missed. `extract` runs it on every study it reads, and `refresh` does so as part of extraction. **`completeness-check`** runs it alone, for studies that are already extracted; in the web app that is the button **Check against the abstracts** on the Extract page. It takes every ratio and every group difference with a value from the study's title and abstract and looks for it among the study's findings, also those set aside as repeats. Fixed rules settle nearly all of them for free. A model is asked only about the numbers that are left, and gets the sentence and the findings. Each number is then matched, without a matching finding (probably missed), or printed with another value than its finding. A rate or count of a single group and a result given only in words are counted and never listed as missing. Studies without full text are not checked, and the summary says how many. The authors' wording is not judged. Running it again keeps the answers a model gave and asks only about what is new; `--study-id s_...` checks one study afresh. `completeness-results` lists the numbers with their sentences and findings, studies with a missing number first; `abstract-review s_... --note "..."` marks a study as reviewed and `--flag` also marks it on the dashboard. Both are free, and the notes are kept in `reviews/<slug>.json` when the check runs again. The match of each finding is kept in `fidelity/matches.json`; the dashboard's "In the abstract" line comes from there.
- **`added-findings`** (free) adds a result the extraction missed, for example one the check against the abstracts lists. `added-findings add s_... --passage "..." --effect HR --value 0.95 --low 0.85 --high 1.06 --outcome "..." --intervention "..." --comparator "..." --population "..."` saves it as a finding marked "added by hand". The passage must stand in the abstract or the stored full text and print the numbers; without it nothing is saved. The dashboard and the public site show the mark, the passage and where it is. The finding stays when the study is extracted again and is kept in `reviews/<slug>.json`; `added-findings list` shows them and `added-findings remove c_...` takes one out. It needs `standardize-terms`, `classify-estimates` and `group-by-question` like any new finding. In the web app: **Add the finding by hand** on the Extract page, or the link on a study's page.
- **`standardize-terms`** maps the population, intervention, comparator and outcome of every finding to SNOMED CT, RxNorm and ATC. Two models split each term and pick among candidates retrieved from the vocabulary; a third settles disagreements. Each distinct term is mapped once and cached, so a rerun pays only for new terms. Output: `standard_codes/`, one file per claim.
- **`classify-estimates`** records, for each numeric finding, whether it is a main, sensitivity or subgroup analysis, how fully it is adjusted, whether the authors call it primary, and which way round the ratio is. It reads the extracted fields and the quoted sentence, not the article. Output: `estimate_labels/`, with `reviewed: false` on every record.
- **`group-by-question`** groups findings into clinical questions (population group × drug class × comparator class × outcome group), expresses every ratio as the index drug versus the comparator, and picks one estimate per study, question and kind of ratio by fixed rules. Which arm a ratio is relative to comes from the finding's own wording; failing that, from the study's design when it makes a single comparison; failing that, from the study's other findings on the same comparison, when all the clear ones have the same reference arm (marked "inferred from the study's other findings"). Otherwise the estimate is left out. A ratio whose name says it is crude ("Crude HR", "uOR") counts as unadjusted whatever the models said. Hazard, risk, odds and rate ratios are kept apart and never compared with each other. An outcome that counts cancer together with something else (cirrhosis or liver cancer, cancer or death) is a question of its own, "Composite outcome including liver cancer", and never stands for the cancer; benign and malignant tumours together are kept apart in the same way. Groups made only of cancers stay cancer questions. When a finding's population names no condition, the one in the study's own eligibility text is used, or type 2 diabetes when everyone was starting a diabetes drug; both are marked on the dashboard. A term the models could not settle can be settled by a person with `term-decision` (kept in `reviews/term-decisions.json`, used by this step, and untouched by reruns); `--means leave_out` leaves it without a code on purpose. The Standardize terms page has buttons for the same. `first-authors` looks up each included study's first author at PubMed (free, kept in `first-authors.json`), so studies are named "Kanwal 2024"; the web app does this when it builds the dashboard. Nothing is pooled. Terms or classes recorded for an earlier version of a finding are not used. Output: `synthesis/synthesis.json`.
- **`dashboard`** writes `dashboard.html`, one file that opens without the app and without the internet. It has an index of the questions and a page for each. The index opens on the questions where at least two studies give the same kind of ratio for any GLP-1 RA; under "Also show" you can add the questions with one study, those without a comparable ratio (HR, RR, OR or IRR), and those that mix GLP-1 RAs with other drugs. Search reads the words it knows (a cancer, a drug, a comparison, a population) into filters, and the address of the page holds them. A drug can be any GLP-1 RA, GLP-1 RAs with tirzepatide, or one drug. A question's page has one list and one scale for each kind of ratio, the main estimate of every study with labels for what limits it, the study's other estimates under Analysis, and for the selected study where the number comes from and why it was picked. Tables and plots can be saved. Nothing is pooled, and studies are never counted for or against. The page says so when the question groups are older than the findings, standard terms, estimate classes or grouping rules they were built from; run `group-by-question` again.
- **`export-site`** (free) writes the same questions as a public website to `public-site/<project>/`: no internal notes, reviewer actions, costs or IDs, and passages of at most 20 words (`public_site.passage_words` in `config.json`). The folder is checked for anything private before it is kept, and nothing is put online. [The public site](public-site.md) says how to publish it, locked first.

`status` and the web app say which of these comes next. In the web app, each step's page lists
what it saved and what needs a person: see [The web app](web-app.md#simple-and-detailed-views).
The design is in [`specs/2026-12-01-synthesis-design.md`](specs/2026-12-01-synthesis-design.md).

## Correcting a finding by hand

A mistake in a finding's wording is corrected with
`reviews record KEY approve --kind estimate --correct "comparator.label=..."` (KEY is the finding's
`review_keys.estimate`), then `reviews apply`, which writes the corrections to the findings the
later steps read. A number is corrected the same way
(`--correct "finding.value=0.87 CI 0.81-0.95"`). An estimate classified wrongly is corrected with
`reviews label --finding c_... --analysis-type sensitivity`. All are free. Run the steps after
Extract again; they redo only what changed.

## Grouping profiles

Grouping lists (population groups, drug classes, comparators, outcome groups, the index drug) live
in a profile file. `diabetes-drugs-cancer` ships and is the default. For another topic pass
`--profile <name or path>` to `standardize-terms` or `group-by-question` once: the project
remembers it, and later runs (including `refresh`) use it. `synthesis.profile` in `config.json`
sets a default for projects that have not named one.
