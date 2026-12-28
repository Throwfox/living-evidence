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


def _extract_hidden(html: str, name: str) -> str:
    m = re.search(rf'name="{name}" value="([^"]*)"', html)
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
    assert 'class="protocol-confirm-table"' in r.text
    assert 'class="protocol-confirm-text"' in r.text
    assert "overflow-wrap:anywhere" in r.text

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
    assert "Define the question" in r.text
    assert "STEP 1 · SAVED PROTOCOL · VERSION 1" in r.text
    assert "Edit protocol" in r.text
    assert ANSWERS["research_question"] in r.text

    edit = client.get("/store/demo/protocol?edit=1")
    assert edit.status_code == 200
    assert 'name="research_question"' in edit.text
    assert ANSWERS["research_question"] in edit.text


def test_confirming_protocol_edit_preserves_old_version_for_review(app_client):
    client, stores_root, _ = app_client
    client.post("/stores", data={"slug": "demo"})

    first_protocol = {
        "research_question": "First saved question?",
        "population": "Adults",
        "intervention": "Drug X",
        "query_text": "first query",
        "inclusion": "first inclusion",
        "exclusion": "first exclusion",
        "scope_string": "first scope",
    }
    client.post("/store/demo/protocol/confirm", data=first_protocol)

    edited_protocol = {
        **first_protocol,
        "research_question": "Updated saved question?",
        "query_text": "updated query",
        "scope_string": "updated scope",
    }
    response = client.post("/store/demo/protocol/confirm", data=edited_protocol,
                           follow_redirects=False)

    assert response.status_code == 303
    state = json.loads((stores_root / "demo" / "state.json").read_text(encoding="utf-8"))
    assert state["protocol"]["version"] == 2
    assert state["protocol"]["research_question"] == "Updated saved question?"
    assert state["protocol"]["history"][0]["research_question"] == "First saved question?"
    review = client.get("/store/demo/protocol")
    assert "Previous confirmed versions" in review.text
    assert "First saved question?" in review.text
    assert "Updated saved question?" in review.text

def test_protocol_stepper_returns_to_prior_step_without_losing_edits(app_client):
    client, _, _ = app_client
    client.post("/stores", data={"slug": "demo"})

    response = client.post("/store/demo/protocol", data={
        "step": "criteria",
        "navigate_to": "query",
        "research_question": "Updated research question?",
        "population": "Updated population",
        "intervention": "Drug X",
        "query_text": "updated editable query",
        "inclusion": "updated inclusion rule",
        "exclusion": "updated exclusion rule",
        "scope_string": "updated scope",
    })

    assert response.status_code == 200
    assert "Search query" in response.text
    assert "updated editable query" in response.text
    assert 'name="inclusion" value="updated inclusion rule"' in response.text
    assert 'name="scope_string" value="updated scope"' in response.text


def test_protocol_stepper_renders_previous_steps_as_return_controls(app_client):
    client, _, _ = app_client
    client.post("/stores", data={"slug": "demo"})

    response = client.post("/store/demo/protocol", data={
        "step": "research_question",
        "research_question": ANSWERS["research_question"],
    })

    assert response.status_code == 200
    assert 'data-step-target="research_question"' in response.text
    assert 'id="protocol-step-form"' in response.text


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
    assert "Drafted by a model from your research question" in r.text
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
    """Two pending suggestions (comparator + outcome) come back from /narrow.
    Applying the comparator one must (a) actually wire through the real
    suggestion_comparator hidden input the pico.html response rendered --
    not a hand-written value -- and (b) leave the still-pending outcome
    suggestion visible, proving _narrow_from_form reconstructs the whole
    panel rather than the apply step silently dropping it."""
    client, stores_root, config_path = app_client
    client.post("/stores", data={"slug": "demo"})
    config_path.write_text(json.dumps({"openrouter_api_key": "k"}), encoding="utf-8")

    class FakeRefiner:
        def __init__(self, api_key, model, post=None):
            pass

        def refine_picos(self, picos, research_question):
            return {"clarifying_questions": ["Which comparator and outcome?"],
                    "suggestions": {"comparator": "non-use or usual care",
                                    "outcome": "incidence of pancreatic cancer"}}

    import living_evidence.webapp.routes.protocol as protocol_mod
    monkeypatch.setattr(protocol_mod, "OpenRouterIntentRefiner", FakeRefiner)

    base = {"return_to": "forward", "research_question": ANSWERS["research_question"],
            "population": ANSWERS["population"], "intervention": ANSWERS["intervention"],
            "comparator": "any", "outcome": "any outcome", "study_design": ANSWERS["study_design"]}

    r = client.post("/store/demo/protocol/narrow", data=base)
    assert r.status_code == 200
    assert "Which comparator and outcome?" in r.text
    assert "non-use or usual care" in r.text
    assert "incidence of pancreatic cancer" in r.text
    assert "Use this wording" in r.text

    # Pull the real hidden-input value the /narrow response wired up, rather
    # than hand-writing it -- this is what would catch a name-attribute typo
    # in pico.html's suggestion_<field> input.
    suggestion_comparator = _extract_hidden(r.text, "suggestion_comparator")
    assert suggestion_comparator == "non-use or usual care"
    suggestion_outcome = _extract_hidden(r.text, "suggestion_outcome")
    assert suggestion_outcome == "incidence of pancreatic cancer"

    r2 = client.post("/store/demo/protocol/pico/apply", data={
        **base, "field": "comparator",
        "suggestion_comparator": suggestion_comparator,
        # The rest of the hidden fields the real "Use this wording" button's
        # enclosing <form> would also carry along for this submission.
        "suggestion_outcome": suggestion_outcome,
        "narrow_question": "Which comparator and outcome?",
    })
    assert r2.status_code == 200
    assert "AI suggested" in r2.text
    assert _extract_textarea(r2.text, "comparator") == suggestion_comparator

    # The outcome suggestion was never applied -- it must still be pending
    # and rendered, i.e. the panel did not collapse after applying comparator.
    assert "incidence of pancreatic cancer" in r2.text
    assert _extract_hidden(r2.text, "suggestion_outcome") == suggestion_outcome
    assert _extract_textarea(r2.text, "outcome") == "any outcome"


