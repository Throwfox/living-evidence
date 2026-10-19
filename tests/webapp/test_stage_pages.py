"""One test per thin wrapper stage page: GET renders the form, POST runs the
stage and records a checkpoint. LLM/network-backed stages (find, extract,
normalize, fidelity) monkeypatch the underlying run_* function exactly the
way tests/test_cli_state.py does for the CLI, since neither this page nor
that one should need real network/LLM access to prove the wiring works."""
import json
import re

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
    assert r.status_code == 200 and "Run mismatch" in r.text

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

    r = client.post("/store/demo/find", data={"query": "glp-1 cancer", "retmax": "25"},
                    follow_redirects=False)
    assert r.status_code == 303  # runs as a background job; the page polls /progress
    assert client.app.state.jobs.wait("demo").error is None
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

    r = client.post("/store/demo/extract", data={}, follow_redirects=False)
    assert r.status_code == 303
    assert client.app.state.jobs.wait("demo").error is None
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


def test_find_page_prefills_embase_and_wos_queries_from_protocol(app_client):
    client, stores_root, config_path = app_client
    store = _seed(stores_root)
    state = _state(store)
    state["source_queries"] = {"embase": "'semaglutide'/exp", "wos": 'TS=("semaglutide")'}
    (store / "state.json").write_text(json.dumps(state), encoding="utf-8")

    page = client.get("/store/demo/find").text
    assert 'name="embase_query"' in page and 'name="wos_query"' in page
    assert "&#39;semaglutide&#39;/exp" in page or "'semaglutide'/exp" in page
    assert "TS=(&#34;semaglutide&#34;)" in page or 'TS=("semaglutide")' in page


def test_find_post_searches_extra_sources_and_shows_per_source_errors(app_client, monkeypatch):
    client, stores_root, config_path = app_client
    store = _seed(stores_root)
    config_path.write_text(json.dumps({"citation_verify_cmd": ["true"],
                                       "literature_search_home": str(stores_root / "lit")}),
                           encoding="utf-8")
    import living_evidence.tools.sources.pubmed as pm
    import living_evidence.tools.sources.clinicaltrials as ct
    import living_evidence.tools.pipeline.find_digest as fd
    import living_evidence.tools.sources.literature_search_sources as lss
    monkeypatch.setattr(pm, "search_pubmed", lambda *a, **k: [])
    monkeypatch.setattr(ct, "search_clinicaltrials", lambda *a, **k: [])
    fake = {"accepted": 0, "queued": 0, "rejected": 0, "flagged": 0, "total": 0, "trials": 0}
    monkeypatch.setattr(fd, "run_find_digest", lambda *a, **k: dict(fake))
    asked = {}

    def fake_fetch(queries, *, home, retmax, **kw):
        asked.update(queries)
        return [], {"embase": 0, "wos": 0}, {"embase": "AUTH_FAIL (embase): HTTP 401: Invalid API Key"}

    monkeypatch.setattr(lss, "fetch_extra_records", fake_fetch)

    r = client.post("/store/demo/find", data={"query": "glp-1 cancer", "retmax": "25",
                                              "embase_query": "'glp 1'/exp", "wos_query": 'TS=("glp-1")'},
                    follow_redirects=False)
    assert r.status_code == 303
    assert client.app.state.jobs.wait("demo").error is None
    r = client.get("/store/demo/find")
    assert asked == {"embase": "'glp 1'/exp", "wos": 'TS=("glp-1")'}
    assert "AUTH_FAIL (embase)" in r.text
    assert _state(store)["source_queries"] == {"embase": "'glp 1'/exp", "wos": 'TS=("glp-1")'}  # remembered


def test_find_page_shows_saved_queries_for_sources_find_does_not_search(app_client):
    client, stores_root, config_path = app_client
    store = _seed(stores_root)
    state = _state(store)
    state["source_queries"] = {"medline": "(x) AND medline[sb]", "scopus": "TITLE-ABS-KEY(x)"}
    (store / "state.json").write_text(json.dumps(state), encoding="utf-8")

    page = client.get("/store/demo/find").text
    assert "TITLE-ABS-KEY(x)" in page and "medline[sb]" in page
    assert 'name="scopus_query"' not in page and 'name="medline_query"' not in page   # shown, not searched
    assert "not searched by Find" in page


