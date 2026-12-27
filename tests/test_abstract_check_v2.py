"""The abstract check: only results are judged, findings carry their time window and
analysis, and a result no finding backs is looked for in the paper."""
import json

import pytest

from living_evidence.agent.openrouter_fidelity import OpenRouterFidelityJudge
from living_evidence.tools.cost.estimate import estimate_fidelity
from living_evidence.tools.fidelity.judge import FidelityUnreachable
from living_evidence.tools.fidelity.run import METHOD, check_is_current, rollup_verdict, run_fidelity
from living_evidence.tools.schema.mdio import read_node, write_node
from living_evidence.tools.schema.models import Claim, EstimateAttributes, Facet, Finding, Study, VenueType

ABSTRACT = "Fewer cancers were seen. Thyroid cancer was not increased."
PAPER = ("# A study\n\n## Abstract\n\nFewer cancers were seen. Thyroid cancer was not increased.\n\n"
         "## Results\n\nThyroid cancer incidence did not differ between groups in any cohort. "
         "In men the hazard ratio was 0.71 (0.67-0.76). In T2D the 5-year risk was raised only in those "
         "with obesity (Figure 3; Tables S21–S25, Appendix 2). Goitre was seen in 41 of 900 users.\n")


def _store(tmp_path, *studies, paper=PAPER):
    for name in ("studies", "claims", "fulltext"):
        (tmp_path / name).mkdir()
    for sid in studies:
        write_node(Study(study_id=sid, venue_type=VenueType.peer_reviewed_journal, title=f"Title {sid}",
                         body=ABSTRACT, study_type="primary"), tmp_path / "studies" / f"{sid}.json")
        _claim(tmp_path, f"c_{sid}", sid)
        if paper:
            (tmp_path / "fulltext" / f"{sid}.txt").write_text(paper, encoding="utf-8")
    return tmp_path


def _claim(store, cid, sid, value=0.8, **attributes):
    write_node(Claim(claim_id=cid, study_id=sid, frame="PICO", intervention=Facet(label="glp1"),
                     outcome=Facet(label="cancer"), population=Facet(label="adults"),
                     finding=Finding(effect="HR", value=value, ci=[0.7, 0.95]),
                     estimate_attributes=EstimateAttributes(**attributes)),
               store / "claims" / f"{cid}.json")


def _statement(text, verdict=None, **more):
    return {"text": text, "kind": "result", "main": False, "verdict": verdict,
            "mapped_claim_ids": [], "rationale": "r", **more}


class Judge:
    def __init__(self, statements, located=None):
        self.statements, self.located, self.seen, self.asked = statements, located, [], []

    def judge(self, title, abstract, claims):
        self.seen.append((title, claims))
        return {"headline_claims": self.statements}

    def locate(self, statements, paper):
        self.asked.append(statements)
        if isinstance(self.located, Exception):
            raise self.located
        return self.located


def _row(store, sid="s_1"):
    rows = json.loads((store / "fidelity" / "map.json").read_text())["studies"]
    return next(r for r in rows if r["study_id"] == sid)


def test_only_results_are_judged(tmp_path):
    store = _store(tmp_path, "s_1")
    judge = Judge([_statement("Fewer cancers", "supported", main=True),
                   _statement("More research is needed", "unsupported", kind="other"),
                   _statement("1.1 million patients", "unsupported", kind="sample")])
    summary = run_fidelity(store, judge)
    assert summary["supported"] == 1 and summary["unsupported"] == 0 and judge.asked == []
    assert [(h["kind"], h["verdict"], h["main"]) for h in _row(store)["headline_claims"]] == [
        ("result", "supported", True), ("other", None, False), ("sample", None, False)]


def test_an_abstract_with_no_result_is_counted_as_such(tmp_path):
    store = _store(tmp_path, "s_1")
    summary = run_fidelity(store, Judge([_statement("More research is needed", kind="other")]))
    assert summary["unjudged"] == 1 and summary["no_statement"] == 1


