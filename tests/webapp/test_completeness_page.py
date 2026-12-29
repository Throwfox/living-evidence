"""The check against the abstracts on the Extract page: what it lists, its button, the older
addresses of its own page, extracting a study again, seeing both values, and adding a finding
by hand."""
import html
import re

import pytest

from living_evidence.tools.fidelity.run import load_rows, run_fidelity
from living_evidence.tools.review.abstract import load_abstract_reviews
from living_evidence.tools.schema import steps
from living_evidence.tools.schema.mdio import read_node
from living_evidence.tools.state.io import load_state, save_state
from living_evidence.tools.state.ledger import new_state
from tests.test_abstract_results import CHANGED, MATCHED, MISSED, Missing
from tests.test_completeness_check import add_claim, add_study

PAGE = "/store/demo/step/extract"
RUN = "/store/demo/step/fidelity/run"
REDO = "/store/demo/studies/s_2/redo/"
FORM = "/store/demo/studies/s_2/findings/new"
SENTENCE = "Liver cancer was rarer (HR 0.66; 95% CI 0.50-0.88)."


@pytest.fixture
def project(app_client):
    """s_1 matches, s_2 lacks a result, s_3 has another value, s_4 has no full text."""
    client, stores_root, config = app_client
    client.cookies.set("le_view", "detailed")            # where the full lists are
    config.write_text('{"openrouter_api_key": "k"}', encoding="utf-8")
    store = stores_root / "demo"
    for sid, abstract in (("s_1", MATCHED), ("s_2", MISSED), ("s_3", CHANGED)):
        add_study(store, sid, abstract=abstract)
    add_study(store, "s_4", paper=None, claims=False)
    save_state(new_state(str(store), now="2026-12-26T00:00:00+00:00", project_name="Demo"), store)
    run_fidelity(store, Missing())
    return client, store


def _text(page):
    page = re.sub(r"<(script|style)\b.*?</\1>", " ", page, flags=re.S)
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", page)).split())


# ---- the page ----

def test_detailed_lists_each_number_with_its_sentence_and_finding(project):
    client, _ = project
    page = client.get(PAGE).text
    text = _text(page)
    assert "<h1>Extract</h1>" in page and "Numbers in the abstracts" in page and "Completeness check" not in page
    assert page.index('id="study-s_2"') < page.index('id="study-s_3"') < page.index('id="study-s_1"')
    assert "HR 0.66 (0.50 to 0.88)" in text and SENTENCE in text and "no matching finding" in text
    assert "HR 0.80 (0.70 to 0.91)" in text and "HR 0.8 (0.7 to 0.95)" in text and "another value" in text
    listed = page[page.index('id="abstract-results"'):]
    assert 'id="study-s_4"' not in listed and "1 not checked: no full text" in text
    assert "pubmed.ncbi.nlm.nih.gov/2/" in page


def test_a_study_with_nothing_to_do_has_no_buttons(project):
    client, _ = project
    page = client.get(PAGE).text
    fine = page[page.index('id="study-s_1"'):]
    assert "Mark reviewed" not in fine and "Mark reviewed" in page and "1 matched result" in fine


def test_what_is_only_counted_is_counted_in_detailed_and_not_in_simple(project):
    client, _ = project
    text = _text(client.get(PAGE).text)
    assert "1 rate or count of a single group" in text and "1 result given only in words" in text
    simple = _text(client.get(PAGE + "?view=simple").text)
    assert "only in words" not in simple and "single group" not in simple
    for word in ("overclaim", "caveat", "unsupported", "verdict"):
        assert word not in text.lower() and word not in simple.lower()


def test_the_filters(project):
    client, _ = project
    listed = lambda show: re.findall(r'id="study-(s_\d)"', client.get(f"{PAGE}?abstracts={show}").text)      # noqa: E731
    assert listed("missing") == ["s_2"] and listed("different") == ["s_3"] and listed("matched") == ["s_1"]
    assert listed("open") == ["s_2", "s_3"] and listed("nonsense") == ["s_2", "s_3", "s_1"]
    assert listed("overclaim") == ["s_2", "s_3", "s_1"]                # a saved link from before


def test_no_results_yet_shows_no_results_section(project):
    client, store = project
    (store / "fidelity" / "map.json").unlink()
    assert 'id="abstract-results"' not in client.get(PAGE).text


