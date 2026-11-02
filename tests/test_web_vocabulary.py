import json

import pytest
from fastapi import HTTPException
from starlette.requests import Request

from living_evidence.tools.normalize.governance import vocabulary_identity
from living_evidence.tools.normalize.vocab import VOCAB_ROOT
from living_evidence.tools.schema.mdio import write_node
from living_evidence.tools.schema.models import Claim, Facet, Finding
from living_evidence.tools.state.io import save_state
from living_evidence.tools.state.ledger import new_state
from living_evidence.webapp.app import create_app
from living_evidence.webapp.routes import stages


def _request(app, path: str, *, user: dict | None = None,
             method: str = "POST") -> Request:
    scope = {
        "type": "http", "http_version": "1.1", "scheme": "http",
        "method": method, "path": path, "raw_path": path.encode(),
        "query_string": b"", "headers": [], "client": ("test", 1),
        "server": ("test", 80), "app": app,
    }
    request = Request(scope)
    request.state.user = user
    return request


def test_vocabulary_review_records_reviewer_and_previews_release(tmp_path):
    stores = tmp_path / "stores"
    store = stores / "project"
    (store / "claims").mkdir(parents=True)
    save_state(new_state(str(store), now="2026-10-27T00:00:00+00:00"), store)
    proposal_id = "p_web_review"
    write_node(Claim(
        claim_id="c1", study_id="s1", frame="PICO",
        population=Facet(label="Adults"), intervention=Facet(label="GLP-1 RA"),
        outcome=Facet(label="Unit test outcome"),
        finding=Finding(direction="increase"),
        proposal_refs={"outcome": proposal_id},
    ), store / "claims" / "c_1.json")
    pool_dir = store / "_audit" / "proposal-pools"
    pool_dir.mkdir(parents=True)
    entry = {
        "code": "unit-test-web-vocabulary-outcome",
        "label": "Unit test Web vocabulary outcome",
        "synonyms": [], "status": "provisional",
    }
    (pool_dir / "source.json").write_text(json.dumps({
        "schema_version": 1, "pool_id": "source",
        "base_vocabulary": vocabulary_identity(VOCAB_ROOT),
        "records": {proposal_id: {
            "proposal_id": proposal_id, "status": "review_pending",
            "dimension": "outcomes", "source_labels": ["Unit test outcome"],
            "entry": entry, "decision_identity": {"backend": "unit-test"},
        }},
    }), encoding="utf-8")
    app = create_app(
        str(stores), str(tmp_path / "config.json"), str(tmp_path / "bundles"),
        auth_enabled=False)
    user = {"name": "Reviewer A", "email": "reviewer@example.org", "role": "reviewer"}

    inventory = stages._vocabulary_inventory(store)
    assert inventory["proposal_count"] == 1
    assert inventory["proposal_references"] == 1
    assert inventory["affected_claim_count"] == 1
    assert inventory["unique_term_role_count"] == 1

    legacy_draft = stages._vocabulary_draft_path(store)
    legacy_draft.parent.mkdir(parents=True, exist_ok=True)
    legacy_draft.write_text(json.dumps({"decisions": {proposal_id: {
        "action": "defer", "reviewer": "Legacy reviewer",
        "rationale": "Legacy draft without a structured entry",
    }}}), encoding="utf-8")
    legacy_page = stages.vocabulary_page(
        _request(app, "/store/project/vocabulary", user=user, method="GET"),
        "project",
    )
    assert legacy_page.status_code == 200
    legacy_html = legacy_page.body.decode("utf-8")
    assert "Legacy reviewer" in legacy_html
    assert "Active proposal records" in legacy_html
    assert "Distinct review groups by term and PICO role" in legacy_html
    assert "Unit test Web vocabulary outcome" in legacy_html
    assert "Proposal ID:" in legacy_html
    assert "Optional governance" in legacy_html

    response = stages.vocabulary_decision(
        _request(app, "/store/project/vocabulary/decision", user=user), "project",
        proposal_id=proposal_id, action="publish", code=entry["code"],
        label=entry["label"], synonyms="", rationale="Approved in unit test")
    assert response.status_code == 303
    drafts = json.loads(stages._vocabulary_draft_path(store).read_text(encoding="utf-8"))
    assert drafts["decisions"][proposal_id]["reviewer"] == "Reviewer A"

    before_identity = vocabulary_identity(VOCAB_ROOT)
    preview = stages.vocabulary_publish(
        _request(app, "/store/project/vocabulary/publish", user=user),
        "project", mode="preview")
    body = preview.body.decode("utf-8")
    assert "Release preview" in body
    assert '"published": 1' in body
    assert vocabulary_identity(VOCAB_ROOT) == before_identity


def test_vocabulary_missing_record_uses_readable_claim_field_and_blocks_decision(tmp_path):
    stores = tmp_path / "stores"
    store = stores / "project"
    (store / "claims").mkdir(parents=True)
    save_state(new_state(str(store), now="2026-10-27T00:00:00+00:00"), store)
    proposal_id = "p_missing_audit_record"
    write_node(Claim(
        claim_id="c1", study_id="s1", frame="PICO",
        population=Facet(label="Adults"), intervention=Facet(label="GLP-1 RA"),
        outcome=Facet(label="Readable source outcome", code="temporary-outcome-code"),
        finding=Finding(direction="increase"),
        proposal_refs={"outcome": proposal_id},
    ), store / "claims" / "c_1.json")
    app = create_app(
        str(stores), str(tmp_path / "config.json"), str(tmp_path / "bundles"),
        auth_enabled=False)

    inventory = stages._vocabulary_inventory(store)
    row = inventory["proposals"][0]
    assert row["label"] == "Readable source outcome"
    assert row["dimension"] == "outcomes"
    assert row["code"] == "temporary-outcome-code"
    assert row["record_available"] is False
    assert inventory["missing_records"] == 1

    page = stages.vocabulary_page(
        _request(app, "/store/project/vocabulary", method="GET"), "project")
    html = page.body.decode("utf-8")
    assert "Readable source outcome" in html
    assert "Restore review records before recording decisions" in html
    assert "Lineage restoration required" in html

    with pytest.raises(HTTPException) as exc:
        stages.vocabulary_decision(
            _request(app, "/store/project/vocabulary/decision"), "project",
            proposal_id=proposal_id, action="defer", code="", label="",
            synonyms="", rationale="Wait")
    assert exc.value.status_code == 409
