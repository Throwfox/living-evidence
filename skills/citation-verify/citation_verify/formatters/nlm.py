"""NLM-style citation formatter (PubMed-native)."""
from __future__ import annotations

from citation_verify.models import CanonicalRecord


def _authors(authors: list[str], max_n: int = 6) -> str:
    if not authors:
        return ""
    if len(authors) > max_n:
        return ", ".join(authors[:max_n]) + ", et al"
    return ", ".join(authors)


def format(rec: CanonicalRecord) -> str:
    parts: list[str] = []
    authors_str = _authors(rec.authors)
    if authors_str:
        parts.append(authors_str + ".")
    if rec.title:
        title = rec.title.rstrip(".")
        parts.append(f"{title}.")
    if "Book" in rec.publication_type:
        if rec.container_title:
            parts.append(f"{rec.container_title};")
        parts.append(f"{rec.year}.")
    else:
        if rec.journal:
            parts.append(f"{rec.journal}.")
        volissue = ""
        if rec.volume:
            volissue = rec.volume
            if rec.issue:
                volissue += f"({rec.issue})"
        pages = f":{rec.pages}" if rec.pages else ""
        if volissue or pages:
            parts.append(f"{rec.year};{volissue}{pages}.")
        else:
            parts.append(f"{rec.year}.")
    if rec.doi:
        parts.append(f"doi:{rec.doi}.")
    if rec.pmid:
        parts.append(f"PMID: {rec.pmid}.")
    return " ".join(parts)
