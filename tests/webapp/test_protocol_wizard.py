import json
import re

ANSWERS = {
    "research_question": "Does drug X affect outcome Y?",
    "population": "adults with condition Z",
    "intervention": "drug X",
    "comparator": "placebo",
    "outcome": "outcome Y",
    "study_design": "RCT",
}


def _extract_textarea(html: str, name: str) -> str:
    m = re.search(rf'name="{name}">([^<]*)</textarea>', html)
    return m.group(1) if m else ""


def test_wizard_walks_all_steps_and_persists_protocol_fallback_path(app_client):
    """No openrouter_api_key configured -> query/criteria drafting falls back
    to the deterministic templates, and the whole walk still completes."""
    client, stores_root, config_path = app_client
    client.post("/stores", data={"slug": "demo"})

    r = client.post("/store/demo/protocol",
                    data={"step": "research_question", "research_question": ANSWERS["research_question"]})
    assert r.status_code == 200 and "Population" in r.text

    accumulated = {"research_question": ANSWERS["research_question"]}
    pico_order = ["population", "intervention", "comparator", "outcome", "study_design"]
    for field in pico_order:
        accumulated[field] = ANSWERS[field]
        r = client.post("/store/demo/protocol", data={"step": field, **accumulated})
        assert r.status_code == 200

    assert "Search query" in r.text  # now on the query step
    query_text = _extract_textarea(r.text, "query_text")
    assert query_text  # fallback drafted something non-empty
    accumulated["query_text"] = query_text

    r = client.post("/store/demo/protocol", data={"step": "query", **accumulated})
    assert r.status_code == 200 and "Inclusion" in r.text
    inclusion = _extract_textarea(r.text, "inclusion")
    exclusion = _extract_textarea(r.text, "exclusion")
    assert inclusion and exclusion
    accumulated["inclusion"] = inclusion
    accumulated["exclusion"] = exclusion
    accumulated["scope_string"] = "edited scope paragraph"

    r = client.post("/store/demo/protocol", data={"step": "criteria", **accumulated})
    assert r.status_code == 200 and "Confirm" in r.text

    r = client.post("/store/demo/protocol/confirm", data=accumulated, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/store/demo"

    state = json.loads((stores_root / "demo" / "state.json").read_text(encoding="utf-8"))
    protocol = state["protocol"]
    assert protocol["research_question"] == ANSWERS["research_question"]
    assert protocol["picos"]["intervention"] == "drug X"
    assert protocol["scope_string"] == "edited scope paragraph"
    assert protocol["version"] == 1
    assert state["query"] == query_text


def test_wizard_uses_llm_drafter_when_openrouter_key_configured(app_client, monkeypatch):
    client, stores_root, config_path = app_client
    client.post("/stores", data={"slug": "demo"})
    config_path.write_text(json.dumps({"openrouter_api_key": "k"}), encoding="utf-8")

    class FakeDrafter:
        def __init__(self, api_key, model, post=None):
            pass

        def draft_query(self, research_question, picos):
            return "LLM DRAFTED QUERY"

        def draft_criteria(self, research_question, picos):
            return {"inclusion": ["llm rule 1"], "exclusion": ["llm exclusion 1"],
                    "scope_string": "llm scope"}

    import living_evidence.webapp.routes.protocol as protocol_mod
    monkeypatch.setattr(protocol_mod, "OpenRouterProtocolDrafter", FakeDrafter)

    accumulated = dict(ANSWERS)
    r = client.post("/store/demo/protocol", data={"step": "study_design", **accumulated})
    assert "LLM DRAFTED QUERY" in r.text

    accumulated["query_text"] = "LLM DRAFTED QUERY"
    r = client.post("/store/demo/protocol", data={"step": "query", **accumulated})
    assert "llm rule 1" in r.text and "llm scope" in r.text


def test_wizard_prefills_from_existing_protocol_on_edit(app_client):
    client, stores_root, config_path = app_client
    client.post("/stores", data={"slug": "demo"})
    accumulated = {"research_question": ANSWERS["research_question"]}
    for field in ["population", "intervention", "comparator", "outcome", "study_design"]:
        accumulated[field] = ANSWERS[field]
        r = client.post("/store/demo/protocol", data={"step": field, **accumulated})
    query_text = _extract_textarea(r.text, "query_text")
    accumulated["query_text"] = query_text
    r = client.post("/store/demo/protocol", data={"step": "query", **accumulated})
    accumulated["inclusion"] = _extract_textarea(r.text, "inclusion")
    accumulated["exclusion"] = _extract_textarea(r.text, "exclusion")
    accumulated["scope_string"] = "final scope"
    client.post("/store/demo/protocol/confirm", data=accumulated)

    r = client.get("/store/demo/protocol")
    assert ANSWERS["research_question"] in r.text
