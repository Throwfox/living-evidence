"""Derive a claim's analysis role from stored extractor signals, and parse the
`--outcomes` focus filter that threads through canonicalize + review-queue.

This is the read-time deriver (the "Option B" design): no schema field, no
re-extraction — it reads signals the extractor already populates, so it works on
any existing store. An explicit `claim_role` field can later override it.

Signals used (all present in current claims):
  - `outcome.is_primary is True`  -> the study's designated primary outcome
    (CONSORT / the extractor's `is_primary` flag on the outcome facet).
  - `rwe.subgroup_analyses` / `rwe.sensitivity_analyses` -> stratum / analysis
    descriptors. A claim whose outcome/population text names one of those strata
    is treated as that kind of sub-result. When the list is non-empty but its
    wording paraphrases rather than echoes the label, a label that
    self-declares its role ("... (sensitivity analysis: ...)") still matches.

Everything else (a non-primary main-cohort outcome) is `secondary`.

Heuristic + upgradeable, by design:
  - A **specificity guard** stops generic descriptors ("sex", "age") from
    false-matching a main-cohort claim; only entries carrying a digit or a
    multi-word phrase are matched, and the match is a normalized substring.
  - Subgroups reported in RCTs (which carry `rct`, not `rwe`) are not detected
    here; they fall through to primary/secondary via `is_primary`.
"""
from __future__ import annotations

import re

# Ordered widest-to-narrowest relevance; also the accepted `--outcomes` tokens.
ROLES: tuple[str, ...] = ("primary", "secondary", "subgroup", "sensitivity")
MAIN_ROLES: frozenset[str] = frozenset({"primary", "secondary"})

_WS = re.compile(r"\s+")


def _norm(s: str | None) -> str:
    return _WS.sub(" ", (s or "").strip().lower())


def _is_specific(entry_norm: str) -> bool:
    """A subgroup/sensitivity descriptor is specific enough to match on iff it
    carries a digit (e.g. 'BMI 30-40 kg/m²') or is a multi-word phrase. Bare
    generic tokens ('sex', 'age', 'race') are rejected to avoid false matches."""
    if any(ch.isdigit() for ch in entry_norm):
        return True
    return len(entry_norm.split()) >= 2


def _claim_strata_text(claim) -> str:
    """The claim text a stratum name would appear in: the outcome and population
    label + code (normalized, joined)."""
    parts: list[str] = []
    for facet_name in ("outcome", "population"):
        facet = getattr(claim, facet_name, None)
        if facet is not None:
            parts.append(_norm(getattr(facet, "label", None)))
            parts.append(_norm(getattr(facet, "code", None)))
    return " ".join(p for p in parts if p)


def _matches(entries, haystack: str) -> bool:
    if not entries or not haystack:
        return False
    for entry in entries:
        e = _norm(entry)
        if e and _is_specific(e) and e in haystack:
            return True
    return False


# Self-declaring phrases: a label that announces its own role in these exact
# words counts even when the backing list entry paraphrases the stratum in
# different wording (e.g. label "sensitivity analysis: excluding follow-up <6
# months" vs. list entry "excluding patients with follow-up duration less than
# 6 months" — no substring overlap, but the label already says what it is).
# The full phrase (not just "sensitivity"/"subgroup") avoids false-positives
# like "insulin sensitivity".
_SELF_DECLARE = {"subgroup": "subgroup analysis", "sensitivity": "sensitivity analysis"}


def _self_declares(haystack: str, kind: str) -> bool:
    return _SELF_DECLARE[kind] in haystack


def claim_role(claim) -> str:
    """Return one of ROLES for a Claim node (deterministic, no I/O)."""
    outcome = getattr(claim, "outcome", None)
    if outcome is not None and getattr(outcome, "is_primary", None) is True:
        return "primary"
    rwe = getattr(claim, "rwe", None)
    if rwe is not None:
        haystack = _claim_strata_text(claim)
        subgroup_entries = getattr(rwe, "subgroup_analyses", None)
        sensitivity_entries = getattr(rwe, "sensitivity_analyses", None)
        if _matches(subgroup_entries, haystack):
            return "subgroup"
        if _matches(sensitivity_entries, haystack):
            return "sensitivity"
        # Fallback: the list is real (non-empty) but its wording didn't match;
        # a self-declaring label still counts.
        if subgroup_entries and _self_declares(haystack, "subgroup"):
            return "subgroup"
        if sensitivity_entries and _self_declares(haystack, "sensitivity"):
            return "sensitivity"
    return "secondary"


def parse_roles(spec: str | None) -> set[str] | None:
    """Parse an `--outcomes` value into a validated role set, or None for 'keep
    all'. None / '' / 'all' -> None. 'main' expands to primary+secondary. Unknown
    tokens raise ValueError so a typo fails loudly rather than silently dropping."""
    if spec is None:
        return None
    text = spec.strip().lower()
    if not text or text == "all":
        return None
    out: set[str] = set()
    for tok in (t.strip() for t in text.split(",")):
        if not tok:
            continue
        if tok == "main":
            out |= set(MAIN_ROLES)
        elif tok in ROLES:
            out.add(tok)
        else:
            raise ValueError(
                f"unknown outcome role: {tok!r} "
                f"(choose from {', '.join(ROLES)}, main, all)")
    return out or None


def include_claim(claim, roles: set[str] | None) -> bool:
    """True if the claim passes the role filter. roles=None keeps everything."""
    return roles is None or claim_role(claim) in roles
