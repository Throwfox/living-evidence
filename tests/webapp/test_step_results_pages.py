"""The result views of Find & screen, Extract, Standardize terms and Classify estimates."""
import json

import pytest

from living_evidence.tools.review.screening import load_hand_counts, load_screening
from living_evidence.tools.schema.mdio import read_node, write_node
from living_evidence.tools.schema.models import Relevance, SourceDisagreement, Study, VenueType
from living_evidence.tools.state.io import save_state
from living_evidence.tools.state.ledger import new_state
from living_evidence.tools.synthesis.codes import CodedFacet, StandardCodes, write_codes
from living_evidence.tools.synthesis.labels import (
    EstimateLabel, LabelSource, inputs_sha256, label_inputs, write_label)
from tests.test_repeats import claim


@pytest.fixture
def project(app_client):
    client, stores_root, config = app_client
    client.cookies.set("le_view", "detailed")            # where the full lists are
    config.write_text('{"openrouter_api_key": "k"}', encoding="utf-8")
    store = stores_root / "demo"
    for name in ("studies", "claims", "_rejected"):
        (store / name).mkdir(parents=True, exist_ok=True)
    rows = [claim(f"c_{i}", value=2 + i, ci=(1, 90 + i), outcome=f"Cancer <{i}>") for i in range(30)]
    rows[0].finding.source_disagreement = SourceDisagreement(other_value="9.9 (1, 90)", other_source="Figure 3")
    for row in rows:
        write_node(row, store / "claims" / f"{row.claim_id}.json")
    for sid, folder in (("s_1", "studies"), ("s_2", "_rejected")):
        write_node(Study(
            study_id=sid, venue_type=VenueType.peer_reviewed_journal, title=f"Paper <{sid}>", year=2025,
            identifiers={"pmid": sid[2:] * 2}, claims=[r.claim_id for r in rows] if sid == "s_1" else [],
            relevance=Relevance(relevant=sid == "s_1", confidence=0.82, reason=(
                "TIEBREAK(0.82): fits <b> [A=False B=True]" if sid == "s_1" else "A(0.99): off topic | B(0.97): no drug"))),
            store / folder / f"{sid}.json")
    save_state(new_state(str(store), now="2026-12-26T00:00:00+00:00", project_name="Demo"), store)
    return client, store, rows


def step(key, query=""):
    return f"/store/demo/step/{key}{query}"


def test_find_lists_records_and_their_reasons(project):
    client, _, _ = project
    page = client.get(step("find")).text
    assert "All 2" in page and "Included 1" in page and "Excluded 1" in page and "Tiebreak 1" in page
    assert "Paper &lt;s_1&gt;" in page and "fits &lt;b&gt;" in page and "First reviewer" in page and "0.97" in page
    assert 'href="https://pubmed.ncbi.nlm.nih.gov/11/"' in page
    only = client.get(step("find", "?records=excluded")).text
    assert "Paper &lt;s_2&gt;" in only and "Paper &lt;s_1&gt;" not in only
    assert "Paper &lt;s_1&gt;" in client.get(step("find", "?records=nonsense&rp=99")).text


def test_a_reference_query_is_marked_as_not_run_here(project):
    client, store, _ = project
    from living_evidence.tools.schema.steps import SAVED_SEARCH_FILE
    from living_evidence.tools.state.io import load_state
    (store / SAVED_SEARCH_FILE).write_text("glp1[tiab]", encoding="utf-8")
    state = load_state(store)
    state.query = "paired-regression-fixed-2"
    save_state(state, store)
    page = client.get(step("find")).text
    assert "For reference, not run here" in page and "No search has been run in this project" in page


