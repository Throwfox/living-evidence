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
    CrosswalkNotConfigured, CrosswalkUnreachable, DEFAULT_ONTOLOGIES)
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
    prompt_version = "bioportal-first-v2"

    def __init__(self, client, fallback: FieldNormalizer, ontologies=DEFAULT_ONTOLOGIES):
        self._client = client
        self._fallback = fallback
        self._ontologies = tuple(ontologies)
        # Successful/empty lookups are stable enough to cache per dimension.
        # Service failures are deliberately not cached.
        self._cache: dict[tuple[str, str], tuple[str, dict[str, str]]] = {}
        self.grounded = 0
        self.backfilled = 0
        self.backfill_candidates = 0
        self.no_match = 0
        self.no_overlap = 0
        self.unreachable = 0
        self.not_configured = 0
        self.fallback_used = 0
        self.cache_hits = 0
        self.lookup_audit: list[dict[str, Any]] = []

    def _lookup_cached(self, label: str, dimension: str) -> tuple[str, dict[str, str]]:
        key = (dimension, label.casefold().strip())
        if key in self._cache:
            self.cache_hits += 1
            return self._cache[key]
        try:
            raw = self._client.lookup(label, self._ontologies) or {}
            ids = {k: v for k, v in raw.items() if v}      # drop empty values
        except CrosswalkNotConfigured:
            self.not_configured += 1
            return "not_configured", {}
        except CrosswalkUnreachable:
            self.unreachable += 1
            return "unreachable", {}
        disposition = "found" if ids else "no_match"
        result = (disposition, ids)
        self._cache[key] = result
        return result

    def normalize(self, label: str, dimension: str, vocab: Vocab) -> dict[str, Any]:
        cache_hits_before = self.cache_hits
        disposition, ids = self._lookup_cached(label, dimension)
        audit = {
            "label": label, "dimension": dimension,
            "service_disposition": disposition,
            "verified_ids": ids,
            "cache_hit": self.cache_hits > cache_hits_before,
        }
        if disposition == "found":
            entry = _match_by_crosswalk(ids, vocab)
            if entry is not None:
                candidates = self._backfill(entry, ids, vocab)
                self.grounded += 1
                audit.update({"final_disposition": "grounded",
                              "matched_code": entry.code, "fallback_used": False,
                              "crosswalk_backfill_candidates": candidates})
                self.lookup_audit.append(audit)
                return {"code": entry.code, "confidence": 1.0, "proposed_new": None}
            self.no_overlap += 1
            audit["final_disposition"] = "found_no_overlap"
        elif disposition == "no_match":
            self.no_match += 1
            audit["final_disposition"] = "valid_no_match"
        elif disposition == "unreachable":
            audit["final_disposition"] = "service_unreachable"
        else:
            audit["final_disposition"] = "service_not_configured"
        self.fallback_used += 1
        try:
            fallback = self._fallback.normalize(label, dimension, vocab)
        except Exception as exc:
            audit.update({"fallback_used": True, "fallback_error": type(exc).__name__})
            self.lookup_audit.append(audit)
            raise
        audit.update({"fallback_used": True, "fallback_output": fallback})
        self.lookup_audit.append(audit)
        return fallback

    def _backfill(self, entry: VocabEntry, ids: dict[str, str], vocab: Vocab) -> dict[str, str]:
        """Fill any verified id missing from the matched entry's crosswalk. Never
        overwrites an existing non-empty curated value with a different one."""
        candidates: dict[str, str] = {}
        for ont, code in ids.items():
            cur = entry.crosswalk.get(ont)
            if cur:                       # present (and possibly conflicting) -> keep curated
                continue
            candidates[ont] = code
        if not candidates:
            return {}
        self.backfill_candidates += 1
        # Normalize receives a read-only snapshot.  Candidate identifiers remain
        # in the run audit and must pass the explicit vocabulary review gate.
        if vocab.read_only:
            return candidates
        for ont, code in candidates.items():
            entry.crosswalk[ont] = code
        if candidates:
            self.backfilled += 1
            vocab.save()
        return candidates
