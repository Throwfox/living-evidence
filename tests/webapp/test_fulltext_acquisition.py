"""Full-text acquisition stays separate from model-backed extraction."""
import json

import pytest

from tests.webapp.conftest import seed_store
from living_evidence.tools.schema.mdio import write_node
from living_evidence.tools.schema.models import Study, VenueType
from living_evidence.tools.state.io import load_state, save_state
from living_evidence.tools.state.ledger import PhaseState, PhaseStatus
from living_evidence.webapp.routes.stages import _fulltext_inventory


def _forbid(*_args, **_kwargs):
    raise AssertionError("Acquiring full text must not invoke extraction or fidelity")


@pytest.mark.parametrize("extract_status", [PhaseStatus.pending, PhaseStatus.done])
def test_acquire_without_model_key_keeps_extraction_and_review_state(
        app_client, monkeypatch, extract_status):
    client, stores_root, config_path = app_client
    store = stores_root / "demo"
    seed_store(store)
    config_path.write_text(json.dumps({"ncbi_api_key": "test-ncbi"}), encoding="utf-8")
    state = load_state(store)
    state.phases["extract"] = PhaseState(status=extract_status, last_run="2026-11-01",
                                          counts={"claims": 7})
    state.phases["review"] = PhaseState(status=PhaseStatus.pending)
    save_state(state, store)
    before_claims = {p.name: p.read_bytes() for p in (store / "claims").glob("*.json")}
    result = {
        "studies_total": 1, "fulltext_verified": 0, "newly_acquired": 0,
        "pending_extraction": 0, "run_id": "acquire-test", "selected_study_ids": None,
        "needs_fulltext": [{"study_id": "s_1", "disposition": "tdm_only"}],
        "fulltext_errors": [], "fulltext_recovery_disposition_counts": {"tdm_only": 1},
        "fulltext_resolutions": [{"study_id": "s_1", "extraction_allowed": False,
                                   "disposition": "tdm_only", "observed_dispositions": ["tdm_only"]}],
    }
    seen = {}

    def acquire(path, **kwargs):
        seen.update(kwargs)
        assert path == store
        (store / "fulltext").mkdir(exist_ok=True)
        (store / "fulltext" / "acquisition.json").write_text(json.dumps(result), encoding="utf-8")
        return result

    import living_evidence.tools.pipeline.extract_run as er
    import living_evidence.webapp.routes.stages as stages
    from living_evidence.tools.sources import doi_oa, pmc_cloud, pubmed
    monkeypatch.setattr(er, "run_acquire_fulltext", acquire)
    monkeypatch.setattr(er, "run_extract", _forbid)
    monkeypatch.setattr(stages, "_run_extract", _forbid)
    monkeypatch.setattr(stages, "_run_fidelity_after_extract", _forbid)

    response = client.post("/store/demo/extract/acquire")
    assert response.status_code == 200
    assert "TDM-only source" in response.text
    assert seen["fetch"] is pubmed._default_fetch
    assert seen["openalex_fetch"] is doi_oa._default_fetch
    assert seen["pmc_cloud_fetch"] is pmc_cloud._default_fetch
    assert seen["unpaywall_email"] is None
    assert seen["api_key"] == "test-ncbi"
    after = load_state(store)
    assert after.phases["extract"].status == extract_status
    assert after.phases["extract"].last_run == "2026-11-01"
    assert after.phases["extract"].counts["claims"] == 7
    assert after.phases["review"] == state.phases["review"]
    assert after.phases.get("fidelity") == state.phases.get("fidelity")
    assert after.lineage[-1].kind == "fulltext_acquisition"
    assert after.checkpoints == state.checkpoints
    assert {p.name: p.read_bytes() for p in (store / "claims").glob("*.json")} == before_claims


