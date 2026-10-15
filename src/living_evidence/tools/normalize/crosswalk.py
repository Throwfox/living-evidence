"""Crosswalk backfill: fill VocabEntry.crosswalk with VERIFIED external ontology
ids (SNOMED/RxNorm/ATC/MedDRA/ICD) looked up from a real ontology service.

Hard rule: identifiers are NEVER invented. The client returns only ids it read
from the ontology API; an LLM-from-memory crosswalk is forbidden (would fabricate
codes). The real client (agent/bioportal.py) queries the BioPortal REST API; tests
use FakeCrosswalkClient. Per-entry fail-soft: a CrosswalkUnreachable on one label
skips that entry, never aborts the pass.
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import Protocol, runtime_checkable

from living_evidence.tools.normalize.vocab import Vocab

# Default ontologies to crosswalk against (BioPortal acronyms).
DEFAULT_ONTOLOGIES = ("SNOMEDCT", "RXNORM", "ATC", "MEDDRA", "ICD10CM")


class CrosswalkUnreachable(RuntimeError):
    """Raised when the ontology service cannot be reached (per-entry fail-soft)."""


class CrosswalkNotConfigured(CrosswalkUnreachable):
    """Raised when no usable ontology-service credential was configured.

    This is deliberately distinct from a transport outage so observability does
    not count a template placeholder as a failed service call.
    """


@runtime_checkable
class CrosswalkClient(Protocol):
    def lookup(self, term: str, ontologies) -> dict[str, str]:
        """Return {ontology_acronym: verified_code} for the term — ONLY ids read
        from the ontology service. Raise CrosswalkUnreachable on a transport error."""
        ...


class FakeCrosswalkClient:
    """Test client: fixed crosswalk per term, optional raise set."""

    def __init__(self, by_term: Mapping[str, dict] | None = None,
                 raise_on: set[str] | None = None):
        self._by_term = dict(by_term or {})
        self._raise_on = set(raise_on or ())

    def lookup(self, term: str, ontologies) -> dict[str, str]:
        if term in self._raise_on:
            raise CrosswalkUnreachable(f"fake raise on {term!r}")
        hit = self._by_term.get(term, {})
        return {k: v for k, v in hit.items() if k in set(ontologies)}


def crosswalk_vocab(vocab: Vocab, client: CrosswalkClient, ontologies=DEFAULT_ONTOLOGIES,
                    overwrite: bool = False) -> dict:
    """Backfill `crosswalk` on each entry that lacks it (or all, if `overwrite`),
    using verified ids from `client`. Saves the vocab. Returns counts."""
    ontologies = tuple(ontologies)
    entries = filled = skipped = unmapped = 0
    changed = False
    for entry in vocab.entries.values():
        if entry.crosswalk and not overwrite:
            continue
        entries += 1
        try:
            ids = client.lookup(entry.label, ontologies)
        except CrosswalkUnreachable:
            skipped += 1
            continue
        # Keep only non-empty verified ids; never write a guessed/None value.
        ids = {k: v for k, v in (ids or {}).items() if v}
        if ids:
            entry.crosswalk = {**entry.crosswalk, **ids} if overwrite else ids
            filled += 1
            changed = True
        else:
            unmapped += 1
    if changed:
        vocab.save()
    return {"entries": entries, "filled": filled, "unmapped": unmapped, "skipped": skipped}
