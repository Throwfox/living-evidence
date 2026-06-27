"""APA-style citation formatter."""
from __future__ import annotations

from citation_verify.models import CanonicalRecord


def _authors_apa(authors: list[str]) -> str:
    """APA: Last, F. M., Last, F. M., & Last, F. M."""
    formatted = []
    for a in authors:
        parts = a.split()
        if len(parts) >= 2:
            initials = ". ".join(parts[1]) + "."
            formatted.append(f"{parts[0]}, {initials}")
        else:
            formatted.append(a)
    if not formatted:
        return ""
    if len(formatted) > 20:
        formatted = formatted[:19] + ["..."] + [formatted[-1]]
    if len(formatted) == 1:
        return formatted[0]
    return ", ".join(formatted[:-1]) + f", & {formatted[-1]}"


def format(rec: CanonicalRecord) -> str:
    parts = []
    auth = _authors_apa(rec.authors)
    if auth:
        parts.append(f"{auth}")
    parts.append(f"({rec.year}).")
    if rec.title:
        parts.append(rec.title.rstrip(".") + ".")
    if "Book" in rec.publication_type and rec.container_title:
        parts.append(f"{rec.container_title}.")
    elif rec.journal:
        loc = rec.journal
        if rec.volume:
            loc += f", {rec.volume}"
            if rec.issue:
                loc += f"({rec.issue})"
        if rec.pages:
            loc += f", {rec.pages}"
        parts.append(loc + ".")
    if rec.doi:
        parts.append(f"https://doi.org/{rec.doi}")
    return " ".join(parts)