def test_find_post_keeps_saved_queries_for_sources_find_does_not_search(app_client, monkeypatch):
    client, stores_root, config_path = app_client
    store = _seed(stores_root)
    state = _state(store)
    state["source_queries"] = {"scopus": "TITLE-ABS-KEY(x)", "wos": "TS=(old)"}
    (store / "state.json").write_text(json.dumps(state), encoding="utf-8")
    config_path.write_text(json.dumps({"citation_verify_cmd": ["true"]}), encoding="utf-8")
    import living_evidence.tools.sources.pubmed as pm
    import living_evidence.tools.sources.clinicaltrials as ct
    import living_evidence.tools.pipeline.find_digest as fd
    import living_evidence.tools.sources.literature_search_sources as lss
    monkeypatch.setattr(pm, "search_pubmed", lambda *a, **k: [])
    monkeypatch.setattr(ct, "search_clinicaltrials", lambda *a, **k: [])
    fake = {"accepted": 0, "queued": 0, "rejected": 0, "flagged": 0, "total": 0, "trials": 0}
    monkeypatch.setattr(fd, "run_find_digest", lambda *a, **k: dict(fake))
    monkeypatch.setattr(lss, "fetch_extra_records", lambda q, **k: ([], {}, {}))

    client.post("/store/demo/find", data={"query": "q", "retmax": "5", "embase_query": "'e'/exp", "wos_query": ""},
                follow_redirects=False)
    client.app.state.jobs.wait("demo")
    # embase set, wos cleared (blank box = skip it), scopus untouched
    assert _state(store)["source_queries"] == {"scopus": "TITLE-ABS-KEY(x)", "embase": "'e'/exp"}


# ---- choosing which databases Find searches -----------------------------------

def _fake_find_sources(monkeypatch, config_path):
    config_path.write_text(json.dumps({"citation_verify_cmd": ["true"]}), encoding="utf-8")
    import living_evidence.tools.sources.pubmed as pm
    import living_evidence.tools.sources.clinicaltrials as ct
    import living_evidence.tools.pipeline.find_digest as fd
    import living_evidence.tools.sources.literature_search_sources as lss
    called = {"pubmed": 0, "clinicaltrials": 0, "extra": None}

    def fake_pubmed(*a, **k):
        called["pubmed"] += 1
        return []

    def fake_ct(*a, **k):
        called["clinicaltrials"] += 1
        return []

    def fake_extra(queries, **k):
        called["extra"] = dict(queries)
        return [], {k: 0 for k, q in queries.items() if q}, {}

    monkeypatch.setattr(pm, "search_pubmed", fake_pubmed)
    monkeypatch.setattr(ct, "search_clinicaltrials", fake_ct)
    monkeypatch.setattr(lss, "fetch_extra_records", fake_extra)
    fake = {"accepted": 0, "queued": 0, "rejected": 0, "flagged": 0, "total": 0, "trials": 0}
    monkeypatch.setattr(fd, "run_find_digest", lambda *a, **k: dict(fake))
    return called


def test_find_page_offers_database_checkboxes_with_saved_queries_preticked(app_client):
    client, stores_root, _ = app_client
    store = _seed(stores_root)
    state = _state(store)
    state["source_queries"] = {"embase": "'x'/exp"}
    (store / "state.json").write_text(json.dumps(state), encoding="utf-8")
    page = client.get("/store/demo/find").text
    for db in ("pubmed", "clinicaltrials", "embase", "wos"):
        assert f'name="databases" value="{db}"' in page
    ticked = re.findall(r'value="(\w+)" data-db-toggle="\w+"\s+checked', page)
    assert ticked == ["pubmed", "clinicaltrials", "embase"]       # wos has no query yet


def test_find_searches_only_the_ticked_databases_and_remembers_them(app_client, monkeypatch):
    client, stores_root, config_path = app_client
    store = _seed(stores_root)
    called = _fake_find_sources(monkeypatch, config_path)
    r = client.post("/store/demo/find", data={
        "databases_submitted": "1", "databases": ["embase"], "query": "pubmed q",
        "embase_query": "'e'/exp", "wos_query": "TS=(w)"}, follow_redirects=False)
    assert r.status_code == 303
    assert client.app.state.jobs.wait("demo").error is None
    assert called["pubmed"] == 0 and called["clinicaltrials"] == 0
    assert called["extra"] == {"embase": "'e'/exp", "wos": ""}      # WoS unticked: not searched
    state = _state(store)
    assert state["find_databases"] == ["embase"]
    assert state["source_queries"]["wos"] == "TS=(w)"                # its query is still kept
    ticked = re.findall(r'value="(\w+)" data-db-toggle="\w+"\s+checked', client.get("/store/demo/find").text)
    assert ticked == ["embase"]


def test_find_refuses_an_empty_selection_or_a_ticked_database_without_a_query(app_client, monkeypatch):
    client, stores_root, config_path = app_client
    _seed(stores_root)
    called = _fake_find_sources(monkeypatch, config_path)
    r = client.post("/store/demo/find", data={"databases_submitted": "1", "query": "q"},
                    follow_redirects=False)
    assert r.status_code == 303 and "Select%20at%20least%20one%20database" in r.headers["location"]
    r = client.post("/store/demo/find", data={"databases_submitted": "1", "databases": ["pubmed", "wos"],
                                              "query": "q", "wos_query": " "}, follow_redirects=False)
    assert "Web%20of%20Science%20is%20selected%20but%20has%20no%20query" in r.headers["location"]
    assert client.app.state.jobs.get("demo") is None and called["pubmed"] == 0   # nothing ran
