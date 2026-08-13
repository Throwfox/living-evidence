# Inclusion/Exclusion Criteria — Writing Rules

Derived from `references/Extracted_database_0420.csv`'s `InclusionCriteria`/`ExclusionCriteria`/
`Age Inclusion` columns — 79 real target-trial-emulation studies' extracted eligibility criteria.
That reference happens to be all vaccine-effectiveness studies, but the rules below are written
generally — for target trial emulation of **any** exposure (a drug, a device, a procedure, a
vaccine, a behavioral intervention): the underlying logic (a well-defined exposure as of an index
date, in a well-defined population, followed for a well-defined outcome) doesn't change with the
exposure type, only the vocabulary does. See `PICO-writing-rules.md` for the matching P/I/C/O
guidance. This is the shared style both the conversational skill (an agent following SKILL.md
directly) and the AI-assist web form (`lit_search.narrow.draft_criteria`) draft against, so
criteria read the same regardless of which path authored them.

## Shape: one clause, one checkable fact

Each criterion is a short, self-contained clause — a fact that must hold (inclusion) or that
disqualifies (exclusion) — not a full sentence and not a compound "X and Y and Z" run-on. Real
examples from the data:

- `Age ≥ 18 years`
- `Continuous medical and pharmacy claims enrollment`
- `Received a qualifying dose/exposure to the study drug between March 1, 2021 and July 31, 2022`
  (the source data's own example was vaccine-specific — "single dose of Ad26.COV2.S" — but the
  shape is identical for a drug, device, or procedure: name the specific exposure and the exact
  calendar window it must fall within)
- `residing in a nursing home or receiving hospice care` (exclusion)
- `missing age, sex, insurance type, or region information` (exclusion)

When a study's raw wording bundles several boundaries into one long clause (e.g. a dosing-interval
rule that also states enrollment length, an eligibility window, *and* an immunocompromise
definition all in one sentence), split it into separate clauses instead — that compound style is
the data's least clean pattern, not the one to imitate.

## Every boundary gets its own explicit clause — not just P/I/O

Inclusion lists in the real data routinely encode more than population/intervention/outcome:

- **Age**, stated on its own (`aged ≥65 years`), anchored to the date it's evaluated at when that
  matters (`on the index date`, `at cohort entry`, `on the day of the qualifying exposure`) — never
  left ambiguous about *when* the age is measured.
- **Baseline data-availability / enrollment window** — a minimum lookback before the index date
  (`≥365 days of continuous medical and pharmacy enrollment prior to cohort entry`).
- **Exposure/treatment ascertainment window** — the exact agent(s)/dose(s)/procedure(s) and the
  calendar or relative date range they must fall within (whatever the exposure type — drug, device,
  procedure, vaccine, behavioral intervention).
- **Geographic/administrative eligibility** — residency, registry membership, insurance/plan type.
- **Study year period and study type** (this skill's own protocol fields) belong here too, each as
  its own criterion (`published between {study_year_period}`, `{study_type} design only`) — not
  left implicit inside the PICOS text.

## Numbers are exact, comparisons are explicit

Every duration/threshold uses a comparison operator and a unit — `≥`, `≤`, an exact range, or "at
least N days/months/years" — anchored to a named reference point (index date, exposure/treatment
date, cohort entry, a specific calendar date). Avoid unquantified words like "recent" or
"long-term."

## Exclusion criteria: name the disqualifying condition directly

Most exclusion clauses state the disqualifying fact itself, without an explicit "excluded" verb
(`prior documented infection before the index date`), since the column already means "this
disqualifies." Only add "...were excluded" when a clause would otherwise read ambiguously in
context. Recurring categories worth checking for on every protocol:

- **Missing/implausible data** for a required field (age, sex, region, a covariate needed for
  analysis).
- **Prior exposure to the same intervention** before the observation window starts — the standard
  guard against immortal-time / prevalent-user bias.
- **Competing or confounding diagnoses/treatments** that would muddy the exposure-outcome
  relationship.
- **Ineligible care settings** — hospice, nursing home/long-term care, if the study population is
  meant to be community-dwelling.
- **Death or the outcome itself occurring before the index date** (can't have an at-risk period
  otherwise).

## What NOT to imitate

Real published studies sometimes append post-hoc attrition counts to an exclusion clause (e.g.
`(n = 16,437)`, `(30,408; 0.9%)`). Don't fabricate these when drafting a *protocol* — those numbers
only exist after running the actual search/extraction; a drafted criterion should never invent a
count it hasn't observed.

## scope_string

Fold the same criteria into flowing prose that still names every boundary explicitly — population,
intervention, comparator, outcome, study design, study year period, study type, and the
inclusion/exclusion boundaries above — spelling out unions and exclusions rather than silently
picking one. A one-line scope hides a boundary; a rich paragraph doesn't.
