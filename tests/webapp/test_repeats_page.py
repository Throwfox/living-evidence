"""Repeats on the Extract page: the lists to look at and what a person can decide."""
import pytest

from living_evidence.tools.claims.repeats_store import read_record
from living_evidence.tools.schema.mdio import write_node
from living_evidence.tools.schema.models import Study, VenueType
from living_evidence.tools.state.io import save_state
from living_evidence.tools.state.ledger import new_state
from tests.test_repeats import claim

PAGE = "/store/demo/step/extract"


@pytest.fixture
def project(app_client):
    client, stores_root, config = app_client
    client.cookies.set("le_view", "detailed")            # where the full lists are
    config.write_text('{"openrouter_api_key": "k"}', encoding="utf-8")
    store = stores_root / "demo"
    for name in ("studies", "claims"):
        (store / name).mkdir(parents=True, exist_ok=True)
    rows = [claim("c_txt", time="15 years", analysis="Primary <b>"), claim("c_abs"),
            claim("c_img", ci=(0.03, 0.74)), claim("c_women", population="Women with T2D")]
    rows += [claim(f"c_{i}", value=2 + i, ci=(1, 9 + i), population=p) for i in range(25)
             for p in ("Adults",)]
    rows += [claim(f"c_w{i}", value=2 + i, ci=(1, 9 + i), population="Women") for i in range(25)]
    for row in rows:
        write_node(row, store / "claims" / f"{row.claim_id}.json")
    write_node(Study(study_id="s_1", venue_type=VenueType.peer_reviewed_journal, title="A paper", year=2025,
                     identifiers={"pmid": "77"}, claims=[r.claim_id for r in rows]), store / "studies" / "s_1.json")
    save_state(new_state(str(store), now="2026-12-26T00:00:00+00:00", project_name="Demo"), store)
    return client, store


def act(client, **data):
    return client.post("/store/demo/repeats", data=data, follow_redirects=False)


def test_the_page_offers_to_look_then_lists_what_it_found(project):
    client, _ = project
    assert "Look for repeats (free)" in client.get(PAGE).text
    assert act(client, action="find").status_code == 303
    page = client.get(PAGE).text
    assert "Numbers that disagree 1" in page and "HR 0.52 (0.03 to 0.74)" in page and "PMID 77" in page
    window = client.get(PAGE + "?show=time_window").text
    assert "time window on one side only" in window and "15 years" in window and "Primary &lt;b&gt;" in window
    possible = client.get(PAGE + "?show=possible").text
    assert "Possible repeats, kept 26" in possible and "In doubt: population." in possible
    assert "Page 1 of 2" in possible and "Page 2 of 2" in client.get(PAGE + "?show=possible&page=99").text
    assert "Numbers that disagree 1" in client.get(PAGE + "?show=nonsense&page=-3").text


def test_deciding(project):
    client, store = project
    act(client, action="find")
    assert act(client, action="extraction_error", key="c_img", note="other row").status_code == 303
    assert "extraction error" in client.get(PAGE).text and "other row" in client.get(PAGE).text
    assert act(client, action="same", key="c_txt|c_women", keep="c_txt").status_code == 303
    assert not (store / "claims" / "c_women.json").exists()
    act(client, action="restore", key="c_women")
    assert (store / "claims" / "c_women.json").exists() and "c_women" in read_record(store)["separate"]
    for bad in ({"action": "same", "key": "c_txt|c_women"}, {"action": "restore", "key": "../../x"},
                {"action": "nonsense", "key": "c_img"}):
        assert act(client, **bad).status_code == 400


def test_nothing_moves_while_a_step_runs(project, monkeypatch):
    client, store = project
    monkeypatch.setattr(client.app.state.jobs, "running", lambda slug: True)
    assert "Wait" in act(client, action="find").headers["location"] and not (store / "repeats").exists()
