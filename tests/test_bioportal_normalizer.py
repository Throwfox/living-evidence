"""Tests for BioPortalFirstNormalizer (Task 1: core crosswalk-match → fallback).

Shared helpers CountingClient, SpyNormalizer, and _vocab_with are defined here
because Task 2 (backfill) reuses them in the same file.
"""
import json

from living_evidence.tools.normalize.crosswalk import FakeCrosswalkClient, CrosswalkUnreachable
from living_evidence.tools.normalize.normalizer import FieldNormalizer, FakeNormalizer
from living_evidence.tools.normalize.vocab import Vocab, VocabEntry
from living_evidence.agent.bioportal_normalizer import BioPortalFirstNormalizer, _match_by_crosswalk


class CountingClient:
    """Wraps FakeCrosswalkClient and counts lookup calls (cache test)."""
    def __init__(self, by_term=None, raise_on=None):
        self._inner = FakeCrosswalkClient(by_term=by_term, raise_on=raise_on)
        self.calls = 0
    def lookup(self, term, ontologies):
        self.calls += 1
        return self._inner.lookup(term, ontologies)


class SpyNormalizer:
    """Fallback that records whether it was called and returns a fixed verdict."""
    def __init__(self, verdict=None):
        self.called = 0
        self._verdict = verdict or {"code": "llm-code", "confidence": 0.7, "proposed_new": None}
    def normalize(self, label, dimension, vocab):
        self.called += 1
        return dict(self._verdict)


def _vocab_with(entries):
    """Build an in-memory Vocab (no disk path needed for match tests)."""
    return Vocab("interventions", path=None, entries={e.code: e for e in entries})


def test_hit_returns_matched_entry_code_without_calling_fallback():
    entry = VocabEntry(code="sema", label="Semaglutide injection",
                       crosswalk={"RXNORM": "1991302"}, status="validated")
    vocab = _vocab_with([entry])
    client = FakeCrosswalkClient(by_term={"semaglutide": {"RXNORM": "1991302"}})
    fb = SpyNormalizer()
    nz = BioPortalFirstNormalizer(client, fb)
    out = nz.normalize("semaglutide", "interventions", vocab)
    assert out == {"code": "sema", "confidence": 1.0, "proposed_new": None}
    assert fb.called == 0
    assert nz.grounded == 1


def test_miss_falls_through_to_fallback():
    vocab = _vocab_with([VocabEntry(code="sema", label="Semaglutide",
                                    crosswalk={"RXNORM": "1991302"})])
    client = FakeCrosswalkClient(by_term={})          # no ids for this label
    fb = SpyNormalizer({"code": "x", "confidence": 0.5, "proposed_new": None})
    nz = BioPortalFirstNormalizer(client, fb)
    out = nz.normalize("liraglutide", "interventions", vocab)
    assert out == {"code": "x", "confidence": 0.5, "proposed_new": None}
    assert fb.called == 1
    assert nz.grounded == 0
    assert nz.no_match == 1 and nz.fallback_used == 1


def test_ids_with_no_overlapping_entry_fall_through():
    vocab = _vocab_with([VocabEntry(code="sema", label="Semaglutide",
                                    crosswalk={"RXNORM": "1991302"})])
    client = FakeCrosswalkClient(by_term={"tirzepatide": {"RXNORM": "2601723"}})
    fb = SpyNormalizer()
    nz = BioPortalFirstNormalizer(client, fb)
    nz.normalize("tirzepatide", "interventions", vocab)
    assert fb.called == 1
    assert nz.grounded == 0
    assert nz.no_overlap == 1


def test_crosswalk_unreachable_is_caught_and_falls_through():
    vocab = _vocab_with([VocabEntry(code="sema", label="Semaglutide",
                                    crosswalk={"RXNORM": "1991302"})])
    client = FakeCrosswalkClient(raise_on={"semaglutide"})
    fb = SpyNormalizer()
    nz = BioPortalFirstNormalizer(client, fb)
    out = nz.normalize("semaglutide", "interventions", vocab)
    assert fb.called == 1                              # not propagated
    assert out["code"] == "llm-code"
    assert nz.unreachable == 1 and nz.no_match == 0


def test_crosswalk_unreachable_is_not_cached():
    vocab = _vocab_with([VocabEntry(code="sema", label="Semaglutide",
                                    crosswalk={"RXNORM": "1991302"})])
    client = CountingClient(raise_on={"semaglutide"})
    nz = BioPortalFirstNormalizer(client, SpyNormalizer())
    nz.normalize("semaglutide", "interventions", vocab)
    nz.normalize("semaglutide", "interventions", vocab)
    assert client.calls == 2
    assert nz.unreachable == 2


