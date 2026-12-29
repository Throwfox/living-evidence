"""The completeness check: every ratio or difference a title and abstract print is compared
with the study's findings. Code settles what it can; a model is asked only about the rest."""
import json

import pytest

from living_evidence.tools.fidelity.judge import FakeFidelityJudge, FidelityUnreachable
from living_evidence.tools.fidelity.run import (
    METHOD, abstract_matches, check_is_current, load_rows, run_fidelity, studies_to_check)
from living_evidence.tools.schema.mdio import read_node, write_node
from living_evidence.tools.schema.models import (
    Claim, EstimateAttributes, Facet, Finding, Provenance, Study, VenueType)

ABSTRACT = ("Two drugs were compared. The risk of colon cancer was lower (HR 0.80; 95% CI 0.70-0.95). "
            "The rate was 7.5 per 1000 person-years. Use was associated with a lower risk of liver cancer.")


def add_study(store, sid="s_1", abstract=ABSTRACT, pmid=None, paper="# T\n\n## Results\n\nText.\n", claims=True):
    for name in ("studies", "claims", "fulltext"):
        (store / name).mkdir(parents=True, exist_ok=True)
    write_node(Study(study_id=sid, venue_type=VenueType.peer_reviewed_journal, title=f"Title {sid}", year=2024,
                     identifiers={"pmid": pmid or sid[2:]}, body=abstract, study_type="primary"),
               store / "studies" / f"{sid}.json")
    if claims:
        add_claim(store, f"c_{sid}", sid)
    if paper:
        (store / "fulltext" / f"{sid}.txt").write_text(paper, encoding="utf-8")
    return store


def add_claim(store, cid, sid="s_1", value=0.8, ci=(0.7, 0.95), outcome="colon cancer", folder="claims", effect="HR"):
    (store / folder).mkdir(exist_ok=True)
    write_node(Claim(claim_id=cid, study_id=sid, frame="PICO", intervention=Facet(label="GLP-1 RA"),
                     comparator=Facet(label="insulin"), outcome=Facet(label=outcome), population=Facet(label="adults"),
                     finding=Finding(effect=effect, value=value, ci=list(ci) if ci else None, quote=f"HR {value}"),
                     estimate_attributes=EstimateAttributes(time_frame="5 years", analysis_id="lagged")),
               store / folder / f"{cid}.json")


def needs_a_model(store, sid="s_1"):
    """Give a study an abstract with a number code cannot settle: no finding has it."""
    path = store / "studies" / f"{sid}.json"
    write_node(read_node(path).model_copy(update={"body": "The risk of liver cancer was lower (HR 0.66; 95% CI 0.50-0.88)."}), path)


class Judge:
    """Answers with what it is given and remembers what it was asked."""
    def __init__(self, *answers):
        self.answers, self.asked = answers, []

    def settle(self, title, abstract, numbers, claims):
        self.asked.append((title, [n["value"] for n in numbers], [c["claim_id"] for c in claims]))
        if self.answers and isinstance(self.answers[0], Exception):
            raise self.answers[0]
        return [{"n": n["n"], **a} for n, a in zip(numbers, self.answers)] if self.answers else None


class Unused:
    def settle(self, *args):
        raise AssertionError("no model call is needed here")


def _numbers(store, sid="s_1"):
    row = next(r for r in load_rows(store) if r["study_id"] == sid)
    return [(n["value"], n["status"], n["claim_ids"], n["how"]) for n in row["numbers"]]


# --- what code settles alone --------------------------------------------------------

def test_a_number_with_its_finding_needs_no_model(tmp_path):
    summary = run_fidelity(add_study(tmp_path), Unused())
    assert _numbers(tmp_path) == [("0.80", "matched", ["c_s_1"], "rule"), ("7.5", "one_group", [], "rule")]
    assert {k: summary[k] for k in ("studies", "checked", "numbers", "matched", "missing", "different", "one_group",
                                    "words_only", "asked")} == {
        "studies": 1, "checked": 1, "numbers": 1, "matched": 1, "missing": 0, "different": 0, "one_group": 1,
        "words_only": 1, "asked": 0}


def test_a_finding_set_aside_as_a_repeat_counts(tmp_path):
    add_study(tmp_path, claims=False)
    add_claim(tmp_path, "c_1", value=0.5, ci=(0.4, 0.6))
    add_claim(tmp_path, "c_2", folder="repeats")
    run_fidelity(tmp_path, Unused())
    assert _numbers(tmp_path)[0][1:3] == ("matched", ["c_2"])