def test_source_inventory_combines_index_and_latest_subset_with_all_tdm_results(app_client):
    client, stores_root, _ = app_client
    store = stores_root / "demo"
    seed_store(store)
    for sid in ("s_2", "s_3"):
        write_node(Study(study_id=sid, title=f"Study {sid}",
                         venue_type=VenueType.peer_reviewed_journal),
                   store / "studies" / f"{sid}.json")
    fulltext = store / "fulltext"
    fulltext.mkdir()
    (fulltext / "s_2.txt").write_text("Saved verified source", encoding="utf-8")
    (fulltext / "index.json").write_text(json.dumps({
        "s_2": {"active_path": "s_2.txt", "identity": {"extraction_allowed": True},
                "extraction_pending": True},
        "s_3": {"active_path": "missing.txt", "identity": {"extraction_allowed": True}},
    }), encoding="utf-8")
    (fulltext / "acquisition.json").write_text(json.dumps({
        "studies_total": 1, "selected_study_ids": ["s_1"],
        "fulltext_resolutions": [{
            "study_id": "s_1", "extraction_allowed": False,
            "disposition": "transient_error",
            "observed_dispositions": ["transient_error", "tdm_only", "not_found"],
            "source_dispositions": {"pmc_cloud": ["tdm_only"],
                                    "openalex": ["transient_error"], "pmc": ["not_found"]},
        }],
    }), encoding="utf-8")

    inventory = _fulltext_inventory(store)
    assert (inventory["studies"], inventory["available"], inventory["missing"]) == (3, 1, 2)
    assert inventory["pending_extraction"] == 1
    page = client.get("/store/demo/extract")
    assert page.status_code == 200
    assert "TDM-only source" in page.text and "Temporary retrieval failure" in page.text
    assert "pmc cloud: TDM-only source" in page.text
    assert "openalex: Temporary retrieval failure" in page.text
    assert "Previously recorded source file is missing" in page.text
    assert "latest retrieval checked 1 of 3 studies" in page.text
    assert 'action="/store/demo/extract/acquire"' in page.text
    assert "Find full text" in page.text and "Upload an available PDF" in page.text
    assert "drop PDFs" not in page.text


def test_extract_explicitly_enables_openalex_without_unpaywall_email(app_client, monkeypatch):
    client, stores_root, config_path = app_client
    store = stores_root / "demo"
    seed_store(store)
    config_path.write_text(json.dumps({"openrouter_api_key": "test", "verify": {"enabled": False}}),
                           encoding="utf-8")
    import living_evidence.tools.pipeline.extract_run as er
    import living_evidence.webapp.routes.stages as stages
    from living_evidence.tools.sources import doi_oa
    seen = {}

    def extract(*_args, **kwargs):
        seen.update(kwargs)
        return {"studies_extracted": 0, "claims": 0, "needs_fulltext": [], "fulltext_errors": []}

    monkeypatch.setattr(er, "run_extract", extract)
    monkeypatch.setattr(stages, "_run_fidelity_after_extract",
                        lambda *_args: (load_state(store), None, None))
    response = client.post("/store/demo/extract")
    assert response.status_code == 200
    assert seen["openalex_fetch"] is doi_oa._default_fetch
    assert seen["unpaywall_email"] is None


def test_inventory_prefers_current_pending_flag_and_preserves_recorded_failure(app_client):
    _, stores_root, _ = app_client
    store = stores_root / "demo"
    seed_store(store)
    fulltext = store / "fulltext"
    fulltext.mkdir()
    source = fulltext / "s_1.txt"
    source.write_text("Saved source", encoding="utf-8")
    (fulltext / "index.json").write_text(json.dumps({
        "s_1": {"active_path": "s_1.txt", "identity": {"extraction_allowed": True},
                "extraction_pending": False},
    }), encoding="utf-8")
    receipt = {"fulltext_resolutions": [{
        "study_id": "s_1", "extraction_allowed": True,
        "source_path": str(source), "requires_reextract": True,
    }]}
    inventory = _fulltext_inventory(store, receipt_override=receipt)
    assert inventory["available"] == 1 and inventory["pending_extraction"] == 0

    receipt["fulltext_resolutions"][0].update({
        "extraction_allowed": False, "disposition": "transient_error",
        "observed_dispositions": ["transient_error", "tdm_only"],
    })
    inventory = _fulltext_inventory(store, receipt_override=receipt)
    assert inventory["available"] == 0
    assert set(inventory["missing_studies"][0]["reasons"]) == {
        "Temporary retrieval failure", "TDM-only source",
    }


