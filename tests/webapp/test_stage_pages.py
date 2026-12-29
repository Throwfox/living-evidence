"""One test per thin wrapper stage page: GET renders the form, POST runs the
stage and records a checkpoint. LLM/network-backed stages (find, extract,
normalize, fidelity) monkeypatch the underlying run_* function exactly the
way tests/test_cli_state.py does for the CLI, since neither this page nor
that one should need real network/LLM access to prove the wiring works."""
import json
from pathlib import Path

from tests.webapp.conftest import seed_store
from living_evidence.tools.state.io import load_state, save_state
from living_evidence.tools.state.ledger import (
    Checkpoint, LineageEvent, PhaseState, PhaseStatus, Picos, Protocol,
)
from living_evidence.webapp.routes.stages import (
    _extract_next_stage, _papers, _question_display_parts, _save_unique_upload,
    _screening_reason_display,
)


def _seed(stores_root, slug="demo"):
    store = stores_root / slug
    seed_store(store)
    return store


def _state(store):
    return json.loads((store / "state.json").read_text(encoding="utf-8"))


def test_extract_next_stage_does_not_call_technical_failure_done():
    message = _extract_next_stage(
        "demo", {"needs_fulltext": [], "fulltext_errors": [{"study_id": "s_1"}]})[
            "message"]
    assert "Run Extract again" in message
    assert "Extract is done" not in message


def test_upload_path_sanitizes_name_and_never_overwrites(tmp_path):
    (tmp_path / "paper.pdf").write_bytes(b"first")
    (tmp_path / "paper-1.pdf").write_bytes(b"second")
    selected = _save_unique_upload(tmp_path, "../../paper.pdf", b"third")
    assert selected == tmp_path / "paper-2.pdf"
    assert (tmp_path / "paper.pdf").read_bytes() == b"first"
    assert selected.read_bytes() == b"third"


def test_mismatch_page_get_and_post(app_client):
    client, stores_root, config_path = app_client
    store = _seed(stores_root)

    r = client.get("/store/demo/mismatch")
    assert r.status_code == 200 and "Compare evidence" in r.text
    assert 'id="compare"' in r.text
    assert 'id="organize"' not in r.text
    assert "Saved canonical questions are loaded" not in r.text

    r = client.post("/store/demo/mismatch", data={"threshold": "0.25"})
    assert r.status_code == 200
    assert "Continue to the Evidence Dashboard" in r.text
    assert "Continue to Fidelity" not in r.text
    assert (store / "mismatch" / "map.json").exists()
    assert _state(store)["phases"]["mismatch"]["status"] == "done"
    assert len(_state(store)["checkpoints"]) == 1


def test_mismatch_page_presents_cluster_results_as_a_readable_table():
    source = (Path(__file__).parents[2] / "src" / "living_evidence" / "webapp"
              / "templates" / "stages" / "canonicalize.html").read_text(
                  encoding="utf-8")
    assert "Contributing results" not in source
    assert "Effect result" in source
    assert "95% CI" in source
    assert "Technical provenance" in source
    assert "cluster.comparison|tojson" in source


def test_canonicalize_page_get_and_post(app_client):
    client, stores_root, config_path = app_client
    store = _seed(stores_root)

    r = client.get("/store/demo/canonicalize")
    assert r.status_code == 200
    assert 'id="organize"' in r.text
    assert 'id="compare"' not in r.text

    r = client.post("/store/demo/canonicalize", data={
        "allow_incomplete": "true", "override_reason": "unit test fixture"})
    assert r.status_code == 200
    assert _state(store)["phases"]["aggregate"]["status"] == "done"


def test_question_display_parts_emphasize_operators_and_hide_human_suffix():
    parts = _question_display_parts(
        "glp1-ra-use vs non-glp1-ra-users → oral-cancer in adults-t2dm [human]")
    assert [part["text"] for part in parts if part["emphasis"]] == ["VS", "→", "IN"]
    assert "[human]" not in " ".join(str(part["text"]) for part in parts)


def test_synthesis_get_pages_render_as_separate_tabs(app_client):
    client, stores_root, _ = app_client
    _seed(stores_root)

    organize = client.get("/store/demo/canonicalize")
    assert organize.status_code == 200
    assert 'id="organize"' in organize.text
    assert 'id="compare"' not in organize.text

    compare = client.get("/store/demo/mismatch")
    assert compare.status_code == 200
    assert 'id="compare"' in compare.text
    assert 'id="organize"' not in compare.text


def test_canonicalize_web_blocks_without_normalization_completion(app_client):
    client, stores_root, _ = app_client
    _seed(stores_root)
    response = client.post("/store/demo/canonicalize", data={})
    assert response.status_code == 409
    assert "rerun Normalize" in response.json()["detail"]


