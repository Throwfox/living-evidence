"""MEDLINE source adapter - PubMed E-utilities restricted to medline[sb].

Excludes in-process citations, PMC-only articles, author manuscripts, and
preprints - see data_source/medline/guide.md.
"""
from __future__ import annotations

from . import pubmed as _pubmed


def search(query: str, get, **kwargs) -> list[str]:
    return _pubmed.search(f"({query}) AND medline[sb]", get, **kwargs)


def fetch(pmids: list[str], get_text, **kwargs) -> list[dict]:
    kwargs.setdefault("source", "medline")
    return _pubmed.fetch(pmids, get_text, **kwargs)
