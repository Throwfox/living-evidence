"""The synthesis dashboard inside the app, and the study page an estimate leads to."""
import pytest

from tests.webapp.test_project_page import _synthesised


@pytest.fixture
def demo(app_client):
    client, stores_root, _ = app_client
    return client, _synthesised(stores_root)


def test_the_dashboard_opens_inside_the_app_with_its_switches(demo):
    client, _ = demo
    page = client.get("/store/demo/step/dashboard").text
    assert '<iframe' in page and 'src="/store/demo/dashboard/view?app=/store/demo"' in page
    view = client.get("/store/demo/dashboard/view?app=/store/demo")
    assert view.status_code == 200 and view.headers["cache-control"] == "no-store"
    assert "tabSynthesis" in view.text            # the dashboard's own page, switches included


def test_without_a_dashboard_the_page_says_how_to_make_one(app_client):
    from living_evidence.tools.state.io import save_state
    from living_evidence.tools.state.ledger import new_state
    client, stores_root, _ = app_client
    store = stores_root / "empty"
    save_state(new_state(str(store), now="2026-12-02T00:00:00+00:00"), store)
    page = client.get("/store/empty/step/dashboard").text
    assert "<iframe" not in page and "No dashboard yet" in page


def test_the_study_page_lists_the_findings_with_their_quotes(demo):
    client, _ = demo
    page = client.get("/store/demo/studies/s_1").text
    assert "Title of s_1" in page and "PMID" in page
    assert "thyroid cancer" in page and "q" in page            # the finding and its quote
    assert client.get("/store/demo/studies/s_missing").status_code == 404
