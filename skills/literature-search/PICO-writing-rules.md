# PICO Writing Rules (for Target Trial Emulation)

Derived from `references/Extracted_database_0420.csv`'s `Population` / `TreatmentGroup` /
`ComparatorGroup` / `PrimaryOutcome` columns — 79 real target-trial-emulation studies. That
reference happens to be all vaccine-effectiveness studies, so the rules below are written
generally, not tied to vaccines: the same shape applies whether the exposure of interest is a
drug, a device, a procedure, a vaccine, or a behavioral intervention. Target trial emulation's
logic doesn't change with the exposure type — a well-defined intervention as of an index date,
compared against a well-defined alternative, in a well-defined population, followed for a
well-defined outcome. Only the vocabulary changes. See `criteria-writing-rules.md` for the
matching inclusion/exclusion conventions — the two overlap heavily in the real data (Population
routinely folds in what are really inclusion criteria) and are meant to be drafted together.

## Population (P)

A real `Population` field combines three distinct things in one clause list; a good P states all
three, not just a demographic:

1. **Demographic/clinical eligibility boundary** — an age threshold anchored to a reference date,
   or a qualifying diagnosis/condition.
2. **Setting/data-source membership** — a named registry, health system, insurer, or nationwide
   database. This doubles as the data-availability boundary (see `criteria-writing-rules.md`).
3. **A baseline exposure-history qualifier**, when the design calls for one — e.g. "who had NOT
   previously received the study drug" for a new-user design, or "who had already received a
   qualifying prior dose/procedure" for a sequential or booster-style design.

Examples, showing the same shape across exposure types:
- "Adults aged ≥18 years with a new type 2 diabetes diagnosis, continuously
  enrolled in [claims database] for ≥365 days before the index prescription date, with no prior
  GLP-1 receptor agonist prescription."

Both are: demographic boundary + setting/data-source + baseline exposure-history qualifier, each
anchored to the index date. Don't drop any of the three just because the raw research question
only mentions the demographic part.

## Intervention (I) — "TreatmentGroup" in the reference data

Name the **specific** exposure precisely: the agent/device/procedure (generic name, plus brand
when that distinction matters), the dose/regimen, and the sequence/timing anchor (e.g. "third
booster dose", "first prescription fill", "index procedure", "maintenance-dose visit").

When several specific agents are being treated as ONE exposure definition — the reference data
does this constantly for vaccines (`"BNT162b2 or mRNA-1273"`) — state the shared classification
rationale explicitly rather than leaving the grouping implicit: "any GLP-1 receptor agonist
(semaglutide, liraglutide, dulaglutide) — grouped by shared mechanism, not by brand or
manufacturer." A bare list of brand names with no stated grouping logic leaves it unclear whether
the study means "this exact molecule" or "this whole class."

## Comparator (C) — "ComparatorGroup" in the reference data

The reference data's `ComparatorGroup` values collapse into four reusable comparator-*design*
patterns that any TTE study picks from — not something specific to vaccines:

| Pattern | Reference-data wording | General form |
|---|---|---|
| **Non-user / untreated** | `unvaccinated` | no exposure to the intervention (or its class) at all |
| **Active comparator** | `alternative-vaccine` | a *different* agent/device/procedure used for the same indication — not a mechanistically-unrelated one |
| **Not-yet-exposed** (prevalent new-user / sequential design) | `not-yet-vaccinated` | a person who will receive the exposure later but hasn't yet at this point in time — the standard immortal-time-bias guard |
| **Alternative regimen/schedule** | `Alternative schedule` | the same agent, at a different dose/timing/sequence |

Pick ONE of these explicitly and say *why* — i.e. which source of bias or confounding it's chosen
to control for (new-user vs. prevalent-user design, active vs. non-user comparison). A bare
"untreated" or "no exposure" comparator, with no stated rationale, is not yet a design choice —
it's a placeholder for one. See `target-trial-emulation` (this repo's other skill) for the full
bias-avoidance reasoning behind each pattern.

## Outcome (O) — "PrimaryOutcome" in the reference data

List each outcome as its own named clinical event, not a vague composite — unless a composite
truly is the intended endpoint, in which case name it as one explicitly (e.g. "the composite of
hospitalization or death within 30 days"). Real `PrimaryOutcome` fields are typically a short list
of 1–4 distinct, ascertainable events ("hospitalization", "all-cause mortality", "ICU admission"),
each phrased as a checkable clinical event a chart or claims record could confirm — the same
"checkable fact" convention `criteria-writing-rules.md` asks for in inclusion/exclusion criteria.
Avoid outcome wording that can't be pinned to a code or a chart finding (e.g. "improvement" or
"benefit" alone, with no defined event or threshold).

## What generalizes and what doesn't

The comparator taxonomy, Population's three-part shape, and Outcome's checkable-event convention
above hold regardless of exposure type — they're TTE design concepts, not vaccine concepts. What
IS specific to the vaccine studies in the raw reference data — dose-interval language ("28 ± 5
days between doses"), primary-series/booster sequencing — is just one instance of the more general
"regimen/timing anchor" requirement under Intervention above. Translate it to whatever the actual
exposure's own dosing/sequencing concept is: an induction vs. maintenance dose for a drug, an
implant vs. revision procedure for a device, an initial vs. refresher session for a behavioral
intervention.