def test_a_finding_whose_interval_differs_in_one_bound_is_a_different_value(tmp_path):
    add_study(tmp_path, claims=False)
    add_claim(tmp_path, "c_1", ci=(0.7, 0.98))
    run_fidelity(tmp_path, Unused())
    assert _numbers(tmp_path)[0] == ("0.80", "different", ["c_1"], "rule")


def test_a_percentage_matches_the_proportion_stored(tmp_path):
    add_study(tmp_path, abstract="The risk difference was 0.2% (95% CI 0.1-0.3%).", claims=False)
    add_claim(tmp_path, "c_1", value=0.002, ci=(0.001, 0.003), effect="Risk difference")
    run_fidelity(tmp_path, Unused())
    assert _numbers(tmp_path)[0][1] == "matched"


def test_a_study_read_in_full_without_findings_misses_every_number(tmp_path):
    add_study(tmp_path, claims=False)
    path = tmp_path / "studies" / "s_1.json"
    study = read_node(path)
    write_node(study.model_copy(update={"extraction_coverage": {"coverage_status": "complete"},
                                        "extracted_schema_version": 1,
                                        "provenance": Provenance(fetched="full-text")}), path)
    assert studies_to_check(tmp_path) == ["s_1"]
    summary = run_fidelity(tmp_path, Unused())
    assert _numbers(tmp_path)[0][1] == "missing" and summary["checked"] == 1


def test_studies_without_full_text_or_not_extracted_yet_are_not_checked(tmp_path):
    add_study(tmp_path, "s_1")
    add_study(tmp_path, "s_2", paper=None, claims=False)
    add_study(tmp_path, "s_3", claims=False)                              # full text, waits for Extract
    add_study(tmp_path, "s_4", abstract="Use was associated with a lower risk.")
    add_study(tmp_path, "s_5", abstract=None)
    summary = run_fidelity(tmp_path, Unused())
    assert {r["study_id"]: r["reason"] for r in load_rows(tmp_path)} == {
        "s_1": None, "s_2": "no_full_text", "s_3": "to_extract", "s_4": "no_number", "s_5": "no_abstract"}
    assert summary["studies"] == 5 and summary["checked"] == 3 and summary["no_full_text"] == 1
    assert studies_to_check(tmp_path) == []


# --- what a model settles -----------------------------------------------------------

ALONE = "The risk of colon cancer was lower (HR 0.80, P = .01)."


@pytest.mark.parametrize("answer, status, ids", [
    ({"is": "result", "claim_ids": ["c_s_1"], "note": "why"}, "matched", ["c_s_1"]),
    ({"is": "result", "claim_ids": ["c_other"], "note": "why"}, "different", ["c_other"]),
    ({"is": "result", "claim_ids": [], "note": "why"}, "missing", []),
    ({"is": "result", "claim_ids": ["c_made_up"], "note": "why"}, "missing", []),
    ({"is": "one_group", "claim_ids": [], "note": "why"}, "one_group", []),
    ({"is": "other", "claim_ids": [], "note": "why"}, "not_a_result", []),
])
def test_a_number_without_its_interval_is_asked_about(tmp_path, answer, status, ids):
    add_study(tmp_path, abstract=ALONE)
    add_claim(tmp_path, "c_other", value=0.5, ci=(0.4, 0.6), outcome="liver cancer")
    judge = Judge(answer)
    summary = run_fidelity(tmp_path, judge)
    assert judge.asked == [("Title s_1", ["0.80"], ["c_other", "c_s_1"])] and summary["asked"] == 1
    assert _numbers(tmp_path) == [("0.80", status, ids, "model")]
    assert load_rows(tmp_path)[0]["numbers"][0]["note"] == "why"


def test_only_numbers_code_cannot_settle_are_sent(tmp_path):
    add_study(tmp_path, abstract=ABSTRACT + " Liver cancer was rarer (HR 0.66; 95% CI 0.50-0.88).")
    judge = Judge({"is": "result", "claim_ids": [], "note": "Liver cancer was not extracted."})
    summary = run_fidelity(tmp_path, judge)
    assert judge.asked[0][1] == ["0.66"] and (summary["matched"], summary["missing"]) == (1, 1)