def test_a_finding_is_shown_with_its_time_window_analysis_and_population(tmp_path):
    store = _store(tmp_path, "s_1")
    _claim(store, "c_early", "s_1", time_frame="first 6 months", analysis_id="early phase",
           analysis_population="matched cohort")
    judge = Judge([_statement("Fewer cancers", "supported")])
    run_fidelity(store, judge)
    brief = next(c for c in judge.seen[0][1] if c["claim_id"] == "c_early")
    assert (brief["time_frame"], brief["analysis"], brief["analysis_population"]) == (
        "first 6 months", "early phase", "matched cohort")

    sent = []

    def post(_url, _headers, body):
        sent.append(json.loads(body)["messages"][1]["content"])
        return json.dumps({"choices": [{"message": {"content": '{"headline_claims": []}'}}]}).encode()

    OpenRouterFidelityJudge("k", "m", post=post).judge("t", "a", [brief])
    assert "time=first 6 months" in sent[0] and "analysis=early phase" in sent[0]
    assert "in=matched cohort" in sent[0]


@pytest.mark.parametrize("reported, quote, verdict", [
    ("numbers", "In men the hazard ratio was 0.71 (0.67-0.76).", "not_extracted"),
    ("words", "Thyroid cancer incidence did not differ between groups in any cohort.", "words_only"),
    ("absent", None, "not_in_paper"),
    ("numbers", "In men the hazard ratio was 0.55.", "unsupported"),              # not in the paper
    ("words", "Thyroid cancer was not increased.", "unsupported"),               # the abstract again
    # The passage decides: one without a number shows the result in words only.
    ("numbers", "Thyroid cancer incidence did not differ between groups in any cohort.", "words_only"),
    ("numbers", "In T2D the 5-year risk was raised only in those with obesity (Figure 3; Tables S21–S25, "
                "Appendix 2).", "words_only"),
    ("numbers", "Goitre was seen in 41 of 900 users.", "not_extracted"),
])
def test_a_result_no_finding_backs_is_looked_for_in_the_paper(tmp_path, reported, quote, verdict):
    store = _store(tmp_path, "s_1")
    judge = Judge([_statement("Fewer cancers", "supported"),
                   _statement("Thyroid cancer was not increased", "unsupported", main=True)],
                  located=[{"n": 1, "reported": reported, "quote": quote, "rationale": "why"}])
    summary = run_fidelity(store, judge)
    assert judge.asked == [["Thyroid cancer was not increased"]]
    statement = _row(store)["headline_claims"][1]
    assert statement["verdict"] == verdict and summary[verdict] == 1
    assert statement["paper_quote"] == (quote if verdict in ("not_extracted", "words_only") else None)
    assert statement["paper_note"]
    assert read_node(store / "studies" / "s_1.json").headline_fidelity.headline_claims[1].verdict == verdict


@pytest.mark.parametrize("located", [None, FidelityUnreachable("down"), []])
def test_a_failed_lookup_leaves_the_statement_unsupported_and_says_so(tmp_path, located):
    store = _store(tmp_path, "s_1")
    summary = run_fidelity(store, Judge([_statement("x", "unsupported")], located=located))
    assert summary["unsupported"] == 1 and "Not settled" in _row(store)["headline_claims"][0]["paper_note"]


def test_without_full_text_nothing_is_looked_up(tmp_path):
    store = _store(tmp_path, "s_1", paper=None)
    judge = Judge([_statement("x", "unsupported")])
    assert run_fidelity(store, judge)["unsupported"] == 1 and judge.asked == []


def test_a_judge_without_kinds_or_lookup_still_works(tmp_path):
    store = _store(tmp_path, "s_1")

    class Old:
        def judge(self, title, abstract, claims):
            return {"headline_claims": [{"text": "x", "verdict": "unsupported"}], "fetched": "abstract"}

    assert run_fidelity(store, Old())["unsupported"] == 1
    assert _row(store)["fetched"] != "abstract"      # where the findings came from is a fact, not a guess


def test_rollup_order():
    assert rollup_verdict(["words_only", "not_extracted"]) == "not_extracted"
    assert rollup_verdict(["overclaim", "not_in_paper", "unsupported"]) == "not_in_paper"
    assert rollup_verdict(["caveat_omitted", "words_only"]) == "words_only"


# --- one study again --------------------------------------------------------------

