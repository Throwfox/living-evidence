"""A finding added by hand outlives a new extraction of its study."""
from living_evidence.tools.claims.added import add_finding
from living_evidence.tools.claims.repeats_store import read_record, set_aside_claims, set_repeats_aside
from living_evidence.tools.pipeline.extract_run import run_extract
from living_evidence.tools.schema.mdio import read_node, write_node
from tests.test_completeness_check import add_study

LIVER = "Liver cancer was rarer among users (HR 0.66; 95% CI 0.50-0.88)."
PAPER = ("# Title s_1\n\n## Results\n\nThe risk of colon cancer was lower (HR 0.80; 95% CI 0.70-0.95). " + LIVER + "\n")


class Extractor:
    def __init__(self, *drafts):
        self.drafts = drafts

    def extract(self, body, scope, title, *, study_type=None):
        return [dict(d) for d in self.drafts]


def _draft(outcome, value, ci, quote):
    return {"outcome": {"label": outcome}, "intervention": {"label": "GLP-1 RA"}, "comparator": {"label": "insulin"},
            "population": {"label": "adults"}, "finding": {"effect": "HR", "value": value, "ci": ci, "quote": quote}}


COLON = _draft("colon cancer", 0.8, [0.7, 0.95], "The risk of colon cancer was lower (HR 0.80; 95% CI 0.70-0.95)")


def _extract(store, *drafts):
    return run_extract(store, extractor=Extractor(*drafts), scope="q", study_ids=["s_1"])


def _values(store):
    return {c.outcome.label: c for c in (read_node(p) for p in (store / "claims").glob("c_*.json"))}


def _store(tmp_path):
    store = add_study(tmp_path / "demo", abstract=LIVER, paper=PAPER, claims=False)
    path = store / "studies" / "s_1.json"
    write_node(read_node(path).model_copy(update={"title": "Title s_1"}), path)
    _extract(store, COLON)
    assert set(_values(store)) == {"colon cancer"}
    add_finding(store, "s_1", passage=LIVER, effect="HR", value=0.66, low=0.5, high=0.88, outcome="liver cancer",
                intervention="GLP-1 RA", comparator="insulin", population="adults")
    return store


def test_it_stays_when_the_study_is_extracted_again(tmp_path):
    store = _store(tmp_path)
    before = _values(store)["liver cancer"]
    result = _extract(store, _draft("lung cancer", 0.7, [0.6, 0.8], "HR 0.70"))
    found = _values(store)
    assert set(found) == {"lung cancer", "liver cancer"} and found["liver cancer"] == before
    assert set(read_node(store / "studies" / "s_1.json").claims) == {c.claim_id for c in found.values()}
    assert result["store_integrity_errors"] == 0


def test_the_extracted_finding_is_kept_when_the_extraction_finds_it_after_all(tmp_path):
    store = _store(tmp_path)
    liver = _draft("liver cancer", 0.66, [0.5, 0.88], LIVER)
    for _ in range(2):                          # the second run starts from the one set aside
        _extract(store, COLON, liver)
        found = _values(store)
        assert set(found) == {"colon cancer", "liver cancer"} and found["liver cancer"].added_by_hand is None
        assert [c.added_by_hand.place for c in set_aside_claims(store)] == ["abstract"]
    assert set_repeats_aside(store)["set_aside"] == 0
    # A later reading misses it again: the finding added by hand is back in use.
    _extract(store, COLON)
    assert _values(store)["liver cancer"].added_by_hand is not None and read_record(store)["kept"] == {}