@pytest.mark.parametrize("judge", [Judge(FidelityUnreachable("down")), FakeFidelityJudge()])
def test_without_an_answer_the_rule_stands_and_the_study_says_so(tmp_path, judge):
    add_study(tmp_path, abstract=ALONE + " Liver cancer was rarer (HR 0.66; 95% CI 0.50-0.88).")
    summary = run_fidelity(tmp_path, judge)
    assert _numbers(tmp_path) == [("0.80", "matched", ["c_s_1"], "not settled"), ("0.66", "missing", [], "not settled")]
    assert load_rows(tmp_path)[0]["reason"] == "no_answer" and summary["no_answer"] == 1
    # The next run asks again, and only there.
    again = Judge({"is": "result", "claim_ids": ["c_s_1"]}, {"is": "result", "claim_ids": []})
    assert run_fidelity(tmp_path, again)["no_answer"] == 0 and len(again.asked) == 1


def test_an_answer_is_kept_until_the_findings_change(tmp_path):
    add_study(tmp_path, abstract=ALONE + " Liver cancer was rarer (HR 0.66; 95% CI 0.50-0.88).")
    first = Judge({"is": "result", "claim_ids": ["c_s_1"]}, {"is": "result", "claim_ids": []})
    run_fidelity(tmp_path, first)
    assert run_fidelity(tmp_path, Unused())["missing"] == 1             # nothing new to ask
    add_claim(tmp_path, "c_new", value=0.7, ci=(0.5, 0.9), outcome="liver cancer")
    later = Judge({"is": "result", "claim_ids": ["c_new"]})
    assert run_fidelity(tmp_path, later)["different"] == 1 and later.asked[0][1] == ["0.66"]
    # Checking one study again asks about all of it.
    whole = Judge({"is": "other"}, {"is": "other"})
    run_fidelity(tmp_path, whole, study_ids=["s_1"])
    assert whole.asked[0][1] == ["0.80", "0.66"]


# --- one study again, and when a check is current -----------------------------------

def test_one_study_is_checked_again_and_the_others_are_kept(tmp_path):
    for sid in ("s_1", "s_2", "s_3"):
        add_study(tmp_path, sid, abstract=ALONE)
    ok = {"is": "result", "claim_ids": ["c_s_1", "c_s_2", "c_s_3"]}
    run_fidelity(tmp_path, Judge(ok), now="2026-12-26T00:00:00+00:00")
    judge = Judge({"is": "result", "claim_ids": []})
    summary = run_fidelity(tmp_path, judge, now="2026-12-27T00:00:00+00:00", study_ids=["s_2"])
    assert [title for title, *_ in judge.asked] == ["Title s_2"]
    assert summary["studies"] == 3 and (summary["matched"], summary["missing"]) == (2, 1)
    assert summary["rechecked"] == ["s_2"]
    assert {r["study_id"]: r["checked_at"][:10] for r in load_rows(tmp_path)} == {
        "s_1": "2026-12-26", "s_2": "2026-12-27", "s_3": "2026-12-26"}
    with pytest.raises(ValueError, match="s_9"):
        run_fidelity(tmp_path, judge, study_ids=["s_9"])


def test_a_check_is_current_until_the_findings_change(tmp_path):
    add_study(tmp_path)
    run_fidelity(tmp_path, Unused())
    study, row = read_node(tmp_path / "studies" / "s_1.json"), load_rows(tmp_path)[0]
    claims = [read_node(p) for p in (tmp_path / "claims").glob("*.json")]
    assert row["method"] == METHOD and check_is_current(row, study, claims)
    add_claim(tmp_path, "c_new", value=0.5)
    claims = [read_node(p) for p in (tmp_path / "claims").glob("*.json")]
    assert not check_is_current(row, study, claims) and studies_to_check(tmp_path) == ["s_1"]
    # A check made before fingerprints were kept gives no evidence of a change.
    assert check_is_current({"study_id": "s_1"}, study, claims)


def test_the_step_does_not_write_into_the_study_files(tmp_path):
    add_study(tmp_path)
    before = (tmp_path / "studies" / "s_1.json").read_bytes()
    run_fidelity(tmp_path, Unused())
    assert (tmp_path / "studies" / "s_1.json").read_bytes() == before


def test_an_unreadable_study_file_is_counted_and_skipped(tmp_path):
    add_study(tmp_path)
    (tmp_path / "studies" / "s_bad.json").write_text("{", encoding="utf-8")
    assert run_fidelity(tmp_path, Unused())["unreadable"] == 1


