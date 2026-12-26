"""Stage pages show checkpoint versions as static provenance while the
checkpoint workspace retains explicit restore operations."""
import json
from types import SimpleNamespace

from jinja2 import Environment, FileSystemLoader

from tests.webapp.conftest import seed_store
from living_evidence.webapp.app import TEMPLATES_DIR
from living_evidence.tools.schema.mdio import read_node, write_node
from living_evidence.tools.state.io import load_state
from living_evidence.webapp.routes.stages import _normalize_inventory, _replay_find_inputs


def test_historical_find_query_recovers_executable_query(tmp_path):
    store = tmp_path / "historical"
    store.mkdir()
    query = '("Glucagon-Like Peptide-1 Receptor Agonists"[Mesh]) AND cancer'
    (store / "executed-query-reference-only.txt").write_text(query, encoding="utf-8")
    state = SimpleNamespace(
        query="paired-regression-fixed-109",
        demo_replay_source=None,
    )

    inputs = _replay_find_inputs(store, state)

    assert inputs["query"] == query
    assert inputs["input_cohort_id"] == "paired-regression-fixed-109"


def test_dashboard_ui_uses_unified_name_and_omits_duplicate_fidelity_view():
    base_source = (TEMPLATES_DIR / "base.html").read_text(encoding="utf-8")
    page_source = (TEMPLATES_DIR / "stages" / "dashboard.html").read_text(
        encoding="utf-8"
    )
    dashboard_source = (
        TEMPLATES_DIR.parents[1] / "tools" / "dashboard" / "template.html"
    ).read_text(encoding="utf-8")

    assert "for item in pipeline_steps" in base_source          # the pipeline navigation
    assert "<h1>Evidence Dashboard</h1>" in page_source
    assert "Study fidelity" not in page_source
    assert "Fidelity records" not in dashboard_source
    assert "Study fidelity" not in dashboard_source
    assert "tabFidelity" not in dashboard_source


def test_version_panel_can_be_rendered_read_only_for_extract():
    row = SimpleNamespace(
        label="Extract (this stage)", active=8, active_from_import=True,
        source_phase="extract", source_version=8, included_in_import=False,
        replay_loaded=False, replay_source_project="", replay_source_checkpoint="",
        options=[1, 8], phase="extract",
    )
    html = Environment(loader=FileSystemLoader(TEMPLATES_DIR)).get_template(
        "_version_panel.html"
    ).render(
        version_rows=[row], slug="demo", current_path="/store/demo/extract",
        allow_version_switching=False,
    )
    assert "v8" in html
    assert '<form class="version-restore-form"' not in html
    assert "Use this version" not in html


def test_normalization_summary_uses_linked_plain_language_cards_and_apply_controls():
    source = (TEMPLATES_DIR / "stages" / "normalize.html").read_text(encoding="utf-8")
    assert 'href="?status=has_code"' in source
    assert "Active claims with at least one normalized code" in source
    assert "Normalized field values across active claims" in source
    assert "New provisional mappings" in source
    assert "Claims awaiting vocabulary review" in source
    assert "Active claims needing technical repair" in source
    assert ">Human review</span>" not in source
    assert "Apply filters" in source

    find_source = (TEMPLATES_DIR / "stages" / "find.html").read_text(encoding="utf-8")
    assert 'id="apply-screening-flags"' not in find_source
    assert "toggle.addEventListener('change', syncNotes)" in find_source

    base_source = (TEMPLATES_DIR / "base.html").read_text(encoding="utf-8")
    assert ".screening-pending-note[hidden],.screening-audit-note[hidden]{display:none!important}" in base_source


def test_has_code_filter_matches_at_least_one_pico_code(tmp_path):
    store = tmp_path / "demo"
    seed_store(store)
    claim_path = store / "claims" / "c_1.json"
    claim = read_node(claim_path)
    claim.population.code = "P:1"
    write_node(claim, claim_path)
    state = load_state(store)

    at_least_one = _normalize_inventory(
        store, state, q="", status="has_code", page=1, page_size=25, slug="demo")
    fully_coded = _normalize_inventory(
        store, state, q="", status="coded", page=1, page_size=25, slug="demo")

    assert at_least_one["page_data"]["total"] == 1
    assert fully_coded["page_data"]["total"] == 0


def test_extract_workspace_has_tabs_and_back_to_top_control():
    source = (TEMPLATES_DIR / "stages" / "extract.html").read_text(encoding="utf-8")
    assert 'data-stage-tab="extract"' in source
    assert 'data-stage-tab="review"' in source
    assert 'data-stage-tab="fidelity"' in source
    assert 'data-stage-tab-panel="extract"' in source
    assert 'data-stage-tab-panel="review"' in source
    assert 'data-stage-tab-panel="fidelity"' in source
    assert 'class="back-to-top"' in source
    assert 'class="embed review-workspace-embed"' in source
    assert "content.scrollTo({ top: 0, behavior: 'smooth' })" in source
    assert "Search / Apply Filter" in source
    assert 'class="find-options extract-study-filters"' in source
    assert "Required first: Extract evidence." in source
    assert '/extract#extract' in source