def test_dashboard_page_get_and_post(app_client):
    client, stores_root, config_path = app_client
    store = _seed(stores_root)

    r = client.get("/store/demo/dashboard")
    assert r.status_code == 200

    r = client.post("/store/demo/dashboard", data={})
    assert r.status_code == 200
    assert (store / "dashboard.html").exists()


def test_find_page_get_and_post(app_client, monkeypatch):
    client, stores_root, config_path = app_client
    store = _seed(stores_root)
    config_path.write_text(json.dumps({"citation_verify_cmd": ["true"]}), encoding="utf-8")

    import living_evidence.tools.sources.pubmed as pm
    import living_evidence.tools.sources.clinicaltrials as ct
    import living_evidence.tools.pipeline.find_digest as fd
    monkeypatch.setattr(pm, "search_pubmed", lambda *a, **k: [])
    monkeypatch.setattr(ct, "search_clinicaltrials", lambda *a, **k: [])
    fake = {"accepted": 0, "queued": 0, "rejected": 0, "flagged": 0, "total": 0, "trials": 0}
    monkeypatch.setattr(fd, "run_find_digest", lambda *a, **k: fake)

    r = client.get("/store/demo/find")
    assert r.status_code == 200

    r = client.post("/store/demo/find", data={"query": "glp-1 cancer", "retmax": "25"})
    assert r.status_code == 200
    assert _state(store)["phases"]["find"]["status"] == "done"


def test_find_offline_demo_uses_only_local_samples_and_does_not_mutate_store(
        app_client, monkeypatch):
    client, stores_root, _ = app_client
    store = _seed(stores_root)
    state_before = (store / "state.json").read_bytes()
    files_before = {path.relative_to(store) for path in store.rglob("*") if path.is_file()}

    import living_evidence.tools.sources.pubmed as pubmed
    import living_evidence.tools.sources.clinicaltrials as clinicaltrials
    import living_evidence.tools.digest.gate as gate
    import living_evidence.tools.pipeline.find_digest as find_digest

    def unexpected_external_call(*args, **kwargs):
        raise AssertionError("offline demo must not call external services or the pipeline")

    monkeypatch.setattr(pubmed, "search_pubmed", unexpected_external_call)
    monkeypatch.setattr(clinicaltrials, "search_clinicaltrials", unexpected_external_call)
    monkeypatch.setattr(gate, "SubprocessGate", unexpected_external_call)
    monkeypatch.setattr(find_digest, "run_find_digest", unexpected_external_call)

    response = client.post("/store/demo/find", data={
        "query": "local demo query",
        "mode": "offline_demo",
    })

    assert response.status_code == 200
    assert "Offline demo" in response.text
    assert "synthetic sample data" in response.text
    assert "[DEMO] GLP-1 receptor agonists and cancer outcomes in adults" in response.text
    assert "DEMO-QUEUE-001" in response.text
    assert "Run offline demo" in response.text
    assert "queue decisions are disabled" in response.text
    assert "Accept study" not in response.text
    assert (store / "state.json").read_bytes() == state_before
    assert {path.relative_to(store) for path in store.rglob("*") if path.is_file()} == files_before


def test_extract_page_get_and_post(app_client, monkeypatch):
    client, stores_root, config_path = app_client
    store = _seed(stores_root)
    config_path.write_text(json.dumps({"openrouter_api_key": "k", "ncbi_api_key": "n"}), encoding="utf-8")

    import living_evidence.tools.pipeline.extract_run as er
    fake = {"studies_extracted": 1, "claims": 2, "flagged_claims": 0, "needs_fulltext": []}
    monkeypatch.setattr(er, "run_extract", lambda *a, **k: fake)
    import living_evidence.tools.fidelity.run as fr          # it runs by itself after extract
    monkeypatch.setattr(fr, "run_fidelity", lambda *a, **k: {"studies": 1, "unjudged": 1})

    r = client.get("/store/demo/extract")
    assert r.status_code == 200

    r = client.post("/store/demo/extract", data={})
    assert r.status_code == 200
    assert _state(store)["phases"]["extract"]["counts"]["claims"] == 2
    assert _state(store)["phases"]["fidelity"]["status"] == "done"
    assert "Extraction and its completeness check are complete" in r.text


