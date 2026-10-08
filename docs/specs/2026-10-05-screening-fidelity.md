# Design: screening fidelity (methods text vs code)

Date: 2026-10-05

## Problem

The published methods text says reviewers reassess each record against the prespecified
design-exclusion policy, that excluded-design records are rejected, that a record is not discarded
when a reviewer is unavailable, and that records needing review are retained, marked, and passed to
citation verification. The FIND screening code did not do all of that. Four gaps, from the audit:

| # | Gap |
|---|-----|
| G1 | Reviewers never saw the design-exclusion policy; their class was ignored whenever PubMed had already classified the study. |
| G2 | One reviewer raising `JudgeUnreachable` discarded the other reviewer's verdict. |
| G3 | Class-based rejection overwrote `Relevance`, losing the judge's reason and confidence. |
| G4 | Review flags were computed only for accepted studies; queued studies lost low-confidence, tiebreak and unjudged flags. |

Implementation plan: `docs/plans/2026-10-05-screening-fidelity.md`.

## Decisions

- **D1: consensus is needed to exclude on reviewer class.** A deterministic PubMed class is not
  overridden by one LLM. A record is rejected on reviewer-assessed class only when both reviewers
  return the same class (or the tiebreaker decided). If they disagree, class/design is left
  unresolved and a review flag is raised. A field supplied by only one reviewer (the other returned
  none, or a malformed value that the judge turns into none) is kept on the verdict as
  `Relevance.unconfirmed_fields`; it is never adopted onto the study and never excludes. If it
  would have excluded, the study is kept and flagged ("supplied by one reviewer only; kept for
  review"). A tiebreaker class or design counts as confirmed only when it matches a reviewer's.
- **D2: a lone reviewer never rejects.** If one reviewer is down, the survivor's `relevant=True` is
  kept as `True`; `relevant=False` becomes `relevant=None` (unsure, fail-open keep). The survivor's
  class is not used for exclusion. Both outcomes carry a review flag.
- **D3: reviewers are told the policy, but the pipeline rejects.** The prompt asks the reviewer to
  classify by the study's actual design, not by whether it is excluded, so the model is not biased
  toward a verdict. The pipeline performs the rejection, which keeps "excluded" deterministic and
  auditable.
- **D4: the `flagged` counter is unchanged.** It still counts accepted-and-flagged studies only. No
  new result key; flags are visible per study via `needs_review` / `review_reasons`.

## Shipped behavior

- `ScreeningProtocol.design_exclusions` is injected by `run_find_digest` and shown to both
  reviewers.
- Class/design needs both-reviewer consensus; disagreement gives unresolved class plus a flag.
- With one reviewer down the verdict is a single-reviewer verdict: it never rejects and is flagged.
- A reviewer-assessed excluded class rejects even when PubMed classified the study; the stored
  class is not overwritten. This applies only to confirmed (both-reviewer) values; unconfirmed
  ones are skipped as described in D1.
- `mark_excluded` preserves the judge's verdict, confidence, `decision_trace`, backend and model, and
  stamps `screening_method` and `screened_at`. A prior verdict with no content (no reason,
  confidence, trace, flags, class, design, backend, model or prompt_version) counts as no prior.
- Review flags (`needs_review` / `review_reasons`, including `Relevance.flags` raised by the judge)
  are recorded for queued studies as well as accepted ones. The Find page shows them on queued
  cards.
- `rescreen` preserves the prior verdict when it ejects a study. It also ejects on the class the
  reviewers agreed on and stored only on `relevance` (PubMed's class differed), skipping any field
  in `unconfirmed_fields`, so it matches what `find` would decide.
- The judge's `PROMPT_VERSION` is `screening-v2`: the system prompt gained the design-exclusion
  policy text, so verdicts from before that change (`screening-v1`) are distinguishable.
- Queued promotion (`accept_queued_study`) carries the review flags forward.

## Audit-trail fields

The branch already records a frozen screening input (with sha256), a per-run screening ledger,
`decision_trace`, `screening_method` and `screened_at`. This work keeps them intact on rejection and
adds one value to `screening_method`: `rescreen_class_rule`, stamped by `rescreen` when it ejects a
study on class. The full set is `design_rule`, `judge`, `judge_unreachable`, `judge_class_rule` and
`rescreen_class_rule`.

## Not doing

- The tiebreaker as a substitute for a failed reviewer.
- Retry/backoff on reviewer calls.
- A separate config source for design exclusions (the existing `excluded_tiers` that `find` and
  `refresh` already resolve is reused).

## Known limitations

- `_single` keeps the survivor's confidence while mapping an irrelevant verdict to `relevant=None`,
  so a confident-but-unsure result can suppress the low-confidence flag. The "unjudged (judge
  unreachable)" flag text also fires for this case; the single-reviewer flag disambiguates.
- `judge=None, scope=""` still freezes an empty protocol.
- Class and design are confirmed independently: a confirmed class can carry a design that only one
  reviewer supplied (listed in `unconfirmed_fields`; it is neither adopted nor used to exclude).
  Studies stored before this rule have an empty `unconfirmed_fields`. For `find` and the judges
  this is unchanged behaviour. For `rescreen` it is new: it previously ignored `relevance.*`
  entirely, so records stored before this branch now have their `relevance.study_class/design`
  trusted when rescreen runs. A read-only probe over the 50 stores on disk found zero newly
  matching studies.
- On the tiebreak path the class and the design can each be confirmed by a different reviewer (the
  tiebreaker's class matches A, its design matches B). The tiebreaker also sees both reviewers'
  outputs, so its "match" can be copying rather than independent agreement.