def test_one_study_is_checked_again_and_the_others_are_kept(tmp_path):
    store = _store(tmp_path, "s_1", "s_2", "s_3")
    run_fidelity(store, Judge([_statement("x", "supported")]), now="2026-12-26T00:00:00+00:00")
    judge = Judge([_statement("x", "overclaim")])
    summary = run_fidelity(store, judge, now="2026-12-27T00:00:00+00:00", study_ids=["s_2"])
    assert [title for title, _ in judge.seen] == ["Title s_2"]
    assert summary["studies"] == 3 and summary["supported"] == 2 and summary["overclaim"] == 1
    assert summary["rechecked"] == ["s_2"]
    assert (_row(store, "s_1")["checked_at"][:10], _row(store, "s_2")["checked_at"][:10]) == (
        "2026-12-26", "2026-12-27")
    with pytest.raises(ValueError, match="s_9"):
        run_fidelity(store, judge, study_ids=["s_9"])


def test_a_check_is_current_until_the_findings_change(tmp_path):
    store = _store(tmp_path, "s_1")
    run_fidelity(store, Judge([_statement("x", "supported")]))
    study = read_node(store / "studies" / "s_1.json")
    claims = [read_node(p) for p in (store / "claims").glob("*.json")]
    row = _row(store)
    assert row["method"] == METHOD and check_is_current(row, study, claims)
    _claim(store, "c_new", "s_1", value=0.5)
    claims = [read_node(p) for p in (store / "claims").glob("*.json")]
    assert not check_is_current(row, study, claims)
    # A check made before fingerprints were kept gives no evidence of a change.
    assert check_is_current({"study_id": "s_1", "verdict": "supported"}, study, claims)


def test_the_command_checks_one_study(tmp_path, capsys, monkeypatch):
    from living_evidence.agent import openrouter_fidelity
    from living_evidence.tools.schema.cli import main
    (tmp_path / "s").mkdir()
    store = _store(tmp_path / "s", "s_1", "s_2")
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"openrouter_api_key": "k"}))
    monkeypatch.setattr(openrouter_fidelity.OpenRouterFidelityJudge, "judge",
                        lambda self, *a: {"headline_claims": [_statement("x", "supported")]})
    base = ["abstract-check", "--store", str(store), "--config", str(config)]
    assert main([*base, "--study-id", "s_1", "--dry-run"]) == 0
    planned = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert planned["studies"] == 1 and planned["expected"] > 0
    assert main([*base, "--study-id", "s_1", "--quiet"]) == 0
    assert json.loads(capsys.readouterr().out.strip().splitlines()[-1])["rechecked"] == ["s_1"]
    assert main([*base, "--study-id", "nope", "--dry-run"]) == 1


def test_a_study_whose_findings_changed_waits_for_a_new_check(tmp_path):
    from living_evidence.tools.state.ledger import new_state
    from living_evidence.tools.state.step_status import _waiting_work
    store = _store(tmp_path, "s_1", "s_2")
    state = new_state(str(store), now="2026-12-26T00:00:00+00:00")
    run_fidelity(store, Judge([_statement("x", "supported")]))
    assert _waiting_work(store, state)["unchecked_studies"] == 0
    _claim(store, "c_new", "s_1", value=0.5)
    assert _waiting_work(store, state)["unchecked_studies"] == 1


# --- the model calls and their price ------------------------------------------------

def test_the_lookup_sends_the_paper_and_reads_the_answer():
    sent = []

    def post(_url, _headers, body):
        sent.append(json.loads(body)["messages"][1]["content"])
        return json.dumps({"choices": [{"message": {"content": json.dumps(
            {"statements": [{"n": 1, "reported": "words", "quote": "q", "rationale": "r"}]})}}]}).encode()

    judge = OpenRouterFidelityJudge("k", "m", post=post)
    assert judge.locate(["No thyroid cancer"], PAPER)[0]["reported"] == "words"
    assert "1. No thyroid cancer" in sent[0] and "In men the hazard ratio was 0.71" in sent[0]
    assert OpenRouterFidelityJudge("k", "m", post=lambda *a: b"nonsense").locate(["x"], "p") is None


def test_the_estimate_follows_what_is_sent():
    prices = {"m": (3.0, 15.0)}
    small = estimate_fidelity(2, "m", prices, prompt_chars=20_000, paper_chars=90_000)
    more_findings = estimate_fidelity(2, "m", prices, prompt_chars=40_000, paper_chars=90_000)
    longer_papers = estimate_fidelity(2, "m", prices, prompt_chars=20_000, paper_chars=180_000)
    assert small["expected"] < more_findings["expected"] and small["expected"] < longer_papers["expected"]
    assert small["high"] > small["expected"] and small["calls"] >= 2
