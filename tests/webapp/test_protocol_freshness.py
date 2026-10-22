"""Protocol edits preserve history while making stale results explicit.

The protocol is defined in literature-search's embedded form and saved through
/protocol/save (the real, offline protocol-save subprocess -- see
test_protocol_embed.py). Once saved, GET /protocol is a read-only review page;
?edit=1 reopens the form."""
import json
from pathlib import Path

import living_evidence.webapp.routes.protocol as protocol_routes
from living_evidence.tools.state.io import load_state, save_state
from living_evidence.tools.state.ledger import PhaseStatus
from tests.webapp.conftest import seed_store

_LIT_SEARCH_HOME = Path(__file__).resolve().parents[2] / "skills" / "literature-search"

PLAN = {
    "research_objective": "Does drug X affect cancer risk?",
    "population": "adults", "intervention": "drug X", "comparator": "", "outcome": "cancer",
    "study_design": [], "study_year_period": "2022-2026", "study_type": "",
    "inclusion": ["cancer studies"], "exclusion": ["animal studies"],
    "scope_string": "cancer in adults",
}


def _configure(config_path, **extra):
    config_path.write_text(json.dumps({"literature_search_home": str(_LIT_SEARCH_HOME), **extra}),
                           encoding="utf-8")


def _save(client, plan=PLAN, pubmed_query="drug X cancer", **other_queries):
    by_source = {"pubmed": [{"round": 1, "style": "draft", "text": pubmed_query}]}
    by_source.update({src: [{"round": 1, "style": "draft", "text": q}]
                      for src, q in other_queries.items()})
    return client.post(
        "/store/demo/protocol/save",
        files={"protocol_file": ("protocol-demo.json", json.dumps(plan), "application/json"),
               "queries_file": ("queries-demo.json",
                                json.dumps({"slug": "demo", "queries_by_source": by_source}),
                                "application/json")},
        follow_redirects=False)


def _ready(client, root, config_path):
    _configure(config_path)
    seed_store(root / "demo")
    assert _save(client).status_code == 303
    state = load_state(root / "demo")
    for phase in state.phases.values():
        phase.status = PhaseStatus.done
        phase.last_run = "2020-01-01T00:00:00+00:00"
    state.watermarks = {"pubmed": "2026-10-01"}
    state.dashboard_protocol_version = 1
    save_state(state, root / "demo")
    (root / "demo" / "dashboard.html").write_text("<body>Old evidence</body>")


def test_changed_protocol_retains_evidence_and_checkpoint_but_resets_progress(app_client):
    client, root, config_path = app_client
    _ready(client, root, config_path)
    response = _save(client, {**PLAN, "outcome": "heart disease"})
    assert response.status_code == 303
    state = load_state(root / "demo")
    assert state.protocol.version == 2
    assert state.protocol.history[0].picos.outcome == "cancer"
    assert state.protocol_changed_at
    assert state.phases["find"].status == PhaseStatus.pending
    assert state.phases["extract"].status == PhaseStatus.blocked
    assert not state.watermarks
    assert (root / "demo" / "claims" / "c_1.json").exists()
    assert (root / "demo" / "_checkpoints" / "protocol" / "v1" / "dashboard.html").exists()
    overview = client.get("/store/demo").text
    assert "Research protocol changed" in overview
    assert "Historical results:" in client.get("/store/demo/files/dashboard.html").text
    # Restoring the plan checkpoint returns the actual prior protocol and data.
    client.post("/store/demo/checkpoints/restore", data={"phase": "protocol", "version": 1})
    restored = load_state(root / "demo")
    assert restored.protocol.version == 1
    assert restored.phases["find"].status == PhaseStatus.done
    assert "Historical results:" not in client.get("/store/demo/files/dashboard.html").text


def test_saving_unchanged_plan_does_not_invalidate_or_create_versions(app_client):
    client, root, config_path = app_client
    _ready(client, root, config_path)
    assert _save(client).status_code == 303
    state = load_state(root / "demo")
    assert state.protocol.version == 1
    assert state.protocol_changed_at is None
    assert not state.checkpoints
    assert state.phases["find"].status == PhaseStatus.done


def test_search_query_only_change_invalidates_results(app_client):
    client, root, config_path = app_client
    _ready(client, root, config_path)
    _save(client, pubmed_query="new query")
    state = load_state(root / "demo")
    assert state.query == "new query"
    assert state.protocol.version == 1          # the plan itself did not change
    assert state.protocol_changed_at
    assert state.phases["find"].status == PhaseStatus.pending
    assert [c.phase for c in state.checkpoints] == ["protocol"]


