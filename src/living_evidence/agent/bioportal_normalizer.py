"""BioPortal-first field normalizer (agent/ layer).

Grounds a facet label in verified BioPortal ontology ids before any LLM call:
look the label up in BioPortal, match the returned (ontology, code) ids against
the curated vocab's existing crosswalk ids, and on overlap assign that local code
deterministically (confidence 1.0). No overlap / empty / CrosswalkUnreachable
falls through to a wrapped fallback FieldNormalizer (single or dual LLM), which
owns match-by-meaning and open-world proposal. Implements the FieldNormalizer
Protocol, so run_normalize is unchanged. Never invents identifiers.
"""
from __future__ import annotations

from typing import Any

from living_evidence.tools.normalize.crosswalk import (
    CrosswalkUnreachable, DEFAULT_ONTOLOGIES)
from living_evidence.tools.normalize.normalizer import FieldNormalizer
from living_evidence.tools.normalize.vocab import Vocab, VocabEntry


def _match_by_crosswalk(ids: dict[str, str], vocab: Vocab) -> VocabEntry | None:
    """First vocab entry sharing at least one non-empty (ontology, code) pair
    with the looked-up ids. None if ids is empty or nothing overlaps."""
    want = {(k, v) for k, v in (ids or {}).items() if v}
    if not want:
        return None
    for entry in vocab.entries.values():
        have = {(k, v) for k, v in entry.crosswalk.items() if v}
        if want & have:
            return entry
    return None


class BioPortalFirstNormalizer:
    def __init__(self, client, fallback: FieldNormalizer, ontologies=DEFAULT_ONTOLOGIES):
        self._client = client
        self._fallback = fallback
        self._ontologies = tuple(ontologies)
        self._cache: dict[str, dict[str, str]] = {}
        self.grounded = 0
        self.backfilled = 0

    def _lookup_cached(self, label: str) -> dict[str, str]:
        if label in self._cache:
            return self._cache[label]
        try:
            raw = self._client.lookup(label, self._ontologies) or {}
            ids = {k: v for k, v in raw.items() if v}      # drop empty values
        except CrosswalkUnreachable:
            ids = {}                                       # fail-open: treat as miss
        self._cache[label] = ids
        return ids

    def normalize(self, label: str, dimension: str, vocab: Vocab) -> dict[str, Any]:
        ids = self._lookup_cached(label)
        entry = _match_by_crosswalk(ids, vocab)
        if entry is not None:
            self._backfill(entry, ids, vocab)
            self.grounded += 1
            return {"code": entry.code, "confidence": 1.0, "proposed_new": None}
        return self._fallback.normalize(label, dimension, vocab)

    def _backfill(self, entry: VocabEntry, ids: dict[str, str], vocab: Vocab) -> None:
        """Fill any verified id missing from the matched entry's crosswalk. Never
        overwrites an existing non-empty curated value with a different one."""
        changed = False
        for ont, code in ids.items():
            cur = entry.crosswalk.get(ont)
            if cur:                       # present (and possibly conflicting) -> keep curated
                continue
            entry.crosswalk[ont] = code
            changed = True
        if changed:
            self.backfilled += 1
            vocab.save()