# --- the match per finding, which the dashboard reads --------------------------------

def _matches(store):
    from living_evidence.tools.claims.repeats_store import set_aside_claims
    from living_evidence.tools.fidelity.run import claims_by_study
    studies = {p.stem: read_node(p) for p in (store / "studies").glob("s_*.json")}
    return {cid: (m["status"], m["value"]) for cid, m in abstract_matches(store, studies, claims_by_study(store)).items()}


def test_the_match_is_stored_per_finding(tmp_path):
    add_study(tmp_path)
    add_claim(tmp_path, "c_2", value=0.5, ci=(0.4, 0.6), outcome="liver cancer")
    run_fidelity(tmp_path, Unused())
    saved = json.loads((tmp_path / "fidelity" / "matches.json").read_text())["studies"]["s_1"]["findings"]
    assert set(saved) == {"c_s_1"} and saved["c_s_1"]["status"] == "same"
    assert saved["c_s_1"]["text"] == "The risk of colon cancer was lower (HR 0.80; 95% CI 0.70-0.95)."
    assert _matches(tmp_path) == {"c_s_1": ("same", "0.80")}


def test_a_number_with_its_own_finding_makes_no_other_finding_different(tmp_path):
    """Two results of one outcome: each number belongs to the finding that says it."""
    add_study(tmp_path, abstract="Risk was lower for one marker (HR 0.87; 95% CI 0.62-1.21, P = .4).", claims=False)
    add_claim(tmp_path, "c_own", value=0.87, ci=(0.62, 1.21))
    add_claim(tmp_path, "c_other", value=0.91, ci=(0.65, 1.27))
    (tmp_path / "fidelity").mkdir()
    (tmp_path / "fidelity" / "map.json").write_text(json.dumps({"studies": [{
        "study_id": "s_1", "verdict": "supported", "headline_claims": [{
            "text": "HR 0.87 for one marker", "kind": "result", "verdict": "supported",
            "mapped_claim_ids": ["c_other"]}]}]}), encoding="utf-8")
    assert _matches(tmp_path) == {"c_own": ("same", "0.87")}              # an older check, read again
    run_fidelity(tmp_path, Unused())
    assert _matches(tmp_path) == {"c_own": ("same", "0.87")}


def test_a_repeat_passes_its_match_to_the_finding_that_was_kept(tmp_path):
    from living_evidence.tools.claims.repeats_store import set_repeats_aside
    add_study(tmp_path, abstract="The risk was lower (HR 0.8; 95% CI 0.7-1.0).", claims=False)
    add_claim(tmp_path, "c_exact", value=0.803, ci=(0.702, 0.951))
    add_claim(tmp_path, "c_short", value=0.8, ci=(0.7, 0.95))
    set_repeats_aside(tmp_path)
    run_fidelity(tmp_path, Unused())
    assert _matches(tmp_path) == {"c_exact": ("same", "0.8")}


def test_matches_of_changed_findings_are_worked_out_again(tmp_path):
    add_study(tmp_path)
    run_fidelity(tmp_path, Unused())
    (tmp_path / "claims" / "c_s_1.json").unlink()
    add_claim(tmp_path, "c_again")
    assert _matches(tmp_path) == {"c_again": ("same", "0.80")}


# --- results of the check as it was before -------------------------------------------

def _older(store, *statements, sid="s_1"):
    (store / "fidelity").mkdir(exist_ok=True)
    (store / "fidelity" / "map.json").write_text(json.dumps({"counts": {"supported": 1}, "studies": [
        {"study_id": sid, "title": "T", "verdict": "overclaim", "reason": None, "method": "abstract-check-v2",
         "headline_claims": list(statements)}]}), encoding="utf-8")


def test_an_older_check_is_read_without_running_anything(tmp_path):
    from living_evidence.tools.fidelity.run import checked_numbers
    add_study(tmp_path, abstract=ALONE + " Liver cancer was rarer (HR 0.66; 95% CI 0.50-0.88).")
    _older(tmp_path, {"text": "Colon cancer was lower (HR 0.80)", "kind": "result", "verdict": "overclaim",
                      "mapped_claim_ids": ["c_s_1", "gone"]})
    study = read_node(tmp_path / "studies" / "s_1.json")
    claims = [read_node(p) for p in (tmp_path / "claims").glob("*.json")]
    found = checked_numbers(load_rows(tmp_path)[0], study, claims)
    assert [(n["value"], n["status"], n["how"]) for n in found] == [
        ("0.80", "matched", "earlier check"), ("0.66", "missing", "not settled")]
    # A run asks only about what that check cannot answer.
    judge = Judge({"is": "result", "claim_ids": []})
    run_fidelity(tmp_path, judge)
    assert judge.asked[0][1] == ["0.66"]


