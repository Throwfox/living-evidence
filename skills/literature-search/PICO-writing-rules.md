# PICO Writing Rules


## This PICO seeds a search — it does not describe one already-completed study

Two hard requirements, on top of the field-specific guidance below:

1. **One or two sentences per field.** Population/Intervention/Comparator/Outcome are short,
   general statements a search query gets built from — not a paragraph, and not a restated
   protocol section.
2. **Never invent a specific the research objective didn't give.** No fabricated day-counts,
   registry/database/institution names, or exact calendar windows. If the objective doesn't
   specify a boundary, leave that boundary general (or omit it) rather than making one up —
   protocol-level specifics get confirmed later, once actual studies are found and extracted, not
   invented at this stage.

## Population (P)

One sentence: the demographic/clinical eligibility category (age range, qualifying diagnosis or
condition) plus, only if it's central to defining the topic, a general exposure-history framing
(new-user vs. prevalent-user) — as a category, not a number.

## Intervention (I) — "TreatmentGroup" in the reference data

One sentence: the specific exposure class (generic name, plus representative agents when grouping
several under one exposure definition) — `"GLP-1 receptor agonists (semaglutide, liraglutide,
dulaglutide)"` — without dosing/timing/sequencing minutiae the objective didn't provide. State the
grouping rationale briefly if grouping multiple agents (by shared mechanism, not by brand), but
don't expand it into a paragraph.

## Comparator (C) — "ComparatorGroup" in the reference data

Pick ONE of these four reusable comparator-design patterns and state it as a short phrase — not a
paragraph justifying the choice (that reasoning belongs in `scope_string`, not the field itself):

| Pattern | Short phrase to use | What it means |
|---|---|---|
| **Non-user / untreated** | `"non-users of the study drug"` | no exposure to the intervention (or its class) at all |
| **Active comparator** | `"an active comparator: [alternative agent/class]"` | a *different* agent used for the same indication |
| **Not-yet-exposed** | `"not-yet-treated patients (sequential/new-user design)"` | will receive the exposure later but hasn't yet — the immortal-time-bias guard |
| **Alternative regimen** | `"an alternative dose/regimen of the same drug"` | same agent, different dose/timing |


## Outcome (O) — "PrimaryOutcome" in the reference data

One sentence naming 1–4 distinct, checkable clinical events (`"hospitalization, all-cause
mortality, ICU admission"`) — not a paragraph elaborating ascertainment method or coding details.

## What generalizes and what doesn't

The comparator taxonomy and Outcome's checkable-event convention hold regardless of exposure type
— they're TTE design concepts, not vaccine concepts. What IS specific to the vaccine studies in
the raw reference data — dose-interval language, primary-series/booster sequencing — is just one
instance of a general regimen/timing concept; translate it to whatever the actual exposure's own
dosing concept is (a drug's induction vs. maintenance dose, a device's implant vs. revision
procedure) *only when the research objective actually specifies it* — otherwise leave it out
rather than inventing a placeholder value for it.
