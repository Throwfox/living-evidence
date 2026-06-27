"""NLM-style journal abbreviation table for citation matching.

Loads NLM's full generated journal table at first use, with a small curated
fallback table for local aliases not present in the NLM source.

The map is bidirectional: NORMALIZE_TO_CANONICAL[any-form-lowercased] = canonical key.
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path


# canonical key (NLM ISO abbreviation, lowercased without periods) → full forms
_CANONICAL_JOURNALS = {
    # General medicine
    "n engl j med": ["new england journal of medicine", "nejm"],
    "lancet": ["the lancet"],
    "jama": ["journal of the american medical association"],
    "bmj": ["british medical journal", "bmj clinical research ed"],
    "ann intern med": ["annals of internal medicine"],
    # Oncology
    "j clin oncol": ["journal of clinical oncology", "jco"],
    "lancet oncol": ["lancet oncology", "the lancet oncology"],
    "j natl cancer inst": ["journal of the national cancer institute", "jnci"],
    "clin cancer res": ["clinical cancer research", "ccr"],
    "cancer": ["cancer journal"],
    "cancer res": ["cancer research"],
    "nat rev cancer": ["nature reviews cancer"],
    "jco oncol pract": ["jco oncology practice"],
    # Cardiology
    "circulation": [],
    "j am coll cardiol": ["journal of the american college of cardiology", "jacc"],
    "eur heart j": ["european heart journal"],
    # Nature/Science family
    "nature": [],
    "science": [],
    "cell": [],
    "nat med": ["nature medicine"],
    "nat biotechnol": ["nature biotechnology"],
    "nat genet": ["nature genetics"],
    "nat methods": ["nature methods"],
    "sci transl med": ["science translational medicine"],
    "pnas": ["proceedings of the national academy of sciences",
             "proc natl acad sci u s a"],
    # Biostat / methods
    "biostatistics": [],
    "stat med": ["statistics in medicine"],
    "ann appl stat": ["annals of applied statistics"],
    "j am stat assoc": ["journal of the american statistical association", "jasa"],
    # Health policy / economics
    "j health econ": ["journal of health economics"],
    "health aff": ["health affairs"],
    "milbank q": ["milbank quarterly"],
    # Pharmacology
    "clin pharmacol ther": ["clinical pharmacology and therapeutics"],
    "drug discov today": ["drug discovery today"],
    # Informatics / digital health
    "j am med inform assoc": ["journal of the american medical informatics association", "jamia"],
    "j biomed inform": ["journal of biomedical informatics", "jbi"],
    "npj digit med": ["npj digital medicine"],
    # AI / ML
    "j mach learn res": ["journal of machine learning research", "jmlr"],
    "ieee trans pattern anal mach intell": ["ieee transactions on pattern analysis and machine intelligence"],
    # Public health
    "am j public health": ["american journal of public health"],
    "annu rev public health": ["annual review of public health"],
    # Endocrinology / diabetes
    "diabetes care": [],
    "diabetologia": [],
    "n engl j med": ["new england journal of medicine"],
}


def _norm(s: str) -> str:
    """Lowercase, strip periods, collapse whitespace."""
    s = (s or "").lower().replace(".", "")
    return " ".join(s.split())


@lru_cache(maxsize=1)
def _load_nlm_journals() -> list[dict[str, str]]:
    path = Path(__file__).with_name("journals_nlm.json")
    if not path.exists():
        return []
    payload = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(payload, dict):
        journals = payload.get("journals", [])
        return journals if isinstance(journals, list) else []
    if isinstance(payload, list):
        return payload
    return []


@lru_cache(maxsize=1)
def _normalize_map() -> dict[str, str]:
    normalize: dict[str, str] = {}
    for record in _load_nlm_journals():
        canonical = _norm(record.get("canonical", ""))
        if not canonical:
            continue
        normalize[canonical] = canonical
        for key in ("full", "med_abbr"):
            value = _norm(record.get(key, ""))
            if value:
                normalize[value] = canonical

    for canonical, aliases in _CANONICAL_JOURNALS.items():
        normalize[_norm(canonical)] = canonical
        for alias in aliases:
            normalize[_norm(alias)] = canonical
    return normalize


def canonical_form(name: str) -> str:
    """Return the canonical NLM-style abbreviation for a journal name.
    If not in the table, return the lowercased+stripped input — at least
    case/punctuation differences won't trigger false mismatch."""
    if not name:
        return ""
    return _normalize_map().get(_norm(name), _norm(name))


def journals_equivalent(a: str, b: str) -> bool:
    """True if two journal names resolve to the same canonical form."""
    return canonical_form(a) == canonical_form(b)
