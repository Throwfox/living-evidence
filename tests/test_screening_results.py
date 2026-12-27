"""Find & screen: the records and their decisions, a person's changes, and the flow of records."""
import json

import pytest

from living_evidence.tools.digest.gate import FakeGate, GateUnreachable
from living_evidence.tools.find.results import flow, flow_svg, flow_text, screening_results
from living_evidence.tools.pipeline.find_digest import run_find_digest
from living_evidence.tools.review.screening import (
    change_decision, load_screening, record_hand_counts, undo_decision)
from living_evidence.tools.schema.mdio import read_node, write_node
from living_evidence.tools.schema.models import Relevance, Study, VenueType
from living_evidence.tools.sources.records import SourceRecord
from living_evidence.tools.state.io import save_state
from living_evidence.tools.state.ledger import new_state
from tests.test_repeats import claim

VERIFIED = FakeGate({"pmid:2": {"status": "verified", "title": "Paper s_2", "year": 2025}})


def _study(store, sid, folder="studies", *, relevance=None, claims=()):
    write_node(Study(study_id=sid, venue_type=VenueType.peer_reviewed_journal, title=f"Paper {sid}", year=2025,
                     identifiers={"pmid": sid[2:]}, relevance=relevance, claims=list(claims)),
               store / folder / f"{sid}.json")


@pytest.fixture
def store(tmp_path):
    store = tmp_path / "demo"
    for name in ("studies", "claims", "_queue", "_rejected"):
        (store / name).mkdir(parents=True)
    findings = [claim("c_1"), claim("c_1b", value=2, ci=(1, 9)), claim("c_1c")]
    for c in findings:
        write_node(c, store / "claims" / f"{c.claim_id}.json")
    write_node(claim("c_3", study="s_3"), store / "claims" / "c_3.json")
    _study(store, "s_1", claims=[c.claim_id for c in findings], relevance=Relevance(
        relevant=True, confidence=0.82, reason="TIEBREAK(0.82): it fits [A=False B=True]"))
    _study(store, "s_2", "_rejected", relevance=Relevance(relevant=False, confidence=0.99, reason="A(0.99): off topic"))
    _study(store, "s_3", claims=["c_3"], relevance=Relevance(relevant=True, confidence=0.98, reason="A(0.98): fits"))
    _study(store, "s_4", "_queue", relevance=Relevance(relevant=True, confidence=0.9, reason="fits"))
    state = new_state(str(store), now="2026-12-26T00:00:00+00:00", project_name="Demo")
    save_state(state, store)
    return store


def test_the_records_with_their_decisions(store):
    found = screening_results(store)
    rows = {r["study_id"]: r for r in found["records"]}
    assert (rows["s_1"]["decision"], rows["s_2"]["decision"], rows["s_4"]["decision"]) == (
        "included", "excluded", "citation not verified")
    assert rows["s_1"]["tiebreak"] and rows["s_1"]["confidence"] == 0.82 and not rows["s_3"]["tiebreak"]
    assert found["counts"] == {"all": 4, "included": 2, "excluded": 1, "queued": 1, "tiebreak": 1, "manual": 0}
    assert found["searches"] == []


def test_excluding_a_study_sets_its_findings_aside_and_undo_brings_them_back(store):
    from living_evidence.tools.claims.repeats_store import read_record, set_repeats_aside
    set_repeats_aside(store)
    aside = {p.name for p in (store / "repeats").glob("c_*.json")}
    assert len(aside) == 1
    before = {str(p.relative_to(store)): p.read_text() for d in ("claims", "repeats", "studies")
              for p in (store / d).glob("*.json")}
    done = change_decision(store, "s_1", "exclude", note="wrong exposure")
    assert done == {"study_id": "s_1", "decision": "excluded", "findings": 3}
    assert not (store / "studies" / "s_1.json").exists()
    assert [p.stem for p in (store / "claims").glob("*.json")] == ["c_3"]
    assert not list((store / "repeats").glob("c_*.json")) and not read_record(store)["kept"]
    gone = read_node(store / "_rejected" / "s_1.json")
    assert gone.relevance.relevant is False and gone.relevance.screening_method == "manual"
    row = next(r for r in screening_results(store)["records"] if r["study_id"] == "s_1")
    assert row["manual"]["note"] == "wrong exposure" and row["decision"] == "excluded"
    assert row["findings_aside"] == 3
    undo_decision(store, "s_1")
    after = {str(p.relative_to(store)): p.read_text() for d in ("claims", "repeats", "studies")
             for p in (store / d).glob("*.json")}
    assert after == before and load_screening(store) == {} and not (store / "_excluded").exists()


