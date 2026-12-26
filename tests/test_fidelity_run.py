import json
from living_evidence.tools.schema.models import Study, Claim, Facet, Finding, VenueType
from living_evidence.tools.schema.mdio import write_node, read_node
from living_evidence.tools.fidelity.judge import FakeFidelityJudge
from living_evidence.tools.fidelity.run import run_fidelity, rollup_verdict


def _facet(label):
    return Facet(label=label)


def _mkstore(tmp_path):
    (tmp_path / "studies").mkdir()
    (tmp_path / "claims").mkdir()
    return tmp_path


def _study(sid, title="T", body="A"):
    return Study(study_id=sid, venue_type=VenueType.peer_reviewed_journal, title=title,
                 body=body, study_type="primary")


def _claim(cid, sid):
    return Claim(claim_id=cid, study_id=sid, frame="PICO",
                 intervention=_facet("glp1"), outcome=_facet("cancer"),
                 population=_facet("adults"),
                 finding=Finding(effect="HR", value=0.8, ci=[0.7, 0.95]))


def test_rollup_orders_worst_first():
    assert rollup_verdict(["supported", "overclaim"]) == "overclaim"
    assert rollup_verdict(["overclaim", "unsupported"]) == "unsupported"
    assert rollup_verdict(["supported", "caveat_omitted"]) == "caveat_omitted"
    assert rollup_verdict([]) == "unjudged"
    assert rollup_verdict([None, None]) == "unjudged"


def test_study_with_no_claims_is_unjudged_without_calling_judge(tmp_path):
    store = _mkstore(tmp_path)
    write_node(_study("s_1"), store / "studies" / "s_1.json")
    # judge that would raise if called -- proves it is NOT called
    judge = FakeFidelityJudge(raise_=True)
    summary = run_fidelity(store, judge)
    s = read_node(store / "studies" / "s_1.json")
    assert s.headline_fidelity.verdict == "unjudged"
    assert "no full-text claims" in s.headline_fidelity.note
    assert summary["unjudged"] == 1


def test_judge_unreachable_is_failopen_unjudged(tmp_path):
    store = _mkstore(tmp_path)
    write_node(_study("s_1"), store / "studies" / "s_1.json")
    write_node(_claim("c_1", "s_1"), store / "claims" / "c_1.json")
    judge = FakeFidelityJudge(raise_=True)
    summary = run_fidelity(store, judge)
    s = read_node(store / "studies" / "s_1.json")
    assert s.headline_fidelity.verdict == "unjudged"
    assert "unreachable" in s.headline_fidelity.note
    assert summary["unjudged"] == 1


def test_verdict_rollup_and_artifact(tmp_path):
    store = _mkstore(tmp_path)
    write_node(_study("s_1"), store / "studies" / "s_1.json")
    write_node(_claim("c_1", "s_1"), store / "claims" / "c_1.json")
    judge = FakeFidelityJudge(result={"headline_claims": [
        {"text": "reduces cancer", "verdict": "overclaim", "mapped_claim_ids": ["c_1"],
         "rationale": "drops CI"},
        {"text": "in all adults", "verdict": "supported", "mapped_claim_ids": ["c_1"],
         "rationale": "ok"}], "fetched": "full-text"})
    summary = run_fidelity(store, judge)
    s = read_node(store / "studies" / "s_1.json")
    assert s.headline_fidelity.verdict == "overclaim"          # worst of the two
    assert len(s.headline_fidelity.headline_claims) == 2
    assert summary["overclaim"] == 1 and summary["studies"] == 1
    art = json.loads((store / "fidelity" / "map.json").read_text(encoding="utf-8"))
    assert art["studies"][0]["study_id"] == "s_1"
    assert art["counts"]["overclaim"] == 1


def test_dangling_claim_ref_failsoft(tmp_path):
    store = _mkstore(tmp_path)
    write_node(_study("s_1"), store / "studies" / "s_1.json")
    # write a broken claim file that won't load as a node
    (store / "claims" / "c_bad.json").write_text('{"node_type": "claim"', encoding="utf-8")
    judge = FakeFidelityJudge(result={"headline_claims": [], "fetched": "none"})
    summary = run_fidelity(store, judge)   # must not raise
    assert summary["studies"] == 1


def test_every_study_is_counted_with_the_reason_it_was_not_judged(tmp_path):
    store = _mkstore(tmp_path)
    (store / "fulltext").mkdir()
    for sid in ("s_judged", "s_notext", "s_nofindings", "s_silent", "s_nostatement"):
        write_node(_study(sid, title=sid), store / "studies" / f"{sid}.json")
    (store / "studies" / "s_broken.json").write_text('{"node_type": "study"', encoding="utf-8")
    (store / "fulltext" / "s_nofindings.txt").write_text("Full text of the paper.", encoding="utf-8")
    for sid in ("s_judged", "s_silent", "s_nostatement"):
        write_node(_claim(f"c_{sid}", sid), store / "claims" / f"c_{sid}.json")

    class Judge:
        def judge(self, title, abstract, claims):
            if title == "s_silent":
                return None
            if title == "s_nostatement":
                return {"headline_claims": [], "fetched": None}
            return {"headline_claims": [{"text": "x", "verdict": "caveat_omitted"}], "fetched": None}

    summary = run_fidelity(store, Judge())
    assert summary["studies"] == 5 and summary["caveat_omitted"] == 1 and summary["unjudged"] == 4
    assert {k: summary[k] for k in ("no_full_text", "no_findings", "no_answer",
                                    "no_statement", "unreadable")} == {
        "no_full_text": 1, "no_findings": 1, "no_answer": 1, "no_statement": 1, "unreadable": 1}
    # The artifact keeps its verdict counts as they were: older pages list them.
    art = json.loads((store / "fidelity" / "map.json").read_text(encoding="utf-8"))
    assert set(art["counts"]) == {"supported", "overclaim", "unsupported", "caveat_omitted", "unjudged"}