def test_simple_has_the_three_actions(project):
    client, _ = project
    page = client.get(PAGE + "?view=simple").text
    rows = re.findall(r'<article class="needs-item">.*?</article>', page, re.S)
    assert len(rows) == 2
    assert "Extract this study again" in rows[0] and f'href="{REDO}extract"' in rows[0]
    assert "Add the finding by hand" in rows[0] and f'href="{FORM}?n=' in rows[0]
    assert "See both values" in rows[1] and "/studies/s_3?show=in_abstract" in rows[1]
    assert "Mark reviewed" not in page and "Flag on the dashboard" not in page


def test_both_values_stand_side_by_side_on_the_study_page(project):
    client, _ = project
    text = _text(client.get("/store/demo/studies/s_3?show=in_abstract").text)
    assert "The abstract prints HR 0.80 (0.70 to 0.91)" in text and "HR 0.8 (0.7 to 0.95)" in text
    assert "Another value in the abstract 1" in text


def test_reviewing_and_undoing(project):
    client, store = project
    url = "/store/demo/studies/s_2/abstract-review"
    answer = client.post(url, data={"action": "review", "note": "checked <b>"}, follow_redirects=False)
    assert answer.status_code == 303 and answer.headers["location"].endswith("#study-s_2")
    page = client.get(PAGE).text
    assert "checked &lt;b&gt;" in page and "1 of 3 reviewed" in page
    assert 'id="study-s_2"' not in client.get(PAGE + "?abstracts=open").text
    client.post(url, data={"action": "unreview"})
    assert load_abstract_reviews(store) == {}
    assert client.post(url, data={"action": "other"}).status_code == 400
    assert client.post("/store/demo/studies/s_9/abstract-review", data={"action": "review"}).status_code == 404


def test_a_flag_waits_for_the_first_dashboard(project):
    client, store = project
    client.post("/store/demo/studies/s_2/abstract-review", data={"action": "flag", "note": "look at it"})
    assert not (store / "dashboard.html").exists()           # none yet: it shows once there is one


def test_flagging_rebuilds_the_dashboard_of_a_grouped_project(app_client):
    from living_evidence.tools.dashboard.build import build_dashboard
    from living_evidence.tools.dashboard.render import read_model
    from tests.test_dashboard_synthesis import _real_store
    client, stores_root, _ = app_client
    stores_root.mkdir()
    store = _real_store(stores_root).rename(stores_root / "demo")
    save_state(new_state(str(store), now="2026-12-26T00:00:00+00:00", project_name="Demo"), store)
    build_dashboard(store)
    url, flag = "/store/demo/studies/s_2/abstract-review", lambda: {s["id"]: s["flag"] for s in read_model(store / "dashboard.html")["studies"]}["s_2"]
    client.post(url, data={"action": "flag", "note": "look at it"})
    client.app.state.jobs.wait("demo")                      # rebuilt in the background
    assert flag() == "look at it"
    client.post(url, data={"action": "unflag"})
    client.app.state.jobs.wait("demo")
    assert flag() is None


# ---- running it, and one study again ----

def test_the_run_says_what_code_does_and_what_a_model_is_asked(project):
    from living_evidence.webapp import pipeline
    client, store = project
    (store / "fidelity" / "map.json").unlink()
    page = _card(client.get(PAGE).text)
    assert "3 studies" in page and "1 of them" in page and "About 1 model call." in page and "Estimated cost: $" in page
    found = pipeline.estimate("fidelity", store, {"openrouter_api_key": "k"}, store / "config.json")
    assert found["calls"] == 1 and not found["nothing_to_do"]
    run_fidelity(store, Missing())
    again = pipeline.estimate("fidelity", store, {"openrouter_api_key": "k"}, store / "config.json")
    assert again["calls"] == 0 and again["expected"] == 0            # an answer already given is kept
    page = _card(client.get(PAGE).text)
    assert "This run is free." in page and "Check against the abstracts (free)" in page and "$" not in page


def _card(page):
    part = page[page.index('id="abstract-check"'):]
    return _text("<p " + part[:part.index("</section>")])


def test_simple_leads_to_the_button_while_studies_wait_and_folds_it_after(project):
    client, store = project
    simple = lambda: client.get(PAGE + "?view=simple").text                                            # noqa: E731
    fold = "<summary><b>Check against the abstracts</b>"
    assert fold in simple() and simple().index("Needs your attention") < simple().index('id="abstract-check"')
    assert "2 of 4 numeric results" not in simple()[simple().index('id="abstract-check"'):]
    (store / "fidelity" / "map.json").unlink()
    page = simple()
    assert fold not in page and page.count('id="abstract-check"') == 1
    assert "3 studies not checked against the abstract yet." in _text(page)
    assert "Nothing to run" not in page


