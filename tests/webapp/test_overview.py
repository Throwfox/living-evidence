"""The project page for a new project and for a ledger with no phase entries yet."""
from living_evidence.tools.state.io import save_state
from living_evidence.tools.state.ledger import Picos, Protocol, new_state

NOW = "2026-12-02T00:00:00+00:00"


def test_a_new_project_is_guided_to_its_protocol(app_client):
    client, stores_root, _ = app_client
    store = stores_root / "demo"
    save_state(new_state(str(store), now=NOW), store)
    page = client.get("/store/demo").text
    assert "No protocol yet" in page
    assert 'class="btn" href="/store/demo/protocol"' in page
    assert 'class="sidebar-projects-link" href="/"' in page and "Current project" in page


def test_a_ledger_without_phase_entries_shows_every_step_in_order(app_client):
    client, stores_root, _ = app_client
    store = stores_root / "demo"
    state = new_state(str(store), now=NOW)
    state.protocol = Protocol(research_question="q", picos=Picos(population="adults"),
                              scope_string="adults")
    save_state(state, store)
    page = client.get("/store/demo").text
    table = page.split('id="pipeline-steps"', 1)[1].split("</section>", 1)[0]
    titles = ["Protocol", "Find &amp; screen", "Full text", "Extract", "Completeness check",
              "Standardize terms", "Classify estimates", "Group by question", "Dashboard"]
    positions = [table.index(f">{title}</a>") for title in titles]
    assert positions == sorted(positions)
    assert table.count(">done<") == 1 and table.count(">to run<") == 1
    assert table.count(">waiting<") == 7
