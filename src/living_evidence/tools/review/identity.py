"""Content-identity keys for binding human-review decisions across re-runs.

Node IDs (study_id/claim_id) are hashes of LLM-authored labels and change when a
re-extract rewords them. Review decisions must instead bind to stable CONTENT
identity: a study by its PMID/DOI, a claim by (study + normalized outcome +
intervention + comparator). Normalization absorbs minor wording/punctuation drift
so a decision re-attaches to the same underlying claim across regenerations.
"""
from __future__ import annotations

import hashlib
import re

from living_evidence.tools.schema.models import Facet

_WS = re.compile(r"\s+")
_PUNCT = re.compile(r"[^a-z0-9 ]+")


def norm(text: str | None) -> str:
    if not text:
        return ""
    t = _PUNCT.sub(" ", text.lower())
    return _WS.sub(" ", t).strip()


def study_content_key(identifiers: dict[str, str]) -> str | None:
    for kind in ("pmid", "doi"):
        if identifiers.get(kind):
            return f"{kind}:{identifiers[kind]}"
    return None


def claim_content_key(study_key: str, outcome: Facet, intervention: Facet,
                      comparator: Facet | None, population: Facet) -> str:
    comp = norm(comparator.label) if comparator else ""
    seed = "|".join([study_key, norm(outcome.label), norm(intervention.label),
                     comp, norm(population.label)])
    return "ck_" + hashlib.sha1(seed.encode()).hexdigest()[:12]