def test_lookup_is_cached_per_label():
    vocab = _vocab_with([VocabEntry(code="sema", label="Semaglutide",
                                    crosswalk={"RXNORM": "1991302"})])
    client = CountingClient(by_term={"semaglutide": {"RXNORM": "1991302"}})
    nz = BioPortalFirstNormalizer(client, SpyNormalizer())
    nz.normalize("semaglutide", "interventions", vocab)
    nz.normalize("semaglutide", "interventions", vocab)
    assert client.calls == 1                           # second call served from cache
    assert nz.cache_hits == 1


def test_lookup_cache_is_dimension_specific():
    vocab = _vocab_with([VocabEntry(code="sema", label="Semaglutide",
                                    crosswalk={"RXNORM": "1991302"})])
    client = CountingClient(by_term={"semaglutide": {"RXNORM": "1991302"}})
    nz = BioPortalFirstNormalizer(client, SpyNormalizer())
    nz.normalize("semaglutide", "interventions", vocab)
    nz.normalize("semaglutide", "outcomes", vocab)
    assert client.calls == 2


def test_empty_id_values_are_dropped_before_matching():
    # an entry whose crosswalk value is empty must NOT match an empty looked-up value
    vocab = _vocab_with([VocabEntry(code="sema", label="Semaglutide",
                                    crosswalk={"RXNORM": ""})])
    client = FakeCrosswalkClient(by_term={"semaglutide": {"RXNORM": ""}})
    fb = SpyNormalizer()
    nz = BioPortalFirstNormalizer(client, fb)
    nz.normalize("semaglutide", "interventions", vocab)
    assert fb.called == 1                              # empty ids never ground
    assert nz.grounded == 0


def test_implements_field_normalizer_protocol():
    nz = BioPortalFirstNormalizer(FakeCrosswalkClient(), FakeNormalizer())
    assert isinstance(nz, FieldNormalizer)


def test_match_by_crosswalk_returns_none_on_empty_ids():
    vocab = _vocab_with([VocabEntry(code="sema", label="S", crosswalk={"RXNORM": "1"})])
    assert _match_by_crosswalk({}, vocab) is None


def _disk_vocab(tmp_path, entries):
    """A saveable Vocab backed by a real interventions.json under tmp_path."""
    path = tmp_path / "interventions.json"
    v = Vocab("interventions", path=path, entries={e.code: e for e in entries})
    v.save()
    return v


def test_backfill_fills_missing_id_and_saves(tmp_path):
    entry = VocabEntry(code="sema", label="Semaglutide injection",
                       crosswalk={"RXNORM": "1991302"}, status="validated")
    vocab = _disk_vocab(tmp_path, [entry])
    # BioPortal returns the matching RXNORM id PLUS a new ATC id not yet on the entry
    client = FakeCrosswalkClient(by_term={"semaglutide":
                                          {"RXNORM": "1991302", "ATC": "A10BJ06"}})
    nz = BioPortalFirstNormalizer(client, SpyNormalizer())
    out = nz.normalize("semaglutide", "interventions", vocab)
    assert out["code"] == "sema"
    assert nz.backfilled == 1
    assert vocab.entries["sema"].crosswalk["ATC"] == "A10BJ06"   # filled
    saved = json.loads((tmp_path / "interventions.json").read_text(encoding="utf-8"))
    assert saved[0]["crosswalk"]["ATC"] == "A10BJ06"             # persisted to disk


def test_backfill_does_not_overwrite_curated_conflict(tmp_path):
    entry = VocabEntry(code="sema", label="Semaglutide",
                       crosswalk={"RXNORM": "1991302", "ATC": "CURATED-VAL"})
    vocab = _disk_vocab(tmp_path, [entry])
    client = FakeCrosswalkClient(by_term={"semaglutide":
                                          {"RXNORM": "1991302", "ATC": "DIFFERENT"}})
    nz = BioPortalFirstNormalizer(client, SpyNormalizer())
    nz.normalize("semaglutide", "interventions", vocab)
    assert vocab.entries["sema"].crosswalk["ATC"] == "CURATED-VAL"   # kept, not overwritten
    assert nz.backfilled == 0                                        # nothing changed


def test_match_with_nothing_to_backfill_does_not_save(tmp_path):
    entry = VocabEntry(code="sema", label="Semaglutide", crosswalk={"RXNORM": "1991302"})
    vocab = _disk_vocab(tmp_path, [entry])
    client = FakeCrosswalkClient(by_term={"semaglutide": {"RXNORM": "1991302"}})
    nz = BioPortalFirstNormalizer(client, SpyNormalizer())
    nz.normalize("semaglutide", "interventions", vocab)
    assert nz.backfilled == 0          # the only id already present
    assert nz.grounded == 1