def test_other_source_query_change_also_invalidates_results(app_client):
    client, root, config_path = app_client
    _ready(client, root, config_path)
    _save(client, embase="'drug x':ab,ti")
    state = load_state(root / "demo")
    assert state.source_queries == {"embase": "'drug x':ab,ti"}
    assert state.phases["find"].status == PhaseStatus.pending


def test_fresh_dashboard_removes_historical_notice_after_workflow_rerun(app_client):
    from datetime import datetime, timezone
    from living_evidence.tools.dashboard.build import build_dashboard
    client, root, config_path = app_client
    _ready(client, root, config_path)
    _save(client, {**PLAN, "outcome": "heart disease"})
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


# ---- review page -------------------------------------------------------------

def test_saved_protocol_opens_as_review_page_and_edit_opens_the_form(app_client):
    client, root, config_path = app_client
    _ready(client, root, config_path)
    _save(client, embase="'drug x':ab,ti")
    review = client.get("/store/demo/protocol")
    assert review.status_code == 200
    assert "Review protocol" in review.text and "SAVED PROTOCOL · VERSION 1" in review.text
    assert PLAN["research_objective"] in review.text
    assert "drug X cancer" in review.text and "&#39;drug x&#39;:ab,ti" in review.text
    assert "/store/demo/protocol?edit=1" in review.text
    assert "search-demo.html" not in review.text         # the form is not rendered here

    edit = client.get("/store/demo/protocol?edit=1")
    assert "/store/demo/files/search-demo.html" in edit.text
    assert "EDITING VERSION 1" in edit.text and "Cancel editing" in edit.text
    assert PLAN["research_objective"] in (root / "demo" / "protocol-demo.html").read_text(encoding="utf-8")


def test_review_page_lists_previous_confirmed_versions(app_client):
    client, root, config_path = app_client
    _ready(client, root, config_path)
    _save(client, {**PLAN, "research_objective": "Updated saved question?"})
    review = client.get("/store/demo/protocol").text
    assert "Previous confirmed versions" in review
    assert "Updated saved question?" in review and PLAN["research_objective"] in review


def test_new_project_goes_straight_to_the_form(app_client):
    client, root, config_path = app_client
    _configure(config_path)
    client.post("/stores", data={"slug": "demo"})
    page = client.get("/store/demo/protocol").text
    assert "/store/demo/files/search-demo.html" in page and "Define the question" in page
    assert "Cancel editing" not in page


# ---- changed research question / PICO: regenerate criteria + query drafts ----

def _fake_launchers(monkeypatch, calls):
    class _Ok:
        returncode = 0
        stdout = stderr = ""

    def criteria(home, *, input_path, output_path, api_key, model, runner=None):
        calls.append(("criteria", json.loads(Path(input_path).read_text(encoding="utf-8"))))
        Path(output_path).write_text(json.dumps({
            "criteria": {"outcome": {"include": ["heart studies"], "exclude": []}},
            "inclusion": ["heart studies"], "exclusion": ["new exclusion"],
            "scope_string": "heart scope"}), encoding="utf-8")
        return _Ok()

    def queries(home, *, input_path, output_path, api_key, model, runner=None):
        calls.append(("queries", json.loads(Path(input_path).read_text(encoding="utf-8"))))
        Path(output_path).write_text(json.dumps({"outcome_terms": ["heart disease"]}), encoding="utf-8")
        return _Ok()

    def ui(home, *, slug, output_dir, mode, prefill_path=None, shell_brand=None,
           narrow_result_path=None, term_expansion_path=None, scope_baseline_path=None, runner=None):
        calls.append(("ui", {
            "prefill": json.loads(Path(prefill_path).read_text(encoding="utf-8")),
            "term_expansion": (json.loads(Path(term_expansion_path).read_text(encoding="utf-8"))
                               if term_expansion_path else None),
            "scope_baseline": (json.loads(Path(scope_baseline_path).read_text(encoding="utf-8"))
                               if scope_baseline_path else None)}))
        return _Ok()

    monkeypatch.setattr(protocol_routes, "run_protocol_draft_criteria", criteria)
    monkeypatch.setattr(protocol_routes, "run_protocol_draft_queries", queries)
    monkeypatch.setattr(protocol_routes, "run_protocol_ui", ui)