def test_extract_workspace_shows_separate_extract_and_review_statuses():
    html = Environment(loader=FileSystemLoader(TEMPLATES_DIR)).get_template(
        "stages/extract.html"
    ).render(
        slug="demo", active="extract", demo_mode=False, warning=None,
        phase=SimpleNamespace(status=SimpleNamespace(value="done")),
        fidelity_phase=SimpleNamespace(status=SimpleNamespace(value="done")),
        review_summary=SimpleNamespace(human_review_required=37),
        summary=SimpleNamespace(studies=109, studies_with_claims=56, claims=1415,
                                read_errors=0),
        fidelity={"studies": []}, page_data={"items": [], "page": 1, "pages": 1,
                                             "total": 0},
        status_filter="all", q="", version_rows=[], imported_results=True,
        result=None, ingest_result=None, next_stage=None, review_html=None,
        demo_kind=None, replay_fidelity_ready=True, fidelity_result=None,
    )
    assert 'Extract</span><strong class="badge b-done">Complete' in html
    assert 'Review</span><strong class="badge b-running">Current' in html
    assert '<span>Extract evidence</span><span class="badge b-done">Complete' in html
    assert '<span>Review evidence</span><span class="badge b-running">Current' in html
    assert 'Abstract check</span><strong class="badge b-done">Complete' in html
    assert '<span>Abstract check</span><span class="badge b-done">Complete' in html


def test_mismatch_page_shows_active_version_as_static_provenance(app_client):
    client, stores_root, config_path = app_client
    store = stores_root / "demo"
    seed_store(store)

    client.post("/store/demo/mismatch", data={"threshold": "0.25"})
    client.post("/store/demo/mismatch", data={"threshold": "0.5"})

    r = client.get("/store/demo/mismatch")
    assert r.status_code == 200
    assert "Data versions in use" in r.text
    assert "v2" in r.text
    assert "2 recorded versions" in r.text
    assert '<form class="version-restore-form"' not in r.text
    assert "Use this version" not in r.text


def test_switching_version_from_stage_page_redirects_back_to_same_page(app_client):
    client, stores_root, config_path = app_client
    store = stores_root / "demo"
    seed_store(store)

    client.post("/store/demo/mismatch", data={"threshold": "0.25"})
    client.post("/store/demo/mismatch", data={"threshold": "0.5"})

    r = client.post("/store/demo/checkpoints/restore",
                    data={"phase": "mismatch", "version": "1", "next": "/store/demo/mismatch"},
                    follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"] == "/store/demo/mismatch"

    live_map = json.loads((store / "mismatch" / "map.json").read_text(encoding="utf-8"))
    assert live_map["threshold"] == 0.25

    r = client.get("/store/demo/mismatch")
    assert "Data versions in use" in r.text


def test_extract_page_shows_upstream_find_version(app_client, monkeypatch):
    client, stores_root, config_path = app_client
    store = stores_root / "demo"
    seed_store(store)
    config_path.write_text(json.dumps({"citation_verify_cmd": ["true"]}), encoding="utf-8")

    import living_evidence.tools.sources.pubmed as pm
    import living_evidence.tools.sources.clinicaltrials as ct
    import living_evidence.tools.pipeline.find_digest as fd
    monkeypatch.setattr(pm, "search_pubmed", lambda *a, **k: [])
    monkeypatch.setattr(ct, "search_clinicaltrials", lambda *a, **k: [])
    fake = {"accepted": 0, "queued": 0, "rejected": 0, "flagged": 0, "total": 0, "trials": 0}
    monkeypatch.setattr(fd, "run_find_digest", lambda *a, **k: fake)
    client.post("/store/demo/find", data={"query": "q", "retmax": "5"})

    r = client.get("/store/demo/extract")
    assert "Find (upstream)" in r.text
    assert "v1" in r.text


def test_restore_keeps_catalog_and_tracks_selected_version_separately(app_client):
    from living_evidence.tools.state.io import load_state
    from living_evidence.webapp.versioning import active_version, phase_versions
    client, stores_root, _ = app_client
    store = stores_root / "demo"
    seed_store(store)
    client.post("/store/demo/mismatch", data={"threshold": "0.25"})
    client.post("/store/demo/mismatch", data={"threshold": "0.5"})
    client.post("/store/demo/checkpoints/restore", data={"phase": "mismatch", "version": "1"})
    state = load_state(store)
    assert phase_versions(state, "mismatch") == [1, 2, 3]
    assert active_version(state, "mismatch") == 1
    page = client.get("/store/demo/mismatch").text
    assert "v1" in page
    assert "3 recorded versions" in page
    assert '<form class="version-restore-form"' not in page
    # Restore the safety snapshot, then the later analysis: neither is lost.
    client.post("/store/demo/checkpoints/restore", data={"phase": "mismatch", "version": "3"})
    assert json.loads((store / "mismatch" / "map.json").read_text())["threshold"] == .5
    client.post("/store/demo/checkpoints/restore", data={"phase": "mismatch", "version": "2"})
    assert active_version(load_state(store), "mismatch") == 2
    assert phase_versions(load_state(store), "mismatch") == [1, 2, 3, 4, 5]


def test_legacy_missing_catalog_is_visible_without_changing_live_state(app_client):
    from living_evidence.tools.state.io import load_state, save_state
    client, root, _ = app_client
    store = root / "demo"
    seed_store(store)
    client.post("/store/demo/mismatch", data={"threshold": ".25"})
    client.post("/store/demo/mismatch", data={"threshold": ".5"})
    state = load_state(store)
    state.checkpoints = []
    state.active_checkpoints = {}
    save_state(state, store)
    before = (store / "state.json").read_bytes()
    page = client.get("/store/demo/checkpoints")
    assert 'v1' in page.text and 'v2' in page.text
    page = client.get("/store/demo/mismatch")
    assert "2 recorded versions" in page.text
    assert '<form class="version-restore-form"' not in page.text
    assert "not yet run" in page.text  # lost legacy active pointer is not guessed
    assert (store / "state.json").read_bytes() == before