def test_normalize_page_get_and_post(app_client, monkeypatch):
    client, stores_root, config_path = app_client
    store = _seed(stores_root)
    config_path.write_text(json.dumps({"openrouter_api_key": "k"}), encoding="utf-8")

    import living_evidence.tools.pipeline.normalize_run as nr
    fake = {"claims_coded": 1, "fields_coded": 1, "proposed_new": 0, "unmapped": 0, "needs_review": 0}
    monkeypatch.setattr(nr, "run_normalize", lambda *a, **k: fake)

    r = client.get("/store/demo/normalize")
    assert r.status_code == 200
    assert 'name="roles" value="primary" checked' in r.text
    assert 'name="roles" value="secondary" checked' in r.text
    assert "Secondary</span><strong>1</strong>" in r.text
    assert 'class="claim-filter-panel"' in r.text
    assert "Filter by text, normalization status and outcome role." in r.text
    assert r.text.count(">Search</button>") == 1
    assert 'class="claim-filter-submit"' in r.text
    assert "Apply filters" in r.text
    assert "<legend>Outcome role</legend>" not in r.text
    assert "Select one or more outcome roles." in r.text
    assert "Active claims with at least one normalized code" in r.text
    assert "New provisional mappings" in r.text
    assert "Claims awaiting vocabulary review" in r.text
    assert "Active claims needing technical repair" in r.text
    assert ">Human review</span>" not in r.text
    assert "PMID / DOI" in r.text
    assert "Source anchor" in r.text
    assert "Matched analysis cohort size" in r.text
    assert "Confounding control method" in r.text
    assert "Effect results" in r.text

    primary_only = client.get(
        "/store/demo/normalize?role_filter=1&roles=primary")
    assert primary_only.status_code == 200
    assert "0 claims" in primary_only.text
    assert 'name="roles" value="primary" checked' in primary_only.text
    assert 'name="roles" value="secondary" checked' not in primary_only.text

    secondary_only = client.get(
        "/store/demo/normalize?role_filter=1&roles=secondary")
    assert secondary_only.status_code == 200
    assert "1 claims" in secondary_only.text
    assert "S1" in secondary_only.text

    has_code = client.get("/store/demo/normalize?status=has_code")
    assert has_code.status_code == 200
    assert "0 claims" in has_code.text

    r = client.post("/store/demo/normalize", data={})
    assert r.status_code == 200
    assert _state(store)["phases"]["normalize"]["counts"]["claims_coded"] == 1


def test_screening_reason_display_separates_pending_work_from_audit_notes():
    assert _screening_reason_display("low confidence (0.82)")[0] == "pending"
    assert _screening_reason_display("unjudged (judge unreachable)")[0] == "pending"
    assert _screening_reason_display("reviewer disagreement (tiebreak)") == (
        "audit", "Initial reviewer disagreement resolved by tiebreaker")
    assert _screening_reason_display("preprint (not peer-reviewed)") == (
        "audit", "Preprint · accepted under the current protocol")


def test_paper_inventory_preserves_audit_notes_without_counting_them_pending(tmp_path):
    store = tmp_path / "store"
    seed_store(store)
    study_path = store / "studies" / "s_1.json"
    study = json.loads(study_path.read_text(encoding="utf-8"))
    study["needs_review"] = True
    study["review_reasons"] = [
        "low confidence (0.82)",
        "reviewer disagreement (tiebreak)",
        "preprint (not peer-reviewed)",
        "funding statement unavailable",
    ]
    study_path.write_text(json.dumps(study), encoding="utf-8")

    row = _papers(store, "studies")[0]
    assert row["screening_pending_reasons"] == ["low confidence (0.82)"]
    assert row["screening_audit_notes"] == [
        "Initial reviewer disagreement resolved by tiebreaker",
        "Preprint · accepted under the current protocol",
        "Screening complete · downstream metadata or extraction note recorded",
    ]
    assert row["downstream_review_reasons"] == ["funding statement unavailable"]


def test_find_screening_notes_follow_checkbox_and_use_workflow_semantics(app_client):
    client, stores_root, _ = app_client
    store = _seed(stores_root)
    study_path = store / "studies" / "s_1.json"
    study = json.loads(study_path.read_text(encoding="utf-8"))
    study["needs_review"] = True
    study["review_reasons"] = [
        "low confidence (0.82)",
        "reviewer disagreement (tiebreak)",
        "preprint (not peer-reviewed)",
        "funding statement unavailable",
    ]
    study_path.write_text(json.dumps(study), encoding="utf-8")

    page = client.get("/store/demo/find")
    assert page.status_code == 200
    assert 'id="show-screening-pending"' in page.text
    assert 'id="show-screening-audit"' in page.text
    assert 'id="apply-screening-flags"' not in page.text
    assert "Show pending screening review · 1 study" in page.text
    assert "Show completed/conditional notes · 1 study" in page.text
    assert "Screening decision requires attention: low confidence (0.82)" in page.text
    assert "Initial reviewer disagreement resolved by tiebreaker" in page.text
    assert "Preprint · accepted under the current protocol" in page.text
    assert "Screening complete · downstream metadata or extraction note recorded" in page.text
    assert 'class="find-audit-tag screening-audit-note"' in page.text
    assert "bindScreeningToggle('show-screening-pending', '.screening-pending-note')" in page.text
    assert "bindScreeningToggle('show-screening-audit', '.screening-audit-note')" in page.text


