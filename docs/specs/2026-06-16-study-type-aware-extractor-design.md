---
tags: ["development", "glp1", "evidence-synthesis", "extract", "design", "y2026"]
created: 2026-06-16
status: development
title: Living Evidence — Study-type-aware extractor (design)
---

## Summary

Design for **A**: condition claim extraction on the classified `study_type` (design tier). One base extractor prompt plus a small per-tier specialization block (case_report / synthesis / primary), selected by `study_type`; other context stays prompt variables, not separate prompts. `study_type` also routes the claim `frame` default and the `rob_tool` stamp (build-spec P2 line 36: "study-type classify routes frame + RoB tool"). Surfaced by manual verification: a one-size prompt over-extracts cited literature on case reports and misses table/GRADE subgroup estimates on meta-analyses.

**Status (2026-06-16):** design approved; implementing inline (TDD) — tightly coupled to one signature change.

## Change

1. **Thread `study_type`**: `ClaimExtractor.extract(full_text, scope, title, study_type=None)` (Protocol + `FakeExtractor` + `OpenRouterClaimExtractor` + `DualExtractorReconciler`); `run_extract` passes `study.study_type`. Default `None` → current generic behavior (backward-compatible).

2. **Per-tier system prompt** (`_system_for(study_type)` = base + tier block):
   - base (all tiers): existing "extract only THIS study's own findings, not cited literature" rule.
   - `case_report`: the finding is the described case (n=1, no effect sizes); never emit OR/HR/RR (those are cited).
   - `synthesis`: capture the pooled primary estimate AND each prespecified subgroup as separate claims; prefer numeric estimates from results/GRADE tables over prose.
   - `primary` (default): the study's own primary + secondary estimates.

3. **Frame default by tier** (`build_claims`): `case_report`→`ICO`, else `PICO` (extractor's per-claim `frame` still wins when present).

4. **RoB tool stamp** (`Claim.rob_tool`, deterministic, by `pub_types`+tier): `Randomized Controlled Trial` in pub_types → `RoB 2`; observational `primary` → `ROBINS-I`; `synthesis` → `AMSTAR 2`; `case_report` → `null`. `rob_rating` stays human (null).

5. **Context as variables**: the tier block is interpolated into the single base template; nothing else forks.

## Files
- `tools/extract/extractor.py` — Protocol + Fake signature `+study_type`
- `agent/openrouter_extractor.py` — `_system_for(study_type)`; pass through
- `agent/dual_extractor.py` — thread `study_type` to A/B + judge
- `tools/pipeline/extract_run.py` — pass `study.study_type`
- `tools/extract/claims.py` — `build_claims(..., study_type=None, pub_types=None)`; frame default + `rob_tool`
- tests: `test_extractor.py`, `test_claims_build.py`, `test_extract_run.py`

## Out of scope (YAGNI)
- Finer RoB tools beyond the four above; full RoB *rating* (human).
- New prompts per data-source/venue (those stay variables if added later).
- The reporting-standard schema expansion (separate roadmap item #7).
