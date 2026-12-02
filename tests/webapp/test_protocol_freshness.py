"""Protocol edits preserve history while making stale results explicit."""
import html
import re

from living_evidence.tools.state.io import load_state, save_state
from living_evidence.tools.state.ledger import PhaseStatus
from tests.webapp.conftest import seed_store

PLAN = {
    "research_question": "Does drug X affect cancer risk?",
    "population": "adults", "intervention": "drug X", "outcome": "cancer",
    "inclusion": "cancer studies", "exclusion": "animal studies",
    "scope_string": "cancer in adults", "query_text": "drug X cancer",
}


def _ready(client, root):
    seed_store(root / "demo")
    client.post("/store/demo/protocol/confirm", data=PLAN)
    state = load_state(root / "demo")
    for phase in state.phases.values():
        phase.status = PhaseStatus.done
        phase.last_run = "2020-01-01T00:00:00+00:00"
    state.watermarks = {"pubmed": "2026-10-01"}
    state.dashboard_protocol_version = 1
    save_state(state, root / "demo")
    (root / "demo" / "dashboard.html").write_text("<body>Old evidence</body>")


def test_changed_protocol_retains_evidence_and_checkpoint_but_resets_progress(app_client):
    client, root, _ = app_client
    _ready(client, root)
    response = client.post("/store/demo/protocol/confirm", data={**PLAN, "outcome": "heart disease"})
    assert response.status_code == 200
    state = load_state(root / "demo")
    assert state.protocol.version == 2
    assert state.protocol.history[0].picos.outcome == "cancer"
    assert state.protocol_changed_at
    assert state.phases["find"].status == PhaseStatus.pending
    assert state.phases["extract"].status == PhaseStatus.blocked
    assert not state.watermarks
    assert (root / "demo" / "claims" / "c_1.json").exists()
    assert (root / "demo" / "_checkpoints" / "protocol" / "v1" / "dashboard.html").exists()
    assert "Research protocol changed" in response.text
    assert 'href="/store/demo/step/find"' in response.text
    assert "Historical results:" in client.get("/store/demo/files/dashboard.html").text
    # Restoring the plan checkpoint returns the actual prior protocol and data.
    client.post("/store/demo/checkpoints/restore", data={"phase": "protocol", "version": 1})
    restored = load_state(root / "demo")
    assert restored.protocol.version == 1
    assert restored.phases["find"].status == PhaseStatus.done
    assert "Historical results:" not in client.get("/store/demo/files/dashboard.html").text


def test_saving_unchanged_plan_does_not_invalidate_or_create_versions(app_client):
    client, root, _ = app_client
    _ready(client, root)
    client.post("/store/demo/protocol/confirm", data=PLAN)
    state = load_state(root / "demo")
    assert state.protocol.version == 1
    assert state.protocol_changed_at is None
    assert not state.checkpoints
    assert state.phases["find"].status == PhaseStatus.done


def test_search_query_only_change_invalidates_results(app_client):
    client, root, _ = app_client
    _ready(client, root)
    client.post("/store/demo/protocol/confirm", data={**PLAN, "query_text": "new query"})
    state = load_state(root / "demo")
    assert state.query == "new query"
    assert state.protocol_changed_at
    assert state.phases["find"].status == PhaseStatus.pending


def _changed_draft(client):
    client.post("/stores", data={"slug": "demo"})
    page = client.post("/store/demo/protocol", data={"step": "pico", **PLAN})
    match = re.search(r'name="_scope_baseline" value="([^"]*)"', page.text)
    baseline = html.unescape(match.group(1))
    answers = {**PLAN, "outcome": "heart disease", "_scope_baseline": baseline}
    response = client.post("/store/demo/protocol", data={"step": "pico", **answers})
    assert "Your research question or PICO has changed" in response.text
    return answers


def test_changed_pico_can_keep_manual_query_and_criteria_without_saving(app_client):
    client, root, _ = app_client
    answers = _changed_draft(client)
    response = client.post("/store/demo/protocol/update-dependent", data={**answers, "choice": "manual"})
    assert "drug X cancer" in response.text
    assert "cancer studies" in response.text
    assert load_state(root / "demo").protocol is None
    # An acknowledged draft does not trigger the same prompt again.
    baseline = html.unescape(re.search(r'name="_scope_baseline" value="([^"]*)"', response.text).group(1))
    response = client.post("/store/demo/protocol", data={**answers, "step": "pico", "_scope_baseline": baseline})
    assert "Your research question or PICO has changed" not in response.text


def test_changed_pico_regenerates_both_dependent_drafts(app_client, monkeypatch):
    client, root, _ = app_client
    answers = _changed_draft(client)
    from living_evidence.webapp.routes import protocol
    monkeypatch.setattr(protocol, "_draft_query", lambda *args: "new heart query")
    monkeypatch.setattr(protocol, "_draft_criteria", lambda *args: {
        "inclusion": ["heart studies"], "exclusion": ["new exclusion"], "scope_string": "heart scope"})
    response = client.post("/store/demo/protocol/update-dependent", data={**answers, "choice": "regenerate"})
    assert "new heart query" in response.text and "heart studies" in response.text
    assert "heart scope" in response.text
    assert 'value="cancer studies"' not in response.text
    assert load_state(root / "demo").protocol is None


def test_fresh_dashboard_removes_historical_notice_after_workflow_rerun(app_client):
    from datetime import datetime, timezone
    from living_evidence.tools.dashboard.build import build_dashboard
    client, root, _ = app_client
    _ready(client, root)
    client.post("/store/demo/protocol/confirm", data={**PLAN, "outcome": "heart disease"})
    state = load_state(root / "demo")
    for phase in state.phases.values():
        phase.status = PhaseStatus.done
        phase.last_run = datetime.now(timezone.utc).isoformat()
    save_state(state, root / "demo")
    build_dashboard(root / "demo")
    state = load_state(root / "demo")
    assert state.dashboard_protocol_version == state.protocol.version
    assert "Research protocol changed" not in client.get("/store/demo").text
    assert "Historical results:" not in client.get("/store/demo/files/dashboard.html").text


def test_changed_pico_prompt_is_not_shown_for_unchanged_scope(app_client):
    from living_evidence.webapp.routes.protocol import _scope_baseline
    client, root, _ = app_client
    client.post("/stores", data={"slug": "demo"})
    response = client.post("/store/demo/protocol", data={
        **PLAN, "step": "pico", "_scope_baseline": _scope_baseline(PLAN)})
    assert "Your research question or PICO has changed" not in response.text
    assert "drug X cancer" in response.text
