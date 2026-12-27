# Backlog

Development stopped on 2026-12-27 for internal testing of v1.0-beta.2.

- **What still gets fixed:** only problems that make a result on the dashboard wrong (coding,
  direction, grouping, numbers). The project owner is asked before each fix.
- **Everything else is added here**, not built: minor problems, ideas and polish.
- **Adding an item:** put it in the section it fits, with the date, what happens now and what
  should happen instead. Name studies by first author, year and PMID.
- **Removing an item:** delete it in the commit that settles it, or when the owner drops it.

Items were checked against the code on 2026-12-27 unless marked *not rechecked*.

## 1. Could affect results on the dashboard

Nothing here is a known wrong result. These are places where something is unclear, missing or could
go wrong. Counts are for the project `glp-1-hao-dec26` on 2026-12-27,
before the rerun of Group by question that applies the 16 term decisions; some will change after it.

### Decisions in the project

| Item | Effect | What settles it |
|---|---|---|
| Chuang 2025 (PMID 41502515), "Liver and intrahepatic bile ducts cancer risk" has no standard term | Would add a study to 1 question | A decision on the Standardize terms page |
| Yen 2026 (PMID 41665904), "Metformin combined with progestin, without GLP-1RA" was read by the two models as different kinds of arm | Would add a study to 1 question | A decision on the Standardize terms page |
| 84 main estimates in questions with several studies have an unclear analysis type, adjustment or direction. Most are from Kuo 2025 (PMID 40471238), Wang 2022 (PMID 34459679) and Henney 2026 (PMID 41178701) | Marked on the dashboard, but the main estimate could be the wrong one of a study's results | Reading those papers; see "Correct a class by hand" in section 4 |
| Rothman 2025 (PMID 40347221), endometrial cancer, GLP-1 RA against sulfonylureas in type 2 diabetes: no estimate for all users was extracted. From the next run of Group by question the main estimate is HR 2.47 (1.37 to 4.43), for more than 2 years of use only; before, it was 2.26 (1.06 to 4.82), for exenatide only | Seen only in Detailed with specific outcomes. A result for part of the users stands for the whole class | Checking the paper for an estimate in all users; if there is none, deciding which one to show |
| 21 findings where it is not known which group the ratio is relative to | Left out of comparisons | Reading those papers |
| 21 findings with no comparison group recorded | In no question | Reading those papers |
| 575 possible repeats, all still in use | Never merged automatically. One estimate is picked per study, so they add no weight, but a wrong duplicate could be the one picked | Reviewing them on the Extract page |
| At least 16 results in 10 studies are printed with two values in the same paper, for example Chuang 2025 (PMID 41502515) and Ho 2025 (PMID 41083699), which each affect one main estimate | One value is kept by rule and the other is named | Asking the authors, if it matters |

### In the code

- **Changing a project's grouping profile does not mark its questions out of date.** The page asks
  for a rerun of Group by question, but the status and the dashboard still look current. The profile
  is missing from `input_fingerprints` in `tools/synthesis/synthesize.py`.
- **Estimate classes answered by only one model, or left unresolved, are never retried.** They count
  as done until the finding or the prompt changes.
- **A prompt change reclassifies every finding** (about $4 to $6 on this project). There is no way
  to choose only some of them.

## 2. Paid or manual work waiting for the owner

- **Two abstract checks are older than the findings:** Ho 2025 (PMID 41083699) and García-Vega 2025
  (PMID 39033874). Use "Check it again…" for each. Rerunning the whole step costs about $6.73. No
  later step uses the verdicts.
- **56 abstract checks are waiting for a person's review.**
- **Search date and sources are "not recorded"** for `glp-1-hao-dec26`, and its PRISMA counts were
  entered by hand. Importing the original search run would fill them, if someone still has it.
- **Extraction quality:** another team is building the gold standard. No validation has been done
  against it.

## 3. Deferred minor problems

### Cost and budget

- If the web server stops during a paid run, that run's spend is not recorded. The command line
  does record it on Ctrl+C.
- With 8 model calls at once, a run can pass its cap by a few calls.
- The Classify estimates dry run leaves out its pass over the abstracts.
- The budget form accepts "nan" and "inf".
- A budget changed during a run can be overwritten when the run saves. *Not rechecked.*
- After a cost stop, Find starts again and pays again. Extract resumes. *Not rechecked.*
- The cost per study on the Extract page leaves out reading the figures, which is not saved by study.

### Running and setup

- Standardize terms rewrites every file in `standard_codes/` on each run, changed or not.
- The Setup page checks the citation gate again on every load.
- A malformed `config.json` gives an error page instead of an explanation. *Not rechecked.*
- On the command line, `extract` and `refresh` look online for missing papers without asking.
  *Not rechecked.*
- Refresh can miss a record dated late on the day of the last run. *Not rechecked.*
- The package version in `pyproject.toml` is still `0.0.1`.
- The README's test counts are out of date (2,541 tests pass today).

### Pages

- Extract and Standardize terms take 3 to 4 seconds on the first visit after the app starts. A
  "checking…" page shows meanwhile. Later visits take about a quarter of a second.
- Extract can take just over a second right after a finding changes.
- The Full text page does not show each study's recovery routes. *Not rechecked.*
- The dashboard's Simple view writes "an risk ratio"; it should be "a risk ratio" (2026-12-27).
- The dashboard rounds some halves down: 1.065 shows as 1.06, not 1.07 (Pollack 2025, PMID 41182904;
  2026-12-27).
- Some records carry the online year and others the journal year: Levy (PMID 39796706) shows as 2024
  and Hardvik Åkerström (PMID 41384845) as 2025.

### Code and tests

- `tools/schema/steps.py` and `tools/schema/cli.py` import each other.
- Three tests from the web app work cannot fail, and one old test makes a network lookup.
  *Not rechecked.*
- The PDF reader still uses the `fitz` name, which PyMuPDF says it will remove.

## 4. Ideas

- **Correct a class by hand:** set an estimate's analysis type, adjustment or direction in the web
  app, as can already be done for terms.
- **Pooling (meta-analysis).** Left out of v1.0-beta on purpose.
- **The web app for several users or as a hosted service:** roles, upload limits, sign-in for a team.
- **Edit grouping profiles in the browser.**
- **Resume a run after the server restarts.** Today a rerun continues from the saved answers.
- **Scheduled refresh.**
- **Cheaper extraction:** check numbers by rule first, and send only disagreements to the judge.
- **Remove the older path** (`normalize`, `canonicalize`, `mismatch` and their pages) once no project
  needs it.
- **Merge `dev` into `main`,** which is still at `v0.9`.

## 5. Older interface list

The previous team kept a list under "Deferred Interface polish backlog" in
[plans/2026-10-18-checkpoint-import-and-ui-integration-runbook.md](plans/2026-10-18-checkpoint-import-and-ui-integration-runbook.md).
It covers the home page layout, the older review page and the demo replay. The step pages it describes
have since been rebuilt, so check each item against the current page before taking it up. Its item
about the real search query being hidden behind a cohort label is done.
