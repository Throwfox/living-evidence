"""Study design-tier classification from PublicationType + title.

The *detection* of a study's design tier lives here (deterministic, derived from
the authoritative PubMed PublicationType plus a title fallback). The *action* for
each tier (keep vs exclude) is policy, configured separately — see
`DEFAULT_EXCLUDED_TIERS` and the `design_screen.excluded_tiers` config block — so
the rules can be tuned without code changes.

Tiers:
- ``primary``           — primary evidence (RCT, cohort, case-control, registry,
                          pharmacovigilance, plain Journal Article). Kept.
- ``synthesis``         — systematic review / meta-analysis. Kept, grouped apart
                          (they pool the same primary studies).
- ``case_report``       — case report / case series. Kept, grouped apart (low
                          weight, anecdotal).
- ``narrative_review``  — non-systematic / mechanistic review. Excluded by default.
- ``editorial``         — editorial, comment, letter, news. Excluded by default.

PubMed under-indexes very recent papers (a 2026 meta-analysis may carry only the
generic "Review" type), so a title regex backstops the synthesis detection.
"""
from __future__ import annotations

import re

PRIMARY = "primary"
SYNTHESIS = "synthesis"
RCT = "rct"
CASE_REPORT = "case_report"
NARRATIVE_REVIEW = "narrative_review"
EDITORIAL = "editorial"

# Default policy: which tiers are screened OUT before the relevance judge.
# Override via config.json: {"design_screen": {"excluded_tiers": [...]}}.
# Values are class OR design names (checked against study_class AND study_design):
#   "narrative_review" matches study_design="narrative_review" (synthesis subtype)
#   "non_research"     matches study_class="non_research" (editorial/comment/letter/news)
DEFAULT_EXCLUDED_TIERS = frozenset({"narrative_review", "non_research"})

# A "focus" is a named preset that expands to a set of excluded design tiers.
# "all" reproduces the prior default (only junk excluded); "rwd" keeps
# observational `primary` only. Add presets here as the corpus grows.
FOCUS_PRESETS = {
    "rwd": frozenset({"interventional", "synthesis", "preclinical_human",
                      "preclinical_animal", "basic_invitro", "non_research"}),
    "all": frozenset({"preclinical_human", "preclinical_animal",
                      "basic_invitro", "non_research"}),
}
DEFAULT_FOCUS = "rwd"


def resolve_excluded_tiers(focus: str | None = None,
                           explicit: "set[str] | None" = None) -> "set[str]":
    """Resolve which design tiers to screen OUT before the relevance judge.

    Precedence: an explicit excluded_tiers set wins (full manual control);
    else the named focus preset; else DEFAULT_FOCUS. An unknown focus name
    falls back to DEFAULT_FOCUS so the pipeline never crashes on a typo.
    """
    if explicit is not None:
        return set(explicit)
    if focus is None:
        focus = DEFAULT_FOCUS
    return set(FOCUS_PRESETS.get(focus, FOCUS_PRESETS[DEFAULT_FOCUS]))


def resolve_focus_name(focus: str | None = None,
                       explicit: "set[str] | None" = None) -> str:
    """Effective focus NAME, used to decide whether to fetch the CT.gov trial
    stream. An explicit excluded_tiers override is treated as 'all' so a manual
    tier override never silently suppresses trials; otherwise the given focus
    or DEFAULT_FOCUS."""
    if explicit is not None:
        return "all"
    return focus or DEFAULT_FOCUS

_SYNTHESIS_TITLE_RE = re.compile(r"\b(systematic review|meta[-\s]?analys[ie]s)\b", re.I)
_CASE_TITLE_RE = re.compile(r"\bcase (report|series)\b|\ba case of\b|:\s*a case\b", re.I)
_SYNTHESIS_PT = {"meta-analysis", "systematic review"}
_RCT_PT = {
    "randomized controlled trial",
    "controlled clinical trial",
    "clinical trial",
    "clinical trial, phase i", "clinical trial, phase ii",
    "clinical trial, phase iii", "clinical trial, phase iv",
    "pragmatic clinical trial", "adaptive clinical trial",
    "equivalence trial",
}
_RCT_TITLE_RE = re.compile(
    r"\brandomi[sz]ed controlled trial\b|\brandomi[sz]ed\b.*\btrial\b|"
    r"\bplacebo[-\s]controlled\b.*\btrial\b|\bRCT\b", re.I)
