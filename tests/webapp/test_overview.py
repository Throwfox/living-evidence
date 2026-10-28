from living_evidence.tools.schema.mdio import read_node, write_node
from living_evidence.tools.schema.models import Claim, ClaimRelevance, Verification
from living_evidence.tools.state.io import load_state, save_state
from living_evidence.tools.state.ledger import (
    PhaseState, PhaseStatus, Picos, Protocol,
)
from tests.webapp.conftest import seed_store


def test_overview_guides_new_project_to_protocol(app_client):
    client, stores_root, _ = app_client
    store = stores_root / "demo"
    seed_store(store)

    response = client.get("/store/demo")

    assert response.status_code == 200
    assert "Research workflow" in response.text
    assert 'class="sidebar-projects-link" href="/"' in response.text
    assert "All projects" in response.text
    assert "Current project" in response.text
    assert "Set up your research protocol" in response.text
    assert 'href="/store/demo/protocol"' in response.text
    assert '<a class="workflow-link" href="/store/demo/protocol">' in response.text
    assert "Pipeline status" not in response.text
    assert "Phase status" in response.text
    assert "Phase / check key" in response.text
    assert "Find &amp; screen studies" in response.text
    assert "Synthesize evidence" in response.text
    assert "History &amp; recovery" in response.text
    assert "Define the question" in response.text
    assert "Extract &amp; review evidence" in response.text
    assert "Review vocabulary" in response.text
    assert "Evidence Dashboard" in response.text
    assert "Normalize terms" in response.text
    assert "Organize questions" in response.text
    assert "Compare evidence" in response.text
    assert "Checkpoints" in response.text
    assert 'class="subnav' not in response.text
    for number, label in (
        ("1", "Define the question"), ("2", "Find &amp; screen"),
        ("3", "Extract &amp; review evidence"), ("4", "Normalize terms"),
        ("5", "Review vocabulary"), ("6", "Synthesize evidence"),
        ("7", "Evidence Dashboard"),
    ):
        assert f'<span class="ic">{number}</span>{label}' in response.text
    for phase in ("find", "digest", "gate", "judge", "extract", "fidelity",
                  "normalize", "aggregate", "mismatch"):
        assert f">{phase}</code>" in response.text


def test_overview_shows_default_phases_for_ledger_without_phase_entries(app_client):
    client, stores_root, _ = app_client
    store = stores_root / "demo"
    seed_store(store)
    state = load_state(store)
    state.phases = {}
    save_state(state, store)

    response = client.get("/store/demo")

    assert response.status_code == 200
    for phase in ("find", "digest", "gate", "judge", "extract", "fidelity",
                  "normalize", "aggregate", "mismatch"):
        assert f">{phase}</code>" in response.text
    assert "pending" in response.text
    assert "blocked" in response.text


def test_overview_groups_system_phases_under_user_workflow_tasks(app_client):
    client, stores_root, _ = app_client
    store = stores_root / "demo"
    seed_store(store)
    state = load_state(store)
    state.phases["extract"] = PhaseState(status=PhaseStatus.done)
    save_state(state, store)

    response = client.get("/store/demo")

    assert response.status_code == 200
    html = response.text
    phase_table = html.split("Phase / check key", 1)[1]
    find_group = phase_table.split("Find &amp; screen studies", 1)[1].split(
        "Extract &amp; review evidence", 1)[0]
    for label in ("Search sources", "Prepare search records",
                  "Relevance screening", "Citation verification"):
        assert label in find_group

    assert "Normalize terminology" in phase_table.split(
        "Normalize terms", 1)[1].split("Review vocabulary", 1)[0]
    assert "Organize canonical questions" in phase_table.split(
        "Organize questions", 1)[1].split("Compare evidence", 1)[0]
    assert "Compare questions and evidence" in phase_table.split(
        "Compare evidence", 1)[1].split("Evidence Dashboard", 1)[0]

    assert "Human review decisions" in html
    assert "Evidence dashboard" in html


def test_overview_shows_distinct_evidence_and_attention_states(app_client):
    client, stores_root, _ = app_client
    store = stores_root / "demo"
    seed_store(store)
    state = load_state(store)
    state.protocol = Protocol(
        research_question="Does treatment affect cancer risk?",
        picos=Picos(population="Adults"),
        scope_string="Adults; treatment; cancer risk",
    )
    state.phases["find"] = PhaseState(
        status=PhaseStatus.done, counts={"studies": 5})
    state.phases["extract"] = PhaseState(
        status=PhaseStatus.done, counts={"needs_fulltext": 2})
    save_state(state, store)

    claim = read_node(store / "claims" / "c_1.json")
    claim.needs_review = True
    claim.extraction_check = Verification(status="technical_failure")
    claim.relevance = ClaimRelevance(
        disposition="protocol_specific", reason="in scope", method="test")
    write_node(claim, store / "claims" / "c_1.json")
    queue = store / "_queue"
    queue.mkdir()
    (queue / "queued-study.json").write_text("{}", encoding="utf-8")

    response = client.get("/store/demo")

    assert response.status_code == 200
    assert "Does treatment affect cancer risk?" not in response.text
    assert 'href="/store/demo/protocol"' in response.text
    assert "Studies found" in response.text
    assert "5" in response.text
    assert "Accepted studies" in response.text
    assert "Claims extracted" in response.text
    assert "Citations need a source decision" in response.text
    assert "Full text needed" in response.text
    assert "Claims need pipeline remediation" in response.text
    assert 'href="/store/demo/normalize"' in response.text