def test_undo_keeps_the_order_of_the_findings_and_counts_them_the_same_way(store):
    path = store / "studies" / "s_1.json"
    study = read_node(path)
    in_paper_order = sorted(study.claims, reverse=True)
    write_node(study.model_copy(update={"claims": in_paper_order}), path)
    (store / "_rejected" / "s_2.json").unlink()
    (store / "_rejected").rmdir()
    out = change_decision(store, "s_1", "exclude")
    back = undo_decision(store, "s_1")
    assert read_node(path).claims == in_paper_order and back["findings"] == out["findings"] == 3
    assert not (store / "_rejected").exists()          # it was not there before


def test_the_reviewers_votes_are_told_in_words():
    from living_evidence.tools.find.results import reasons
    said = reasons("TIEBREAK(0.82): it fits [A=False B=True]")
    assert said[0]["text"] == "it fits (first reviewer: exclude; second reviewer: include)"


def test_including_still_needs_the_citation_check(store):
    assert change_decision(store, "s_2", "include", note="it fits", gate=VERIFIED)["decision"] == "included"
    study = read_node(store / "studies" / "s_2.json")
    assert study.relevance.relevant is True and study.verification.status == "verified"
    undo_decision(store, "s_2")
    assert read_node(store / "_rejected" / "s_2.json").relevance.reason == "A(0.99): off topic"
    assert change_decision(store, "s_2", "include", gate=FakeGate({}))["decision"] == "citation not verified"
    assert (store / "_queue" / "s_2.json").exists() and not (store / "studies" / "s_2.json").exists()


def test_a_citation_check_that_cannot_run_changes_nothing(store):
    class Down:
        def verify(self, identifier):
            raise GateUnreachable("offline")
    for gate in (Down(), None):
        with pytest.raises(ValueError, match="citation"):
            change_decision(store, "s_2", "include", gate=gate)
    assert (store / "_rejected" / "s_2.json").exists() and load_screening(store) == {}


def test_changes_that_make_no_sense_are_refused(store):
    for study, decision in (("s_1", "include"), ("s_2", "exclude"), ("s_9", "exclude"), ("../s_1", "exclude"),
                            ("s_1", "maybe")):
        with pytest.raises(ValueError):
            change_decision(store, study, decision, gate=VERIFIED)
    with pytest.raises(ValueError):
        undo_decision(store, "s_1")


class _Judge:
    last_trace = []

    def __init__(self):
        self.asked = []

    def judge(self, query, scope, title, abstract):
        self.asked.append(title)
        return Relevance(relevant=True, confidence=0.99, reason="fits")


def _search(store, judge, gate=VERIFIED):
    records = [SourceRecord(source="pubmed", venue_type="peer-reviewed-journal", raw_id=n, pmid=n, title=f"Paper s_{n}", year=2025) for n in ("2", "7")]
    return run_find_digest(records, [], gate, store, judge=judge, query="q",
                           retrieval_audit={"source": "pubmed", "query": "q", "records_found": 2, "records": {}})


def _ids(store, folder):
    return {read_node(p).identifiers["pmid"]: p.stem for p in (store / folder).glob("*.json")}


