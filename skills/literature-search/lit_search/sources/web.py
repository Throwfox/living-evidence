"""Web-search fallback adapter.

Per data_source/web/guide.md, this path is PubMed (wrapped here) plus other
platforms (Semantic Scholar, Scopus, Europe PMC) searched through Claude
Code's own WebSearch/WebFetch tools - those aren't a deterministic HTTP API
this module can call, so only the PubMed piece is wrapped here.
"""
from __future__ import annotations

from . import pubmed as _pubmed


def search(query: str, get, **kwargs) -> list[str]:
    return _pubmed.search(query, get, **kwargs)


def fetch(pmids: list[str], get_text, **kwargs) -> list[dict]:
    kwargs.setdefault("source", "web")
    return _pubmed.fetch(pmids, get_text, **kwargs)
