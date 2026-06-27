"""Parse free-form citation strings into CitationQuery instances."""
from __future__ import annotations

import re
from citation_verify.models import CitationQuery
from citation_verify.parsers.identifier import extract_all

# Codex Q9 hotfix: cap input length at parser boundary to prevent DoS via
# pathologically-long DOI strings burning retry budget downstream.
MAX_INPUT_CHARS = 512


class CitationTooLong(ValueError):
    """Raised when a single citation input exceeds MAX_INPUT_CHARS."""


AUTHOR_YEAR_RE = re.compile(
    r"^\s*([A-Z][A-Za-z'\-]+(?:\s+[A-Z][A-Za-z'\-]+)?)\s+(\d{4})\s*(.*?)\s*$"
)
ACRONYM_YEAR_RE = re.compile(
    r"^\s*([A-Z]{2,8})\s+(\d{4})\s*(.*?)\s*$"
)


def parse_citation_string(raw: str) -> CitationQuery:
    if len(raw) > MAX_INPUT_CHARS:
        raise CitationTooLong(
            f"citation input is {len(raw)} chars; max {MAX_INPUT_CHARS}"
        )
    text = raw.strip()
    hints = extract_all(text)
    # Strip out any (PMID:...)/(DOI:...) annotations before pattern match
    text_no_id = re.sub(
        r"\s*\((?:PMID|DOI|URL|NBK):[^)]+\)", "", text, flags=re.IGNORECASE
    ).strip()
    text_no_id = re.sub(r"\bPMID[:\s]*\d{4,9}\b", "", text_no_id, flags=re.IGNORECASE)
    text_no_id = re.sub(r"\b10\.\d{4,9}/\S+\b", "", text_no_id)
    text_no_id = re.sub(r"\bNBK\d+\b", "", text_no_id, flags=re.IGNORECASE)
    text_no_id = text_no_id.strip(" ()[]")

    if text_no_id:
        m = ACRONYM_YEAR_RE.match(text_no_id) or AUTHOR_YEAR_RE.match(text_no_id)
        if m:
            hints["author"] = m.group(1)
            hints["year"] = int(m.group(2))
            trailing = m.group(3).strip()
            if trailing:
                hints["journal"] = trailing

    return CitationQuery(raw=raw, hints=hints)