def test_pico_apply_rejects_unknown_field(app_client):
    client, stores_root, config_path = app_client
    client.post("/stores", data={"slug": "demo"})
    r = client.post("/store/demo/protocol/pico/apply", data={"field": "not_a_field"})
    assert r.status_code == 400


def test_pico_apply_rejects_missing_suggestion(app_client):
    """A valid `field` with no paired suggestion_<field> in the POST body must
    400, not silently blank that PICO field with a 200 response."""
    client, stores_root, config_path = app_client
    client.post("/stores", data={"slug": "demo"})
    r = client.post("/store/demo/protocol/pico/apply", data={"field": "population"})
    assert r.status_code == 400


def test_refine_pico_at_confirm_regenerates_query_and_criteria(app_client, monkeypatch):
    client, stores_root, config_path = app_client
    client.post("/stores", data={"slug": "demo"})
    config_path.write_text(json.dumps({"openrouter_api_key": "k"}), encoding="utf-8")

    class FakeDrafter:
        def __init__(self, api_key, model, post=None):
            pass

        def draft_query(self, research_question, picos):
            return "REGENERATED QUERY"

        def draft_criteria(self, research_question, picos):
            return {"inclusion": ["regenerated rule"], "exclusion": ["regenerated exclusion"],
                    "scope_string": "regenerated scope"}

    import living_evidence.webapp.routes.protocol as protocol_mod
    monkeypatch.setattr(protocol_mod, "OpenRouterProtocolDrafter", FakeDrafter)

    r = client.post("/store/demo/protocol/pico/refine-done", data={
        "research_question": ANSWERS["research_question"],
        **{f: ANSWERS[f] for f in PICO_FIELDS},
        "query_text": "old query", "inclusion": "old inclusion",
        "exclusion": "old exclusion", "scope_string": "old scope",
        "return_to": "confirm",
    })
    assert r.status_code == 200
    assert "REGENERATED QUERY" in r.text
    assert "regenerated rule" in r.text
    assert "regenerated scope" in r.text
    assert "old query" not in r.text


def test_pico_step_renders_without_api_key_configured(app_client):
    client, stores_root, config_path = app_client
    client.post("/stores", data={"slug": "demo"})
    r = client.post("/store/demo/protocol",
                    data={"step": "research_question", "research_question": ANSWERS["research_question"]})
    assert r.status_code == 200
    assert "AI suggested" not in r.text
    assert "LLM refiner off" in r.text


def test_pico_step_fails_open_when_refiner_unreachable(app_client, monkeypatch):
    client, stores_root, config_path = app_client
    client.post("/stores", data={"slug": "demo"})
    config_path.write_text(json.dumps({"openrouter_api_key": "k"}), encoding="utf-8")

    from living_evidence.tools.intent.refine import RefineUnreachable

    class FailingRefiner:
        def __init__(self, api_key, model, post=None):
            pass

        def refine_picos(self, picos, research_question):
            raise RefineUnreachable("network error: boom")

    import living_evidence.webapp.routes.protocol as protocol_mod
    monkeypatch.setattr(protocol_mod, "OpenRouterIntentRefiner", FailingRefiner)

    r = client.post("/store/demo/protocol",
                    data={"step": "research_question", "research_question": ANSWERS["research_question"]})
    assert r.status_code == 200
    assert "unreachable" in r.text


def test_confirm_page_has_refine_pico_button(app_client):
    client, stores_root, config_path = app_client
    client.post("/stores", data={"slug": "demo"})
    pico_answers = _pico_answers()
    r = client.post("/store/demo/protocol", data=pico_answers)
    accumulated = {k: v for k, v in pico_answers.items() if k != "step"}
    accumulated["query_text"] = _extract_textarea(r.text, "query_text")
    r = client.post("/store/demo/protocol", data={"step": "query", **accumulated})
    accumulated["inclusion"] = _extract_textarea(r.text, "inclusion")
    accumulated["exclusion"] = _extract_textarea(r.text, "exclusion")
    accumulated["scope_string"] = "scope"
    r = client.post("/store/demo/protocol", data={"step": "criteria", **accumulated})
    assert "Refine PICO with AI" in r.text
