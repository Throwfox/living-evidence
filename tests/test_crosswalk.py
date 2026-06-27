from living_evidence.tools.normalize.crosswalk import (
    CrosswalkClient, FakeCrosswalkClient, crosswalk_vocab, CrosswalkUnreachable)
from living_evidence.tools.normalize.vocab import Vocab, VocabEntry


def _vocab(tmp_path):
    v = Vocab("interventions", tmp_path / "interventions.json", {
        "semaglutide": VocabEntry(code="semaglutide", label="semaglutide", status="validated"),
        "tirzepatide": VocabEntry(code="tirzepatide", label="tirzepatide", status="validated"),
        "already": VocabEntry(code="already", label="already coded",
                              crosswalk={"RXNORM": "111"}, status="validated"),
    })
    return v


def test_fake_is_client():
    assert isinstance(FakeCrosswalkClient(), CrosswalkClient)


def test_backfill_writes_verified_ids_and_skips_existing(tmp_path):
    v = _vocab(tmp_path)
    client = FakeCrosswalkClient(by_term={
        "semaglutide": {"RXNORM": "1991302", "ATC": "A10BJ06"},
        "tirzepatide": {"RXNORM": "2601723"}})
    res = crosswalk_vocab(v, client, ontologies=("RXNORM", "ATC"))
    assert v.entries["semaglutide"].crosswalk == {"RXNORM": "1991302", "ATC": "A10BJ06"}
    assert v.entries["tirzepatide"].crosswalk == {"RXNORM": "2601723"}
    # "already" had a crosswalk -> skipped (not overwritten)
    assert v.entries["already"].crosswalk == {"RXNORM": "111"}
    assert res["entries"] == 2 and res["filled"] == 2
    # persisted
    assert Vocab.load("interventions", root=tmp_path).entries["semaglutide"].crosswalk["RXNORM"] == "1991302"


def test_unreachable_is_per_entry_failsoft(tmp_path):
    v = _vocab(tmp_path)
    client = FakeCrosswalkClient(by_term={"tirzepatide": {"RXNORM": "2601723"}},
                                 raise_on={"semaglutide"})
    res = crosswalk_vocab(v, client, ontologies=("RXNORM",))
    assert res["skipped"] == 1 and res["filled"] == 1     # one raised, one filled; no crash
    assert v.entries["semaglutide"].crosswalk == {}


def test_no_ids_counts_unmapped_not_filled(tmp_path):
    v = _vocab(tmp_path)
    client = FakeCrosswalkClient(by_term={})              # nothing found
    res = crosswalk_vocab(v, client, ontologies=("RXNORM",))
    assert res["filled"] == 0 and res["unmapped"] == 2