def test_the_button_runs_the_check_and_comes_back_to_extract(project, monkeypatch):
    client, store = project
    (store / "fidelity" / "map.json").unlink()
    ran = []
    monkeypatch.setattr(steps, "fidelity_step", lambda store, cfg, on_progress=None, study_ids=None: (
        ran.append(study_ids), {"studies": 3, "checked": 3, "numbers": 3, "matched": 1, "missing": 1, "different": 1})[1])
    assert f'action="{RUN}"' in client.get(PAGE).text
    assert client.post(RUN).status_code == 400 and ran == []                 # nothing is spent without a yes
    answer = client.post(RUN, data={"confirm": "yes"}, follow_redirects=False)
    assert answer.status_code == 303 and answer.headers["location"].startswith(PAGE)
    client.app.state.jobs.wait("demo")
    assert ran == [None]
    assert "1 of 3 numeric results in the abstracts" in _text(client.get(PAGE).text)


def test_before_anything_is_extracted_there_is_nothing_to_check(app_client):
    client, stores_root, _ = app_client
    store = stores_root / "demo"
    add_study(store, "s_1", claims=False)
    save_state(new_state(str(store), now="2026-12-26T00:00:00+00:00", project_name="Demo"), store)
    for view in ("simple", "detailed"):
        assert 'id="abstract-check"' not in client.get(f"{PAGE}?view={view}").text


@pytest.mark.parametrize("old, new", [
    ("", ""), ("?show=missing", "?abstracts=missing"), ("?view=detailed", "?view=detailed"),
    ("?view=detailed&show=all", "?view=detailed&abstracts=all"), ("?notice=Saved%20it.", "?notice=Saved%20it.")])
def test_older_links_to_the_step_open_extract(project, old, new):
    from urllib.parse import parse_qs, urlsplit
    client, _ = project
    answer = client.get("/store/demo/step/fidelity" + old, follow_redirects=False)
    to = urlsplit(answer.headers["location"])
    assert answer.status_code == 303 and to.path == PAGE and parse_qs(to.query) == parse_qs(new[1:])


def test_extracting_again_shows_its_estimate_and_needs_a_yes(project, monkeypatch):
    client, store = project
    ran = []

    def extract(store, cfg, *, dry_run=False, study_ids=None, **kwargs):
        if dry_run:
            return {"would_extract": [{"study_id": study_ids[0]}], "chunks_to_send": 4,
                    "planned_calls": {"a": 40}, "estimated_cost_usd": {"expected": 1.21, "high": 1.82}}
        ran.append(study_ids)
        add_claim(store, "c_new", "s_2", value=0.5, ci=(0.4, 0.6))
        return {"studies_extracted": 1, "claims": 2}

    monkeypatch.setattr(steps, "extract_step", extract)
    page = client.get(REDO + "extract").text
    assert "$1.21" in page and "$1.82" in page and "Title s_2" in page
    assert "Standardize terms" in page and "Classify estimates" in page and ran == []
    assert client.post(REDO + "extract").status_code == 400 and ran == []
    client.post(REDO + "extract", data={"confirm": "yes"})
    client.app.state.jobs.wait("demo")
    assert ran == [["s_2"]]
    done = client.get(REDO + "extract").text
    assert 'id="needs-rerun"' in done and "Completeness check" not in done
    assert "findings changed since this check" in client.get(PAGE).text


def test_checking_again_covers_one_study(project, monkeypatch):
    client, store = project
    ran = []
    monkeypatch.setattr(steps, "fidelity_estimate", lambda store, cfg, study_ids=None: {
        "expected": 0.06, "high": 0.1, "calls": 1, "asked": 1, "unpriced_models": [], "studies": len(study_ids or [1, 2, 3])})
    monkeypatch.setattr(steps, "fidelity_step", lambda store, cfg, on_progress=None, study_ids=None: (
        ran.append(study_ids), {"studies": 3, "checked": 3})[1])
    assert "$0.06" in client.get(REDO + "fidelity").text
    client.post(REDO + "fidelity", data={"confirm": "yes"})
    client.app.state.jobs.wait("demo")
    assert ran == [["s_2"]]
    assert client.get(REDO + "code").status_code == 404
    assert client.get("/store/demo/studies/s_9/redo/extract").status_code == 404