def test_regenerate_dependent_redrafts_criteria_then_query_terms_without_saving(app_client, monkeypatch):
    client, root, config_path = app_client
    config_path.write_text(json.dumps({"literature_search_home": "/fake", "openrouter_api_key": "sk"}),
                           encoding="utf-8")
    client.post("/stores", data={"slug": "demo"})
    calls = []
    _fake_launchers(monkeypatch, calls)
    changed = {**PLAN, "outcome": "heart disease"}
    r = client.post("/store/demo/protocol/regenerate-dependent",
                    json={"protocol": changed, "scope_baseline": ["old", "scope"]})
    assert r.status_code == 200 and r.json() == {"ok": True}
    assert [c[0] for c in calls] == ["criteria", "queries", "ui"]
    assert calls[1][1]["inclusion"] == ["heart studies"]      # queries drafted from the new criteria
    ui = calls[2][1]
    assert ui["prefill"]["scope_string"] == "heart scope" and ui["prefill"]["outcome"] == "heart disease"
    assert ui["term_expansion"] == {"outcome_terms": ["heart disease"]}
    assert ui["scope_baseline"] is None                      # drafts are fresh: no prompt
    assert load_state(root / "demo").protocol is None        # nothing saved


def test_regenerate_dependent_needs_an_openrouter_key(app_client):
    client, root, config_path = app_client
    config_path.write_text(json.dumps({"literature_search_home": "/fake"}), encoding="utf-8")
    client.post("/stores", data={"slug": "demo"})
    r = client.post("/store/demo/protocol/regenerate-dependent", json={"protocol": PLAN})
    assert r.status_code == 400


def test_draft_picos_keeps_the_scope_baseline_so_stale_criteria_are_flagged(app_client, monkeypatch):
    client, root, config_path = app_client
    config_path.write_text(json.dumps({"literature_search_home": "/fake", "openrouter_api_key": "sk"}),
                           encoding="utf-8")
    client.post("/stores", data={"slug": "demo"})
    calls = []
    _fake_launchers(monkeypatch, calls)

    def picos(home, *, input_path, output_path, api_key, model, runner=None):
        Path(output_path).write_text(json.dumps({
            "population": "adults with T2D", "intervention": "drug X", "comparator": "",
            "outcome": "cancer", "study_design": [], "data_source_type": [],
            "study_year_period": "2022-2026", "study_type": ""}), encoding="utf-8")

        class _Ok:
            returncode = 0
            stdout = stderr = ""
        return _Ok()

    monkeypatch.setattr(protocol_routes, "run_protocol_draft_picos", picos)
    baseline = ["q", "adults", "drug X", "", "cancer", ""]
    client.post("/store/demo/protocol/draft-picos", json={"protocol": PLAN, "scope_baseline": baseline})
    assert calls[-1][1]["scope_baseline"] == baseline
    assert calls[-1][1]["prefill"]["inclusion"] == PLAN["inclusion"]   # criteria left as they were

    client.post("/store/demo/protocol/draft-criteria", json={"protocol": PLAN, "scope_baseline": baseline})
    assert calls[-1][1]["scope_baseline"] is None                      # criteria re-drafted


def test_edit_form_shows_the_saved_queries_not_rebuilt_ones(app_client):
    client, root, config_path = app_client
    _ready(client, root, config_path)
    _save(client, pubmed_query="hand-tuned pubmed", embase="hand-tuned embase")
    client.get("/store/demo/protocol?edit=1")
    form = (root / "demo" / "protocol-demo.html").read_text(encoding="utf-8")
    assert '"query_overrides": {"pubmed": "hand-tuned pubmed", "embase": "hand-tuned embase"}' in form


_STALE_PUBMED = ('("Any vaccine (broad"[tiab] OR "not restricted to a specific vaccine or platform)"[tiab]) '
                 'AND ("target trial emulation"[tiab])')
_STALE_EMBASE = ("('Any vaccine (broad':ab,ti OR 'not restricted to a specific vaccine or platform)':ab,ti) "
                 "AND ('target trial emulation':ab,ti)")
_STALE_WOS = '(TS=("Any vaccine (broad") OR TS=("not restricted to a specific vaccine or platform)"))'


def test_edit_form_regenerates_saved_queries_that_split_a_descriptor(app_client):
    """Queries saved before the descriptor fix hold sentence fragments ("Any vaccine
    (broad" ...) that match nothing. Reopening the form must not carry them over as
    hand edits; it rebuilds them. A sound saved query is still kept."""
    client, root, config_path = app_client
    _ready(client, root, config_path)
    state = load_state(root / "demo")
    state.query = _STALE_PUBMED
    state.source_queries = {"embase": _STALE_EMBASE, "wos": _STALE_WOS, "scopus": "hand-tuned scopus",
                            "medline": '("Any vaccine"[tiab]) AND ("target trial emulation"[tiab])'}
    save_state(state, root / "demo")
    client.get("/store/demo/protocol?edit=1")
    form = (root / "demo" / "protocol-demo.html").read_text(encoding="utf-8")
    assert '"query_overrides": {"scopus": "hand-tuned scopus"}' in form
