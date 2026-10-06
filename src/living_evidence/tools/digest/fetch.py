"""Digest: choose best available text, set provenance, light section split."""
from __future__ import annotations

import re

from living_evidence.tools.schema.models import Provenance, Study

_SECTION_RE = re.compile(r"^\s*(methods|results)\s*$", re.IGNORECASE | re.MULTILINE)


def segment_sections(text: str) -> dict[str, str]:
    """Split text into {methods, results} by simple heading heuristics."""
    if not text:
        return {}
    matches = list(_SECTION_RE.finditer(text))
    sections: dict[str, str] = {}
    for idx, m in enumerate(matches):
        name = m.group(1).lower()
        start = m.end()
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(text)
        sections[name] = text[start:end].strip()
    return sections


def digest(study: Study, abstract: str | None = None,
           full_text: str | None = None) -> tuple[Study, str]:
    """Return (updated study with provenance.fetched, body text for write_md)."""
    if full_text:
        fetched, body = "full-text", full_text
    elif abstract:
        fetched, body = "abstract", abstract
    else:
        fetched, body = None, ""
    provenance = study.provenance or Provenance()
    updated = study.model_copy(update={
        "provenance": provenance.model_copy(update={"fetched": fetched}),
    })
    return updated, body
