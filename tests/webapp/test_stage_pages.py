"""One test per thin wrapper stage page: GET renders the form, POST runs the
stage and records a checkpoint. LLM/network-backed stages (find, extract,
normalize, fidelity) monkeypatch the underlying run_* function exactly the
way tests/test_cli_state.py does for the CLI, since neither this page nor
that one should need real network/LLM access to prove the wiring works."""
import json

from tests.webapp.conftest import seed_store
from living_evidence.webapp.routes.stages import (
    _extract_next_stage, _save_unique_upload,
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
    assert "retry Extract" in message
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
    assert r.status_code == 200 and "Run comparison" in r.text

    r = client.post("/store/demo/mismatch", data={"threshold": "0.25"})
    assert r.status_code == 200
    assert (store / "mismatch" / "map.json").exists()
    assert _state(store)["phases"]["mismatch"]["status"] == "done"
    assert len(_state(store)["checkpoints"]) == 1


def test_canonicalize_page_get_and_post(app_client):
    client, stores_root, config_path = app_client
    store = _seed(stores_root)

    r = client.get("/store/demo/canonicalize")
    assert r.status_code == 200

    r = client.post("/store/demo/canonicalize", data={
        "allow_incomplete": "true", "override_reason": "unit test fixture"})
    assert r.status_code == 200
    assert _state(store)["phases"]["aggregate"]["status"] == "done"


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

    r = client.get("/store/demo/extract")
    assert r.status_code == 200

    r = client.post("/store/demo/extract", data={})
    assert r.status_code == 200
    assert _state(store)["phases"]["extract"]["counts"]["claims"] == 2


def test_normalize_page_get_and_post(app_client, monkeypatch):
    client, stores_root, config_path = app_client
    store = _seed(stores_root)
    config_path.write_text(json.dumps({"openrouter_api_key": "k"}), encoding="utf-8")

    import living_evidence.tools.pipeline.normalize_run as nr
    fake = {"claims_coded": 1, "fields_coded": 1, "proposed_new": 0, "unmapped": 0, "needs_review": 0}
    monkeypatch.setattr(nr, "run_normalize", lambda *a, **k: fake)

    r = client.get("/store/demo/normalize")
    assert r.status_code == 200

    r = client.post("/store/demo/normalize", data={})
    assert r.status_code == 200
    assert _state(store)["phases"]["normalize"]["counts"]["claims_coded"] == 1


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


def test_normalize_explains_saved_tasks_and_stale_report(app_client):
    from living_evidence.tools.normalize.resilience import claims_fingerprint
    client, stores_root, _ = app_client
    store = _seed(stores_root)
    report = {
        "claims_fingerprint": claims_fingerprint(store),
        "completion_gate": {"passed": False, "reasons": ["semantic review needed"]},
        "technical_completion": {"incomplete_fields": 3},
        "synthesis_readiness": {"protocol_specific_claims": 2, "ready_claims": 0,
            "failures": [
                {"claim_id": "c_one", "required_fields_not_coded": ["population"]},
                {"claim_id": "c_two", "semantic_review_required_fields": ["outcome"]},
            ]},
    }
    path = store / "normalization-completion.json"
    path.write_text(json.dumps(report))
    before = path.read_bytes()
    response = client.get("/store/demo/normalize?checked=true")
    assert response.status_code == 200
    assert "1 claims" in response.text and "3 fields" in response.text
    assert "semantic review needed" in response.text
    assert "No models were run" in response.text
    assert path.read_bytes() == before
    report["claims_fingerprint"] = "stale"
    path.write_text(json.dumps(report))
    response = client.get("/store/demo/normalize")
    assert "claims changed after Normalize" in response.text
    assert "Continue to organize questions" not in response.text


def test_normalize_first_run_shows_start_instead_of_results(app_client):
    client, stores_root, _ = app_client
    _seed(stores_root)
    response = client.get('/store/demo/normalize')
    assert response.status_code == 200
    assert 'Start terminology matching' in response.text
    assert 'No terminology results yet' in response.text
    assert 'Saved terminology results loaded' not in response.text
    assert 'Need to update results?' not in response.text
    assert 'Advanced settings for the next run' in response.text