def test_imported_extract_and_normalize_results_are_browseable(app_client):
    client, stores_root, _ = app_client
    store = _seed(stores_root)
    claim_path = store / "claims" / "c_1.json"
    claim = json.loads(claim_path.read_text(encoding="utf-8"))
    for name, code in (("population", "P:1"), ("intervention", "I:1"),
                       ("outcome", "O:1")):
        claim[name]["code"] = code
    claim["code_status"] = "provisional"
    claim["proposal_refs"] = {"comparator": "proposal-1"}
    claim_path.write_text(json.dumps(claim), encoding="utf-8")
    study_path = store / "studies" / "s_1.json"
    study = json.loads(study_path.read_text(encoding="utf-8"))
    study["identifiers"] = {"pmid": "12345678", "doi": "10.1000/example"}
    study_path.write_text(json.dumps(study), encoding="utf-8")

    state = load_state(store)
    state.protocol = Protocol(
        research_question="Question", picos=Picos(outcome="Outcome"), scope_string="Scope")
    state.phases["extract"] = PhaseState(status=PhaseStatus.done, counts={"claims": 1})
    state.phases["normalize"] = PhaseState(status=PhaseStatus.blocked)
    state.checkpoints.append(Checkpoint(
        phase="normalize", version=1, timestamp="2026-10-24T00:00:00+00:00",
        counts={"technical_complete": True, "completion_gate_passed": False,
                "completion_gate_reasons": ["1 claim requires proposal adjudication"],
                "claims_coded": 1, "fields_coded": 3, "proposed_new": 1},
    ))
    state.active_checkpoints = {"normalize": 1}
    state.lineage.append(LineageEvent(
        date="2026-10-24T00:00:00+00:00", kind="checkpoint-bundle-import",
        detail=json.dumps({"source_phase": "normalize", "source_version": 8,
                           "next_stage": "normalize", "downstream_ready": False}),
    ))
    save_state(state, store)

    overview = client.get("/store/demo")
    extract = client.get("/store/demo/extract")
    normalize = client.get("/store/demo/normalize")

    assert overview.status_code == extract.status_code == normalize.status_code == 200
    # The project page follows the current pipeline and says where the project came from.
    assert "Next step" in overview.text and "Opened from a shared package" in overview.text
    assert "Imported extraction results" in extract.text
    assert "1 stored claims" not in extract.text
    assert "Normalization results" in normalize.text
    assert "technical run complete" in normalize.text
    assert "Optional vocabulary review" in normalize.text
    assert "1 claim requires proposal adjudication" in normalize.text
    assert "proposal-1" not in normalize.text
    assert "P:1" in normalize.text
    assert ">Search</button>" in normalize.text
    assert "PMID 12345678" in normalize.text
    assert "DOI 10.1000/example" in normalize.text
    assert client.get("/store/demo/normalize?q=12345678").status_code == 200
    assert "1 claims" in client.get("/store/demo/normalize?q=10.1000/example").text


def test_fidelity_page_get_and_post(app_client, monkeypatch):
    client, stores_root, config_path = app_client
    store = _seed(stores_root)

    import living_evidence.tools.fidelity.run as fr
    fake = {"studies": 1, "supported": 1, "overclaim": 0, "unsupported": 0,
            "caveat_omitted": 0, "unjudged": 0}
    monkeypatch.setattr(fr, "run_fidelity", lambda *a, **k: fake)

    r = client.get("/store/demo/fidelity")
    assert r.status_code == 200

    r = client.post("/store/demo/fidelity", data={})
    assert r.status_code == 200
    assert _state(store)["phases"]["fidelity"]["counts"]["studies"] == 1


def test_review_page_generate_and_import(app_client):
    client, stores_root, config_path = app_client
    store = _seed(stores_root)

    r = client.get("/store/demo/review")
    assert r.status_code == 200

    r = client.post("/store/demo/review/generate", follow_redirects=False)
    assert r.status_code == 303
    assert list(store.glob("review-*.html"))


def test_find_refuses_to_search_when_the_gate_cannot_start(app_client, monkeypatch, tmp_path):
    client, stores_root, config_path = app_client
    _seed(stores_root)
    config_path.write_text(json.dumps({
        "cite_verify_home": str(tmp_path / "not-installed"),
    }), encoding="utf-8")
    monkeypatch.delenv("CITE_VERIFY_HOME", raising=False)

    import living_evidence.tools.sources.pubmed as pm

    def forbidden(*_args, **_kwargs):
        raise AssertionError("nothing may run when the gate cannot start")

    monkeypatch.setattr(pm, "search_pubmed", forbidden)

    r = client.post("/store/demo/find", data={"query": "glp-1 cancer", "retmax": "25"})
    assert r.status_code == 400
    assert "citation gate cannot start" in r.text