def test_a_used_up_budget_refuses_the_run(project):
    client, store = project
    state = load_state(store)
    state.budget_usd, state.spend_usd = 1.0, {"extract": 1.0}
    save_state(state, store)
    answer = client.post(REDO + "fidelity", data={"confirm": "yes"})
    assert "budget" in answer.text and client.app.state.jobs.get("demo") is None


# ---- a finding added by hand ----

DATA = {"passage": SENTENCE, "effect": "HR", "value": "0.66", "low": "0.50", "high": "0.88", "outcome": "liver cancer",
        "intervention": "GLP-1 RA", "comparator": "insulin", "population": "adults", "note": "missed"}
SAVE = "/store/demo/studies/s_2/findings"


def _number(store):
    return next(n["n"] for n in next(r for r in load_rows(store) if r["study_id"] == "s_2")["numbers"] if n["status"] == "missing")


def test_the_form_is_filled_in_with_what_the_abstract_prints(project):
    client, store = project
    page = client.get(f"{FORM}?n={_number(store)}").text
    assert SENTENCE in html.unescape(page)
    for name, value in (("value", "0.66"), ("low", "0.50"), ("high", "0.88")):
        assert re.search(rf'name="{name}"[^>]*value="{value}"', page), name
    assert re.search(r'<option value="HR" selected', page)
    assert '<option value="insulin">' in page and '<option value="colon cancer">' in page        # wordings already in use
    assert re.search(r'<textarea name="passage"[^>]*required', page)
    assert client.get("/store/demo/studies/s_9/findings/new").status_code == 404
    assert client.get(f"{FORM}?n=99").status_code == 200                       # an empty form


def test_adding_a_finding_settles_the_result(project):
    client, store = project
    answer = client.post(SAVE, data=DATA, follow_redirects=False)
    assert answer.status_code == 303 and answer.headers["location"].startswith(PAGE)
    page = client.get(answer.headers["location"]).text
    assert "Standardize terms" in _text(page) and "Group by question" in _text(page)
    assert client.get(PAGE + "?abstracts=missing").text.count('id="study-') == 3 or 'id="study-s_2"' not in client.get(PAGE + "?abstracts=open").text
    study = client.get("/store/demo/studies/s_2").text
    text = _text(study)
    assert "Added by hand" in text and "Read in: the abstract" in text and SENTENCE in text and "missed" in text
    claim = next(p.stem for p in (store / "claims").glob("c_*.json") if read_node(p).added_by_hand)
    assert f'action="{SAVE}/{claim}/remove"' in study
    client.post(f"{SAVE}/{claim}/remove")
    assert not (store / "claims" / f"{claim}.json").exists() and 'id="study-s_2"' in client.get(PAGE + "?abstracts=open").text


@pytest.mark.parametrize("change, says", [
    ({"passage": ""}, "source passage"), ({"passage": "This sentence is nowhere in the paper (HR 0.66)."}, "not in the abstract"),
    ({"value": "0.67"}, "does not print"), ({"value": "abc"}, "not a number"), ({"outcome": ""}, "outcome")])
def test_what_cannot_be_saved_keeps_what_was_typed(project, change, says):
    client, store = project
    answer = client.post(SAVE, data={**DATA, **change})
    assert answer.status_code == 400 and says in _text(answer.text)
    assert 'value="insulin"' in answer.text and "missed" in answer.text        # nothing typed is lost
    assert len(list((store / "claims").glob("c_*.json"))) == 3


def test_nothing_is_added_while_a_step_runs(project, monkeypatch):
    client, store = project
    monkeypatch.setattr(client.app.state.jobs, "running", lambda slug: True)
    answer = client.post(SAVE, data=DATA)
    assert answer.status_code == 409 and "Wait for the current run" in _text(answer.text)
    assert len(list((store / "claims").glob("c_*.json"))) == 3


def test_an_extracted_finding_has_no_remove_button(project):
    client, _ = project
    page = client.get("/store/demo/studies/s_1").text
    assert "/remove" not in page and "Added by hand" not in page
    assert client.post("/store/demo/studies/s_1/findings/c_s_1/remove").status_code == 400
    assert 'href="/store/demo/studies/s_1/findings/new"' in page


def test_the_extract_page_says_what_was_added_by_hand(project):
    client, _ = project
    client.post(SAVE, data=DATA)
    text = _text(client.get("/store/demo/step/extract").text)
    assert "1 of them was added by hand" in text and "added by hand: 1" in text
    assert "1 finding added by hand stays" in _text(client.get(REDO + "extract").text)