# --- the command, the estimate and the step's status ---------------------------------

def test_the_command_asks_only_what_it_must(tmp_path, capsys, monkeypatch):
    from living_evidence.agent import openrouter_fidelity
    from living_evidence.tools.schema.cli import main
    store = tmp_path / "s"
    add_study(store, "s_1")
    add_study(store, "s_2", abstract=ALONE)
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"openrouter_api_key": "k"}))
    monkeypatch.setattr(openrouter_fidelity.OpenRouterFidelityJudge, "settle",
                        lambda self, t, a, numbers, c: [{"n": n["n"], "is": "result", "claim_ids": ["c_s_2"]} for n in numbers])
    out = lambda: json.loads(capsys.readouterr().out.strip().splitlines()[-1])        # noqa: E731
    for command in ("completeness-check", "abstract-check", "fidelity"):
        assert main([command, "--store", str(store), "--config", str(config), "--dry-run"]) == 0
        planned = out()
        assert planned["studies"] == 2 and planned["asked"] == planned["calls"] == 1 and planned["expected"] > 0
    base = ["completeness-check", "--store", str(store), "--config", str(config)]
    assert main([*base, "--study-id", "s_1", "--dry-run"]) == 0 and out()["expected"] == 0
    assert main([*base, "--study-id", "s_2", "--quiet"]) == 0 and out()["rechecked"] == ["s_2"]
    assert main([*base, "--study-id", "nope", "--dry-run"]) == 1


def test_the_step_needs_no_key_when_code_settles_everything(tmp_path):
    from living_evidence.tools.schema.steps import StepError, fidelity_step
    from living_evidence.tools.state.io import load_state, save_state
    from living_evidence.tools.state.ledger import new_state
    add_study(tmp_path)
    save_state(new_state(str(tmp_path), now="2026-12-29T00:00:00+00:00"), tmp_path)
    assert fidelity_step(tmp_path, {}, on_progress=lambda e: None)["matched"] == 1
    assert load_state(tmp_path).phases["fidelity"].counts["matched"] == 1
    add_study(tmp_path, "s_2", abstract=ALONE)
    with pytest.raises(StepError):
        fidelity_step(tmp_path, {}, on_progress=lambda e: None)


def test_a_study_whose_findings_changed_waits_for_a_new_check(tmp_path):
    from living_evidence.tools.state.ledger import new_state
    from living_evidence.tools.state.step_status import _waiting_work
    add_study(tmp_path, "s_1")
    add_study(tmp_path, "s_2")
    add_study(tmp_path, "s_3", paper=None, claims=False)
    state = new_state(str(tmp_path), now="2026-12-26T00:00:00+00:00")
    assert _waiting_work(tmp_path, state)["unchecked_studies"] == 2
    run_fidelity(tmp_path, Unused())
    assert _waiting_work(tmp_path, state)["unchecked_studies"] == 0
    add_claim(tmp_path, "c_new", value=0.5)
    assert _waiting_work(tmp_path, state)["unchecked_studies"] == 1


def test_a_stopped_run_keeps_the_answers_already_paid_for(tmp_path):
    """The budget or a cancel can stop a run between two studies."""
    asked = "The risk of liver cancer was HR 0.66 (0.50-0.88)."
    for sid in ("s_1", "s_2", "s_3"):
        add_study(tmp_path, sid, abstract=asked)

    class Stops:
        def __init__(self, after):
            self.left, self.asked = after, []

        def settle(self, title, abstract, numbers, claims):
            if not self.left:
                raise RuntimeError("the budget is used up")
            self.left -= 1
            self.asked.append(title)
            return [{"n": n["n"], "is": "result", "claim_ids": []} for n in numbers]

    with pytest.raises(RuntimeError):
        run_fidelity(tmp_path, Stops(2))
    assert [r["study_id"] for r in load_rows(tmp_path)] == ["s_1", "s_2"]
    assert studies_to_check(tmp_path) == ["s_3"]
    judge = Stops(9)
    assert run_fidelity(tmp_path, judge)["missing"] == 3 and judge.asked == ["Title s_3"]
