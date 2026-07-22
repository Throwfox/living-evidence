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

PICO_FIELDS = ["population", "intervention", "comparator", "outcome", "study_design"]


def _extract_textarea(html: str, name: str) -> str:
    m = re.search(rf'name="{name}">([^<]*)</textarea>', html)
    return m.group(1) if m else ""


def _pico_answers() -> dict:
    return {"step": "pico", "research_question": ANSWERS["research_question"],
            **{f: ANSWERS[f] for f in PICO_FIELDS}}


def test_wizard_walks_all_steps_and_persists_protocol_fallback_path(app_client):
    """No openrouter_api_key configured -> query/criteria drafting falls back
    to the deterministic templates, and the whole walk still completes."""
    client, stores_root, config_path = app_client
    client.post("/stores", data={"slug": "demo"})

    r = client.post("/store/demo/protocol",
                    data={"step": "research_question", "research_question": ANSWERS["research_question"]})
    assert r.status_code == 200 and "PICO" in r.text

    pico_answers = _pico_answers()
    r = client.post("/store/demo/protocol", data=pico_answers)
    assert r.status_code == 200 and "Search query" in r.text
    query_text = _extract_textarea(r.text, "query_text")
    assert query_text  # fallback drafted something non-empty

    accumulated = {k: v for k, v in pico_answers.items() if k != "step"}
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

    pico_answers = _pico_answers()
    r = client.post("/store/demo/protocol", data=pico_answers)
    assert "LLM DRAFTED QUERY" in r.text

    accumulated = {k: v for k, v in pico_answers.items() if k != "step"}
    accumulated["query_text"] = "LLM DRAFTED QUERY"
    r = client.post("/store/demo/protocol", data={"step": "query", **accumulated})
    assert "llm rule 1" in r.text and "llm scope" in r.text


def test_wizard_prefills_from_existing_protocol_on_edit(app_client):
    client, stores_root, config_path = app_client
    client.post("/stores", data={"slug": "demo"})
    pico_answers = _pico_answers()
    r = client.post("/store/demo/protocol", data=pico_answers)
    accumulated = {k: v for k, v in pico_answers.items() if k != "step"}
    accumulated["query_text"] = _extract_textarea(r.text, "query_text")
    r = client.post("/store/demo/protocol", data={"step": "query", **accumulated})
    accumulated["inclusion"] = _extract_textarea(r.text, "inclusion")
    accumulated["exclusion"] = _extract_textarea(r.text, "exclusion")
    accumulated["scope_string"] = "final scope"
    client.post("/store/demo/protocol/confirm", data=accumulated)

    r = client.get("/store/demo/protocol")
    assert ANSWERS["research_question"] in r.text


def test_pico_step_auto_prefills_from_llm_when_key_configured(app_client, monkeypatch):
    client, stores_root, config_path = app_client
    client.post("/stores", data={"slug": "demo"})
    config_path.write_text(json.dumps({"openrouter_api_key": "k"}), encoding="utf-8")

    class FakeRefiner:
        def __init__(self, api_key, model, post=None):
            pass

        def refine_picos(self, picos, research_question):
            return {"clarifying_questions": ["Which agent class?"],
                    "suggestions": {"population": "adults with type 2 diabetes",
                                    "intervention": "GLP-1 receptor agonist use"}}

    import living_evidence.webapp.routes.protocol as protocol_mod
    monkeypatch.setattr(protocol_mod, "OpenRouterIntentRefiner", FakeRefiner)

    r = client.post("/store/demo/protocol",
                    data={"step": "research_question", "research_question": ANSWERS["research_question"]})
    assert r.status_code == 200
    assert "adults with type 2 diabetes" in r.text
    assert "GLP-1 receptor agonist use" in r.text
    assert "AI suggested" in r.text
    assert "AI-drafted" in r.text
    assert "Which agent class?" in r.text


def test_pico_step_skips_auto_prefill_when_picos_already_set(app_client, monkeypatch):
    client, stores_root, config_path = app_client
    client.post("/stores", data={"slug": "demo"})
    config_path.write_text(json.dumps({"openrouter_api_key": "k"}), encoding="utf-8")

    calls = []

    class FakeRefiner:
        def __init__(self, api_key, model, post=None):
            pass

        def refine_picos(self, picos, research_question):
            calls.append((picos, research_question))
            return {"clarifying_questions": [], "suggestions": {}}

    import living_evidence.webapp.routes.protocol as protocol_mod
    monkeypatch.setattr(protocol_mod, "OpenRouterIntentRefiner", FakeRefiner)

    r = client.post("/store/demo/protocol", data={
        "step": "research_question", "research_question": ANSWERS["research_question"],
        **{f: ANSWERS[f] for f in PICO_FIELDS},
    })
    assert r.status_code == 200
    assert not calls  # refiner never called -- PICOS already filled in


def test_pico_scratch_fields_do_not_leak_into_query_step(app_client):
    """The pico page stashes an orig_<field> hidden field per AI-suggested
    PICO field to render the "AI suggested" badge. When advancing from pico
    to query, _drop_pico_scratch must strip those before they get carried
    forward as hidden fields on the query page (and, eventually, into
    Picos/Protocol on confirm)."""
    client, stores_root, config_path = app_client
    client.post("/stores", data={"slug": "demo"})

    pico_answers = _pico_answers()
    pico_answers["orig_population"] = "adults with condition Z"  # simulates an AI-badge page
    r = client.post("/store/demo/protocol", data=pico_answers)
    assert r.status_code == 200 and "Search query" in r.text
    assert 'name="orig_population"' not in r.text


def test_narrow_with_ai_shows_suggestions_and_apply_updates_one_field(app_client, monkeypatch):
    client, stores_root, config_path = app_client
    client.post("/stores", data={"slug": "demo"})
    config_path.write_text(json.dumps({"openrouter_api_key": "k"}), encoding="utf-8")

    class FakeRefiner:
        def __init__(self, api_key, model, post=None):
            pass

        def refine_picos(self, picos, research_question):
            return {"clarifying_questions": ["Which comparator?"],
                    "suggestions": {"comparator": "non-use or usual care"}}

    import living_evidence.webapp.routes.protocol as protocol_mod
    monkeypatch.setattr(protocol_mod, "OpenRouterIntentRefiner", FakeRefiner)

    base = {"return_to": "forward", "research_question": ANSWERS["research_question"],
            "population": ANSWERS["population"], "intervention": ANSWERS["intervention"],
            "comparator": "any", "outcome": ANSWERS["outcome"], "study_design": ANSWERS["study_design"]}

    r = client.post("/store/demo/protocol/narrow", data=base)
    assert r.status_code == 200
    assert "Which comparator?" in r.text
    assert "non-use or usual care" in r.text
    assert "Use this wording" in r.text

    r = client.post("/store/demo/protocol/pico/apply", data={
        **base, "field": "comparator", "suggestion_comparator": "non-use or usual care",
    })
    assert r.status_code == 200
    assert "AI suggested" in r.text
    assert _extract_textarea(r.text, "comparator") == "non-use or usual care"


def test_pico_apply_rejects_unknown_field(app_client):
    client, stores_root, config_path = app_client
    client.post("/stores", data={"slug": "demo"})
    r = client.post("/store/demo/protocol/pico/apply", data={"field": "not_a_field"})
    assert r.status_code == 400