def test_latest_source_status_survives_old_receipt_and_stale_response(app_client):
    client, stores_root, _ = app_client
    store = stores_root / "demo"
    seed_store(store)
    fulltext = store / "fulltext"
    fulltext.mkdir()
    (fulltext / "s_1.txt").write_text("Verified source", encoding="utf-8")
    (fulltext / "index.json").write_text(json.dumps({
        "s_1": {"active_path": "s_1.txt", "identity": {"extraction_allowed": True},
                "extraction_pending": False},
    }), encoding="utf-8")
    failure = {"study_id": "s_1", "extraction_allowed": False,
               "disposition": "tdm_only", "observed_dispositions": ["tdm_only"],
               "checked_at": "2026-11-27T08:00:00Z"}
    (fulltext / "acquisition.json").write_text(json.dumps({
        "fulltext_resolutions": [failure],
    }), encoding="utf-8")
    (fulltext / "status.json").write_text(json.dumps({
        "schema_version": 1, "studies": {"s_1": {
            "study_id": "s_1", "extraction_allowed": True,
            "source_path": "s_1.txt", "checked_at": "2026-11-27T09:00:00+00:00",
            "checked_run_id": "extract-later", "disposition": "verified",
        }},
    }), encoding="utf-8")

    assert _fulltext_inventory(store)["available"] == 1
    page = client.get("/store/demo/extract")
    assert page.status_code == 200
    assert "TDM-only source" not in page.text
    assert "Each study shows its latest saved source check" in page.text
    assert _fulltext_inventory(store, receipt_override={
        "fulltext_resolutions": [failure],
    })["available"] == 1
    # A genuinely later failed check must still block the indexed source.
    later = {**failure, "checked_at": "2026-11-27T10:00:00Z"}
    inventory = _fulltext_inventory(store, receipt_override={"fulltext_resolutions": [later]})
    assert inventory["available"] == 0
    assert inventory["missing_studies"][0]["checked_at"] == "2026-11-27 10:00 UTC"


def test_subset_source_status_keeps_other_studies_diagnostics(app_client):
    client, stores_root, _ = app_client
    store = stores_root / "demo"
    seed_store(store)
    write_node(Study(study_id="s_2", title="Second study",
                     venue_type=VenueType.peer_reviewed_journal),
               store / "studies/s_2.json")
    fulltext = store / "fulltext"
    fulltext.mkdir()
    first_failure = {
        "study_id": "s_1", "extraction_allowed": False,
        "disposition": "transient_error", "checked_at": "2026-11-26T08:00:00Z",
        "observed_dispositions": ["transient_error", "tdm_only"],
        "source_dispositions": {"pmc_cloud": ["tdm_only"], "openalex": ["transient_error"]},
    }
    second_failure = {"study_id": "s_2", "extraction_allowed": False,
                      "disposition": "not_found", "checked_at": "2026-11-27T08:00:00Z"}
    (fulltext / "status.json").write_text(json.dumps({
        "schema_version": 1, "studies": {"s_1": first_failure, "s_2": second_failure},
    }), encoding="utf-8")
    (fulltext / "acquisition.json").write_text(json.dumps({
        "selected_study_ids": ["s_2"], "fulltext_resolutions": [second_failure],
    }), encoding="utf-8")

    page = client.get("/store/demo/extract")
    assert page.status_code == 200
    assert "pmc cloud: TDM-only source" in page.text
    assert "openalex: Temporary retrieval failure" in page.text
    assert "No available source found" in page.text
    (fulltext / "s_2.txt").write_text("Newly verified source", encoding="utf-8")
    latest_subset = {"selected_study_ids": ["s_2"], "fulltext_resolutions": [{
        "study_id": "s_2", "extraction_allowed": True, "source_path": "s_2.txt",
        "checked_at": "2026-11-27T09:00:00Z", "requires_reextract": True,
    }]}
    inventory = _fulltext_inventory(store, receipt_override=latest_subset)
    assert (inventory["studies"], inventory["available"], inventory["missing"]) == (2, 1, 1)
    assert inventory["checked_studies"] == 1 and inventory["selected_studies_only"]
    assert inventory["missing_studies"][0]["study_id"] == "s_1"
    assert set(inventory["missing_studies"][0]["reasons"]) == {
        "Temporary retrieval failure", "TDM-only source",
    }
