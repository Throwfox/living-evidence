"""Style dispatcher. Default is NLM."""
from __future__ import annotations

from citation_verify.formatters import nlm, ama, vancouver, apa
from citation_verify.models import CanonicalRecord

_STYLES = {"nlm": nlm, "ama": ama, "vancouver": vancouver, "apa": apa}


def format_citation(record: CanonicalRecord, style: str = "nlm") -> str:
    mod = _STYLES.get(style.lower())
    if mod is None:
        raise ValueError(f"unknown style: {style}; available: {list(_STYLES)}")
    return mod.format(record)
