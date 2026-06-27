"""Vancouver-style citation formatter."""
from __future__ import annotations

from citation_verify.models import CanonicalRecord


def _authors(authors: list[str]) -> str:
    if not authors:
        return ""
    if len(authors) > 6:
        return ", ".join(authors[:6]) + ", et al"
    return ", ".join(authors)


def format(rec: CanonicalRecord) -> str:
    parts: list[str] = []
    auth = _authors(rec.authors)
    if auth:
        parts.append(auth + ".")
    if rec.title:
        parts.append(rec.title.rstrip(".") + ".")
    if "Book" in rec.publication_type and rec.container_title:
        parts.append(f"{rec.container_title}; {rec.year}.")
    else:
        loc = []
        if rec.journal:
            loc.append(f"{rec.journal}.")
        vol = rec.volume or ""
        if rec.issue:
            vol += f"({rec.issue})"
        pgs = f":{rec.pages}" if rec.pages else ""
        loc.append(f"{rec.year};{vol}{pgs}.")
        parts.append(" ".join(loc))
    if rec.doi:
        parts.append(f"https://doi.org/{rec.doi}")
    return " ".join(parts)
