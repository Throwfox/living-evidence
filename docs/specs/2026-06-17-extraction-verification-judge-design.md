---
tags: ["development", "glp1", "evidence-synthesis", "extract", "verify", "design", "y2026"]
created: 2026-06-17
status: development
title: Living Evidence — Extraction-verification judge (design)
---

## Summary

Design for **#5**: a comprehensive extraction-verification judge that, after the extractor produces claims, checks each claim against the rendered source (full text + tables/GRADE) and auto-flags those whose finding does not match the source, whose quotes aren't grounded, or that are incoherent/degenerate. The machine analog of the human review pass — catches the tirzepatide 1.22-vs-Table-3-2.50 mismatch, the MACE outcome-conflation, and the `(unspecified)`-intervention degenerate claims, so humans review fewer, higher-signal claims. Decisions (forks confirmed): **dual verifier + judge** backend (mirrors the extractor reconciler); verdicts surface via the existing **needs_review + review_reasons** flag path **plus a light structured marker** on the claim; verification is **folded into extract** (optional — skipped when no LLM key). The human-review overlay still overrides on read (a human `approve` clears a machine flag).

**Status (2026-06-17):** design approved (forks); implementing inline (TDD).

## Contract

- Tools layer: `ClaimVerifier` Protocol + `FakeVerifier` + `VerifierUnreachable` in `tools/extract/verifier.py`.
  - `verify(claim: Claim, source_text: str | None) -> dict` → `{"status": "verified"|"mismatch"|"unsupported", "reason": str, "source_value": str|None}`.
- Agent layer (`agent/`): `OpenRouterClaimVerifier` (single call) + `DualVerifier` (A + B + judge), reusing `_default_post`/`_strip_fences`. Fail-OPEN: a `VerifierUnreachable` leaves the claim unverified (status `"unverified"`), never blocks.

## What the verifier checks (per claim, against the source-with-tables)
1. **Quote-grounding** — each non-null field `quote` is a (near-)verbatim span of the source.
2. **Finding-vs-source** — the finding (effect/value/CI) matches what the source states, PREFERRING results/GRADE tables over prose (the tirzepatide case).
3. **Coherence** — intervention/comparator/outcome are real and specific (not `(unspecified)`, not an estimate lifted from cited literature).

`mismatch` = a field/finding contradicts the source; `unsupported` = not findable in the source; `verified` = grounded.

## Output (on the Claim)
- New field `Claim.extraction_check: Verification | None` — reuse the `Verification` model: `status ∈ {verified, mismatch, unsupported, unverified}`, `note = reason`.
- On `mismatch`/`unsupported`: set `needs_review = True` and append `review_reasons` entry `"verify: <reason>"` (so it flows through the same overlay/UI/read path as human flags). On `unverified` (verifier down): record the marker, do not force needs_review.

## Integration (folded into extract)
- `run_extract(..., verifier: ClaimVerifier | None = None)`. After `build_claims`, if a verifier is provided, verify each claim against the resolved `text`, stamp `extraction_check`, and apply the flag. `verifier=None` (default) → no verification (extract unchanged; backward-compatible).
- CLI `extract`: build a `DualVerifier` from a config `verify` block (`verifier_a_model`/`verifier_b_model`/`judge_model`; per-key fallback to the extract trio) when `openrouter_api_key` is present; else `None` (verification skipped, extract still runs).
- `run_extract` result gains `verify_mismatches` (count of claims the verifier flagged); `record_extract` surfaces it in the extract phase counts.

## Human precedence (unchanged)
The review overlay applies at read time AFTER the machine flag: a human `approve` sets `needs_review=False` (clears the machine flag); a human `flag`/`reject`/correction wins. Machine verification only sets the baseline.

## Files
- `tools/extract/verifier.py` — Protocol + Fake + VerifierUnreachable
- `agent/openrouter_verifier.py` — single-call verifier
- `agent/dual_verifier.py` — A + B + judge
- `tools/schema/models.py` — `Claim.extraction_check`
- `tools/pipeline/extract_run.py` — verify loop + result count
- `tools/state/ledger.py` — `record_extract` surfaces verify_mismatches
- `tools/schema/cli.py` — build DualVerifier from config, pass to run_extract
- tests: `test_verifier.py`, extend `test_extract_run.py`, `test_claims_build.py`/`test_state_ledger.py` as needed

## Out of scope (YAGNI)
- A standalone `verify` re-run command (folded into extract per decision; can add later).
- Verifying studies (claims only).
- Auto-applying the source_value as a correction (it's surfaced in the reason for a human to confirm via the overlay — we do NOT auto-overwrite the extractor's value).
