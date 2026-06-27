"""AMA-style citation formatter.

AMA format is structurally identical to NLM for plain-text output.
The only AMA-specific difference (italic journal name) is a display-layer
concern handled downstream by the renderer, not here.
"""
from __future__ import annotations

from citation_verify.models import CanonicalRecord
from citation_verify.formatters import nlm


def format(rec: CanonicalRecord) -> str:
    return nlm.format(rec)