def test_counts_by_hand_and_the_flow_to_copy(project):
    client, store, _ = project
    sent = client.post("/store/demo/screening/counts", data={
        "screened": "371", "included": "109", "excluded": "262"}, follow_redirects=False)
    assert sent.status_code == 303 and load_hand_counts(store)["screened"] == 371
    page = client.get(step("find")).text
    assert "Records screened on title and abstract: 371 (entered by hand)" in page and "<svg" in page
    svg = client.get("/store/demo/screening/flow.svg")
    assert svg.headers["content-type"].startswith("image/svg+xml") and "371" in svg.text
    assert "attachment" in svg.headers["content-disposition"]
    assert "Records excluded: 262 (entered by hand)" in client.get("/store/demo/screening/flow.txt").text
    wrong = client.post("/store/demo/screening/counts", data={
        "screened": "5", "included": "1", "excluded": "1"}, follow_redirects=False)
    assert "add+up" in wrong.headers["location"] or "add%20up" in wrong.headers["location"]
    client.post("/store/demo/screening/counts", data={"action": "clear"})
    assert load_hand_counts(store) == {}


def test_changing_a_decision_and_undoing_it(project, monkeypatch):
    from living_evidence.tools.digest.gate import FakeGate
    from living_evidence.tools.schema import steps
    client, store, rows = project

    def act(study, **data):
        return client.post(f"/store/demo/studies/{study}/screening", data=data, follow_redirects=False)
    assert act("s_1", action="exclude", note="<wrong> drug").status_code == 303
    assert not list((store / "claims").glob("*.json"))
    page = client.get(step("find")).text
    assert "Changed by hand" in page and "&lt;wrong&gt; drug" in page and f"{len(rows)} findings set aside" in page
    act("s_1", action="undo")
    assert len(list((store / "claims").glob("*.json"))) == len(rows) and load_screening(store) == {}
    monkeypatch.setattr(steps, "citation_gate", lambda cfg, path: FakeGate({"pmid:22": {"status": "verified"}}))
    act("s_2", action="include")
    assert (store / "studies" / "s_2.json").exists()
    assert act("s_9", action="exclude").status_code == 404 and act("s_1", action="nonsense").status_code == 400
    monkeypatch.setattr(client.app.state.jobs, "running", lambda slug: True)
    assert "Wait" in act("s_1", action="exclude").headers["location"]


def test_extract_shows_each_study_and_its_findings(project):
    client, store, _ = project
    run = store / "_audit" / "runs" / "extract-20261226T164147Z-aa" / "calls"
    run.mkdir(parents=True)
    (run / "extractor-s_1.json").write_text(json.dumps({
        "component": "extractor", "study_id": "s_1", "call_trace": [{"usage": {"cost": 1.25}}]}))
    page = client.get(step("extract")).text
    assert "Results by study" in page and "Paper &lt;s_1&gt;" in page and "$1.25" in page
    assert "no full text" in page and "30 findings" in page and "Extract again" in page
    assert "Paper &lt;s_1&gt;" in client.get(step("extract", "?studies=to_check")).text
    assert "Nothing here" in client.get(step("extract", "?studies=again")).text
    study = client.get("/store/demo/studies/s_1").text
    assert "Figure 3" in study and "9.9 (1, 90)" in study and "text, Results" in study
    assert "Findings (30)" in study
    one = client.get("/store/demo/studies/s_1?show=to_check").text
    assert "Cancer &lt;0&gt;" in one and "Cancer &lt;1&gt;" not in one


def test_a_person_says_what_a_second_number_is(project):
    client, store, _ = project
    def say(action):
        return client.post("/store/demo/repeats", follow_redirects=False,
                           data={"action": action, "key": "c_0", "note": "see <the> table", "study": "s_1"})
    page = client.get(step("extract")).text
    assert "another number noted, to check: 1" in page and "text and figure disagree" not in page.lower()
    done = say("conflict")
    assert done.status_code == 303 and done.headers["location"] == "/store/demo/studies/s_1#c_0"
    assert "one result, two values: 1" in client.get(step("extract")).text
    assert "The paper prints two values for this result" in client.get("/store/demo/studies/s_1?show=disagree").text
    say("different")
    page = client.get(step("extract")).text
    assert "two values: 1" not in page and "to check: 1" not in page
    study = client.get("/store/demo/studies/s_1").text
    assert "a different result" in study and "see &lt;the&gt; table" in study
    assert client.post("/store/demo/repeats", data={"action": "conflict", "key": "c_1"}).status_code == 400