def test_a_changed_decision_survives_a_new_search(tmp_path):
    store, judge = tmp_path / "demo", _Judge()
    gate = FakeGate({f"pmid:{n}": {"status": "verified", "title": f"Paper s_{n}", "year": 2025} for n in "27"})
    _search(store, judge, gate)
    change_decision(store, _ids(store, "studies")["2"], "exclude", note="no")
    judge.asked.clear()
    _search(store, judge, gate)
    assert set(_ids(store, "studies")) == {"7"} and set(_ids(store, "_rejected")) == {"2"}
    assert judge.asked == ["Paper s_7"]                       # no call is paid for a settled record
    undo_decision(store, _ids(store, "_rejected")["2"])
    assert set(_ids(store, "studies")) == {"2", "7"}


def test_a_record_included_by_hand_is_not_screened_out_again(tmp_path):
    class No(_Judge):
        def judge(self, *a):
            super().judge(*a)
            return Relevance(relevant=False, confidence=0.99, reason="off topic")
    store, judge = tmp_path / "demo", No()
    _search(store, judge)
    change_decision(store, _ids(store, "_rejected")["2"], "include", gate=VERIFIED)
    judge.asked.clear()
    _search(store, judge)
    assert set(_ids(store, "studies")) == {"2"} and judge.asked == ["Paper s_7"]


def test_the_flow_uses_counts_entered_by_hand_and_says_so(store):
    record_hand_counts(store, screened=371, included=109, excluded=262)
    found = flow(store)
    boxes = {b["key"]: b for b in found["boxes"]}
    assert (boxes["screened"]["n"], boxes["excluded"]["n"], boxes["included"]["n"]) == (371, 262, 109)
    assert all(boxes[k]["by_hand"] for k in ("screened", "excluded", "included"))
    assert boxes["identified"]["n"] is None and boxes["now"]["n"] == 2 and not boxes["now"]["by_hand"]
    text = flow_text(found)
    assert "Records screened on title and abstract: 371 (entered by hand)" in text
    assert "Search date: not recorded" in text and "Sources: not recorded" in text
    svg = flow_svg(found)
    assert svg.startswith("<svg") and "371" in svg and "entered by hand" in svg
    import xml.etree.ElementTree as ET
    ET.fromstring(svg)


def test_counts_that_do_not_add_up_are_refused(store):
    for bad in ({"screened": 10, "included": 5, "excluded": 4}, {"screened": -1, "included": 0, "excluded": -1}):
        with pytest.raises(ValueError):
            record_hand_counts(store, **bad)
    record_hand_counts(store, screened=9, included=5, excluded=4, search_date="2026-09-01", sources="PubMed <1>")
    record_hand_counts(store, screened=10, included=5, excluded=5)
    assert flow(store)["search_date"] is None
    record_hand_counts(store, clear=True)
    assert not any(b["by_hand"] for b in flow(store)["boxes"])


def test_the_flow_of_a_project_that_ran_its_own_search(tmp_path):
    store = tmp_path / "demo"
    _search(store, _Judge())
    found = flow(store)
    boxes = {b["key"]: b["n"] for b in found["boxes"]}
    assert (boxes["identified"], boxes["screened"], boxes["included"], boxes["queued"]) == (2, 2, 1, 1)
    assert found["sources"] == "PubMed: 2" and found["search_date"]
    search = screening_results(store)["searches"][0]
    assert (search["query"], search["found"], search["after_duplicates"], search["accepted"]) == ("q", 2, 2, 1)


def test_the_flow_names_people_s_changes(store):
    record_hand_counts(store, screened=371, included=109, excluded=262)
    change_decision(store, "s_1", "exclude", note="x")
    boxes = {b["key"]: b for b in flow(store)["boxes"]}
    assert boxes["changed"]["n"] == 1 and "1 excluded by hand" in boxes["changed"]["note"]


def test_notes_travel_with_an_exported_review_file(store, tmp_path):
    from living_evidence.tools.review.reviews_io import import_reviews, reviews_path
    change_decision(store, "s_1", "exclude", note="x")
    record_hand_counts(store, screened=3, included=1, excluded=2)
    other = tmp_path / "other"
    other.mkdir()
    import_reviews(other, reviews_path(store, "demo"), "other")
    saved = json.loads(reviews_path(other, "other").read_text())
    assert saved["screening"]["pmid:1"]["note"] == "x" and saved["hand_counts"]["screened"] == 3