_TTE_TITLE_RE = re.compile(
    r"\b(target trial|trial emulation|emulat)", re.I)
_EDITORIAL_PT = {"editorial", "comment", "letter", "news"}


STUDY_CLASSES = frozenset({
    "interventional", "observational", "synthesis",
    "preclinical_human", "preclinical_animal", "basic_invitro", "non_research",
})

NCIT_CLASS = {
    "interventional": "C98388", "observational": "C16084", "synthesis": None,
    "preclinical_human": "C15862", "preclinical_animal": "C93130",
    "basic_invitro": "C15263", "non_research": "C223335",
}
NCIT_DESIGN = {
    "rct": "C15417", "nonrandomized_trial": "C93043",
    "cohort": "C15208", "case_control": "C15197", "cross_sectional": "C53310",
    "case_report": "C15362", "meta_analysis": "C17886",
    "systematic_review": None, "narrative_review": "C42729",
}

# Controlled study_design subcategories (the keys of NCIT_DESIGN). The judge
# validates against this so an out-of-vocab free-text design (e.g. a deferred
# "pharmacovigilance/disproportionality analysis") is never persisted.
STUDY_DESIGNS = frozenset(NCIT_DESIGN)


def _code_for(study_class: str, study_design: str | None) -> str | None:
    """The NCIT code for the most specific resolved level: the design code when a
    design is set and known, else the class code. None when neither resolves."""
    if study_design is not None:
        return NCIT_DESIGN.get(study_design)
    return NCIT_CLASS.get(study_class)


def excluded_match(study_class: "str | None", study_design: "str | None",
                   excluded: "set[str]") -> "str | None":
    """The class or design token that puts a study in the excluded set, else None."""
    if study_class is not None and study_class in excluded:
        return study_class
    if study_design is not None and study_design in excluded:
        return study_design
    return None


def classify_study(pub_types: list[str] | None,
                   title: str | None) -> "tuple[str, str | None, str | None] | None":
    """Layer-1 deterministic study classification from MeSH PublicationType + a
    title backstop. Returns (study_class, study_design, design_code), or None when
    nothing matches (incl. a bare 'Journal Article') — None means 'PubMed did not
    resolve this; ask the judge', NOT a fallthrough class."""
    pts = {(p or "").strip().lower() for p in (pub_types or [])}
    title = title or ""

    def out(cls: str, design: str | None) -> "tuple[str, str | None, str | None]":
        return cls, design, _code_for(cls, design)

    # synthesis first (a meta-analysis OF rcts must not be read as an rct)
    if "meta-analysis" in pts or _SYNTHESIS_TITLE_RE.search(title):
        return out("synthesis", "meta_analysis")
    if "systematic review" in pts:
        return out("synthesis", "systematic_review")
    if pts & _RCT_PT or (_RCT_TITLE_RE.search(title) and not _TTE_TITLE_RE.search(title)):
        return out("interventional", "rct")
    if "case reports" in pts or _CASE_TITLE_RE.search(title):
        return out("observational", "case_report")
    if "review" in pts:
        return out("synthesis", "narrative_review")
    if pts & _EDITORIAL_PT:
        return out("non_research", None)
    return None


def classify_design_tier(pub_types: list[str] | None, title: str | None) -> str:
    """Return the design tier for a study from its PublicationType list + title.

    Order matters: synthesis (the highest-value review form) is detected before
    the generic narrative-review fallback so a systematic review/meta-analysis
    that PubMed tagged only as "Review" is not mislabeled narrative.
    """
    pts = {(p or "").strip().lower() for p in (pub_types or [])}
    title = title or ""
    if pts & _SYNTHESIS_PT or _SYNTHESIS_TITLE_RE.search(title):
        return SYNTHESIS
    if pts & _RCT_PT or (_RCT_TITLE_RE.search(title) and not _TTE_TITLE_RE.search(title)):
        return RCT
    # Title fallback mirrors synthesis: PubMed under-tags recent papers, so a
    # case report tagged only "Journal Article" is still caught by its title.
    if "case reports" in pts or _CASE_TITLE_RE.search(title):
        return CASE_REPORT
    if "review" in pts:
        return NARRATIVE_REVIEW
    if pts & _EDITORIAL_PT:
        return EDITORIAL
    return PRIMARY