def test_terms_are_listed_with_what_the_models_said(project, monkeypatch):
    client, store, rows = project
    for i, row in enumerate(rows):
        coded = CodedFacet(label="p", status="coded", concept_ids=[7], coder_status="coded")
        write_codes(store, StandardCodes(
            claim_id=row.claim_id, study_id="s_1", population=coded, intervention=coded.model_copy(update={"label": "d"}),
            outcome=CodedFacet(label=f"Cancer <{i}>", coder_status="disagreed"),
            coder={"model_a": "m/a", "model_b": "m/b", "judge_model": "m/j"}))
    page = client.get(step("code")).text
    assert "All 32" in page and "Coded 2" in page and "Models disagreed 30" in page and "Needs a look 30" in page
    assert "Cancer &lt;0&gt;" in page and "Page 1 of 2" in page
    assert "The vocabulary index is not available" in page
    found = client.get(step("code", "?terms=coded&q=D")).text
    assert ">d<" in found and ">p<" not in found
    from living_evidence.webapp import step_results
    monkeypatch.setattr(step_results, "term_reading", lambda *a: {
        "answers": [{"model": "m/a", "terms": ["x"], "note": "", "concept_ids": [7], "reason": "<exact>"}],
        "judge": None, "names": {7: "Name"}, "complete": True})
    part = client.get("/store/demo/terms/answers", params={"facet": "outcome", "label": "Cancer <0>"}).text
    assert "&lt;exact&gt;" in part and "Name" in part and "<html" not in part
    assert client.get("/store/demo/terms/answers", params={"facet": "outcome", "label": "zz"}).status_code == 404


def test_estimates_are_listed_with_each_models_reason(project):
    client, store, rows = project
    for i, row in enumerate(rows[:5]):
        write_label(store, EstimateLabel(
            claim_id=row.claim_id, study_id="s_1", analysis_type=("main", "subgroup")[i % 2],
            adjustment="fully_adjusted", orientation="as_listed", inputs_sha256=inputs_sha256(label_inputs(row)),
            source=LabelSource(models=["m/a", "m/b"], judge="m/j", agreement="judged", prompt_version="estimate-label-v1")))
    page = client.get(step("label")).text
    assert "All 30" in page and "Main 3" in page and "Subgroup 2" in page and "Needs a look 25" in page
    main = client.get(step("label", "?estimates=main")).text
    assert "fully adjusted" in main and "a third decided" in main and "PMID 11" in main and "Subgroup 2" in main
    assert "not among the saved answers" in main


def test_a_step_that_has_not_run_shows_no_results(project):
    client, _, _ = project
    for key in ("code", "label"):
        assert "Results by" not in client.get(step(key)).text


def test_the_abstract_check_line_explains_its_calls(project, monkeypatch):
    from living_evidence.webapp import pipeline
    client, _, _ = project
    real = pipeline.estimate
    monkeypatch.setattr(pipeline, "estimate", lambda key, *a, **k: {
        **real("fidelity", *a, **k), "calls": 136, "nothing_to_do": False,
        "calls_detail": pipeline.second_look_note(109, 27)})
    assert "About 136 model calls: 109 studies + about 27 second looks." in client.get(step("fidelity")).text


def test_a_second_value_written_down_by_a_person_is_on_the_study_page(project):
    from living_evidence.tools.claims.repeats_store import decide
    client, store, _ = project
    decide(store, "c_1", "conflict", other={"result": "0.91 <b>", "place": "results text"}, note="tie: table wins")
    page = client.get("/store/demo/studies/s_1").text
    assert "The paper also prints 0.91 &lt;b&gt; for this result (results text)" in page and "tie: table wins" in page
