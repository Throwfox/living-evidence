import json
import re


def _form_fields(html: str) -> dict:
    """Simulate what a browser actually submits: hidden inputs AND textarea
    content (a regex over just <input hidden> tags misses editable fields)."""
    fields = dict(re.findall(r'<input type="hidden" name="([^"]+)" value="([^"]*)">', html))
    fields.update(re.findall(r'<textarea name="([^"]+)"[^>]*>([^<]*)</textarea>', html))
    return fields


PROTOCOL_JSON = {
    "research_question": "Does drug X affect outcome Y?",
    "picos": {"population": "adults with condition Z", "intervention": "drug X",
             "comparator": "placebo", "outcome": "outcome Y", "study_design": "RCT"},
    "inclusion": ["real rule 1", "real rule 2"],
    "exclusion": ["real exclusion 1"],
    "scope_string": "the real scope paragraph",
}


def test_import_pasted_json_skips_to_query_step_with_fields_filled(app_client):
    client, stores_root, config_path = app_client
    client.post("/stores", data={"slug": "demo"})

    r = client.post("/store/demo/protocol/import", data={"json_text": json.dumps(PROTOCOL_JSON)})
    assert r.status_code == 200
    assert "Search query" in r.text  # landed on the query step
    assert 'value="adults with condition Z"' in r.text  # PICO carried forward as hidden fields


def test_import_then_criteria_step_shows_imported_values_not_a_fresh_draft(app_client):
    client, stores_root, config_path = app_client
    client.post("/stores", data={"slug": "demo"})

    r = client.post("/store/demo/protocol/import", data={"json_text": json.dumps(PROTOCOL_JSON)})
    # simulate submitting the query step as-is (carrying every field forward)
    fields = _form_fields(r.text)
    fields["step"] = "query"
    r = client.post("/store/demo/protocol", data=fields)
    assert "real rule 1" in r.text and "real exclusion 1" in r.text and "the real scope paragraph" in r.text


def test_import_then_confirm_persists_the_imported_protocol(app_client):
    client, stores_root, config_path = app_client
    client.post("/stores", data={"slug": "demo"})

    r = client.post("/store/demo/protocol/import", data={"json_text": json.dumps(PROTOCOL_JSON)})
    fields = _form_fields(r.text)
    fields["step"] = "query"
    r = client.post("/store/demo/protocol", data=fields)
    fields = _form_fields(r.text)
    fields["step"] = "criteria"
    r = client.post("/store/demo/protocol", data=fields)
    fields = _form_fields(r.text)
    client.post("/store/demo/protocol/confirm", data=fields)

    state = json.loads((stores_root / "demo" / "state.json").read_text(encoding="utf-8"))
    assert state["protocol"]["research_question"] == PROTOCOL_JSON["research_question"]
    assert state["protocol"]["inclusion"] == PROTOCOL_JSON["inclusion"]
    assert state["protocol"]["exclusion"] == PROTOCOL_JSON["exclusion"]
    assert state["protocol"]["scope_string"] == PROTOCOL_JSON["scope_string"]


def test_import_invalid_json_shows_error_on_first_step(app_client):
    client, stores_root, config_path = app_client
    client.post("/stores", data={"slug": "demo"})

    r = client.post("/store/demo/protocol/import", data={"json_text": "{ not valid json"})
    assert r.status_code == 200
    assert "Could not parse" in r.text


def test_import_missing_required_field_shows_error(app_client):
    client, stores_root, config_path = app_client
    client.post("/stores", data={"slug": "demo"})

    r = client.post("/store/demo/protocol/import",
                    data={"json_text": json.dumps({"research_question": "only this"})})
    assert r.status_code == 200
    assert "Could not parse" in r.text


def test_import_empty_input_shows_error(app_client):
    client, stores_root, config_path = app_client
    client.post("/stores", data={"slug": "demo"})

    r = client.post("/store/demo/protocol/import", data={"json_text": ""})
    assert r.status_code == 200
    assert "Paste protocol JSON" in r.text
