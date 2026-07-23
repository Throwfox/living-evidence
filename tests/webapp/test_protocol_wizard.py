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


def test_pico_step_shows_options_on_first_arrival_without_prefilling(app_client, monkeypatch):
    """First arrival at pico (empty PICOS + a research question) now behaves
    exactly like an explicit Narrow with AI: the LLM runs and options render,
    but no field is silently pre-filled -- the user must click "Use this
    wording" themselves."""
    client, stores_root, config_path = app_client
    client.post("/stores", data={"slug": "demo"})
    config_path.write_text(json.dumps({"openrouter_api_key": "k"}), encoding="utf-8")

    class FakeRefiner:
        def __init__(self, api_key, model, post=None):
            pass

        def refine_picos(self, picos, research_question, field=None):
            return {"clarifying_questions": ["Which agent class?"],
                    "options": {"population": [
                        {"wording": "adults with type 2 diabetes", "reasoning": "adds the core condition"},
                        {"wording": "adults with type 2 diabetes or obesity", "reasoning": "broadens to at-risk population"},
                    ]}}

    import living_evidence.webapp.routes.protocol as protocol_mod
    monkeypatch.setattr(protocol_mod, "OpenRouterIntentRefiner", FakeRefiner)

    r = client.post("/store/demo/protocol",
                    data={"step": "research_question", "research_question": ANSWERS["research_question"]})
    assert r.status_code == 200
    assert "adults with type 2 diabetes" in r.text
    assert "adults with type 2 diabetes or obesity" in r.text
    assert "adds the core condition" in r.text
    assert "broadens to at-risk population" in r.text
    assert "Which agent class?" in r.text
    assert "Open questions:" in r.text
    assert "AI suggested" not in r.text  # nothing was auto-applied
    assert _extract_textarea(r.text, "population") == ""  # field is still empty


def test_pico_step_skips_auto_prefill_when_picos_already_set(app_client, monkeypatch):
    client, stores_root, config_path = app_client
    client.post("/stores", data={"slug": "demo"})
    config_path.write_text(json.dumps({"openrouter_api_key": "k"}), encoding="utf-8")

    calls = []

    class FakeRefiner:
        def __init__(self, api_key, model, post=None):
            pass

        def refine_picos(self, picos, research_question, field=None):
            calls.append((picos, research_question))
            return {"clarifying_questions": [], "options": {}}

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


def test_narrow_with_ai_shows_multiple_options_and_apply_picks_one(app_client, monkeypatch):
    """Two fields (comparator, outcome) each get 2 candidate options back from
    /narrow. Applying comparator's SECOND option must (a) pull the real
    option_comparator_1_wording hidden input the pico.html response rendered
    -- not a hand-written value -- (b) apply exactly that option, not option 0,
    and (c) leave outcome's options (and comparator's OTHER option) intact,
    proving _narrow_from_form reconstructs the whole panel."""
    client, stores_root, config_path = app_client
    client.post("/stores", data={"slug": "demo"})
    config_path.write_text(json.dumps({"openrouter_api_key": "k"}), encoding="utf-8")

    class FakeRefiner:
        def __init__(self, api_key, model, post=None):
            pass

        def refine_picos(self, picos, research_question, field=None):
            return {"clarifying_questions": ["Which comparator and outcome?"],
                    "options": {
                        "comparator": [
                            {"wording": "non-use", "reasoning": "cleanest contrast"},
                            {"wording": "non-use or usual care", "reasoning": "broader, includes standard therapy"},
                        ],
                        "outcome": [
                            {"wording": "incidence of pancreatic cancer", "reasoning": "specific cancer type"},
                        ],
                    }}

    import living_evidence.webapp.routes.protocol as protocol_mod
    monkeypatch.setattr(protocol_mod, "OpenRouterIntentRefiner", FakeRefiner)

    base = {"return_to": "forward", "research_question": ANSWERS["research_question"],
            "population": ANSWERS["population"], "intervention": ANSWERS["intervention"],
            "comparator": "any", "outcome": "any outcome", "study_design": ANSWERS["study_design"]}

    r = client.post("/store/demo/protocol/narrow", data=base)
    assert r.status_code == 200
    assert "Which comparator and outcome?" in r.text
    assert "non-use" in r.text and "non-use or usual care" in r.text
    assert "cleanest contrast" in r.text and "broader, includes standard therapy" in r.text
    assert "incidence of pancreatic cancer" in r.text

    # Pull the real hidden-input values the /narrow response wired up.
    opt_comparator_0 = _extract_hidden(r.text, "option_comparator_0_wording")
    opt_comparator_1 = _extract_hidden(r.text, "option_comparator_1_wording")
    opt_comparator_1_reasoning = _extract_hidden(r.text, "option_comparator_1_reasoning")
    opt_outcome_0 = _extract_hidden(r.text, "option_outcome_0_wording")
    opt_outcome_0_reasoning = _extract_hidden(r.text, "option_outcome_0_reasoning")
    assert opt_comparator_0 == "non-use"
    assert opt_comparator_1 == "non-use or usual care"
    assert opt_outcome_0 == "incidence of pancreatic cancer"

    r2 = client.post("/store/demo/protocol/pico/apply", data={
        **base, "apply": "comparator:1",
        "option_comparator_0_wording": opt_comparator_0,
        "option_comparator_1_wording": opt_comparator_1,
        "option_comparator_1_reasoning": opt_comparator_1_reasoning,
        "option_outcome_0_wording": opt_outcome_0,
        "option_outcome_0_reasoning": opt_outcome_0_reasoning,
        "narrow_question": "Which comparator and outcome?",
        "open_question": "Which comparator and outcome?",
    })
    assert r2.status_code == 200
    assert "AI suggested" in r2.text
    assert _extract_textarea(r2.text, "comparator") == "non-use or usual care"  # option index 1, not 0

    # comparator's option 0 and outcome's option are still pending -- the
    # panel did not collapse after applying comparator's option 1.
    assert _extract_hidden(r2.text, "option_comparator_0_wording") == opt_comparator_0
    assert _extract_hidden(r2.text, "option_outcome_0_wording") == opt_outcome_0
    assert _extract_textarea(r2.text, "outcome") == "any outcome"


def test_pico_apply_rejects_invalid_apply_target(app_client):
    client, stores_root, config_path = app_client
    client.post("/stores", data={"slug": "demo"})
    r = client.post("/store/demo/protocol/pico/apply", data={"apply": "not_a_field:0"})
    assert r.status_code == 400
    r = client.post("/store/demo/protocol/pico/apply", data={"apply": "population:5"})
    assert r.status_code == 400
    r = client.post("/store/demo/protocol/pico/apply", data={"apply": "population-no-colon"})
    assert r.status_code == 400


def test_pico_apply_rejects_missing_option(app_client):
    """A valid apply target with no paired option_<field>_<idx>_wording in the
    POST body must 400, not silently blank that PICO field with a 200."""
    client, stores_root, config_path = app_client
    client.post("/stores", data={"slug": "demo"})
    r = client.post("/store/demo/protocol/pico/apply", data={"apply": "population:0"})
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

        def refine_picos(self, picos, research_question, field=None):
            raise RefineUnreachable("network error: boom")

    import living_evidence.webapp.routes.protocol as protocol_mod
    monkeypatch.setattr(protocol_mod, "OpenRouterIntentRefiner", FailingRefiner)

    r = client.post("/store/demo/protocol",
                    data={"step": "research_question", "research_question": ANSWERS["research_question"]})
    assert r.status_code == 200
    assert "unreachable" in r.text


def test_narrow_scoped_to_one_field_forwards_field_and_merges_with_pending(app_client, monkeypatch):
    """Narrowing intervention while population already has a pending option
    (carried as hidden fields, as a real browser submission would) must (a)
    call the refiner with field='intervention', and (b) leave population's
    pending option intact in the response -- merge, not replace."""
    client, stores_root, config_path = app_client
    client.post("/stores", data={"slug": "demo"})
    config_path.write_text(json.dumps({"openrouter_api_key": "k"}), encoding="utf-8")

    received = []

    class FakeRefiner:
        def __init__(self, api_key, model, post=None):
            pass

        def refine_picos(self, picos, research_question, field=None):
            received.append(field)
            if field == "intervention":
                return {"clarifying_questions": [],
                        "options": {"intervention": [
                            {"wording": "semaglutide", "reasoning": "named agent"}]}}
            return {"clarifying_questions": [], "options": {}}

    import living_evidence.webapp.routes.protocol as protocol_mod
    monkeypatch.setattr(protocol_mod, "OpenRouterIntentRefiner", FakeRefiner)

    r = client.post("/store/demo/protocol/narrow", data={
        "narrow_field": "intervention",
        "research_question": ANSWERS["research_question"],
        **{f: ANSWERS[f] for f in PICO_FIELDS},
        "option_population_0_wording": "adults with type 2 diabetes",
        "option_population_0_reasoning": "core condition",
    })
    assert r.status_code == 200
    assert received == ["intervention"]
    assert "semaglutide" in r.text
    assert _extract_hidden(r.text, "option_population_0_wording") == "adults with type 2 diabetes"


def test_narrow_unscoped_still_replaces_whole_panel(app_client, monkeypatch):
    """No narrow_field (the confirm-page entry point's shape) behaves exactly
    as before this change: a fresh whole-PICOS call replaces everything."""
    client, stores_root, config_path = app_client
    client.post("/stores", data={"slug": "demo"})
    config_path.write_text(json.dumps({"openrouter_api_key": "k"}), encoding="utf-8")

    class FakeRefiner:
        def __init__(self, api_key, model, post=None):
            pass

        def refine_picos(self, picos, research_question, field=None):
            assert field is None
            return {"clarifying_questions": ["Fresh question"],
                    "options": {"outcome": [{"wording": "fresh outcome", "reasoning": "r"}]}}

    import living_evidence.webapp.routes.protocol as protocol_mod
    monkeypatch.setattr(protocol_mod, "OpenRouterIntentRefiner", FakeRefiner)

    r = client.post("/store/demo/protocol/narrow", data={
        "research_question": ANSWERS["research_question"],
        **{f: ANSWERS[f] for f in PICO_FIELDS},
        "option_population_0_wording": "stale, should be gone",
    })
    assert r.status_code == 200
    assert "fresh outcome" in r.text
    assert "stale, should be gone" not in r.text


def test_narrow_scoped_removes_stale_options_when_fresh_result_is_empty(app_client, monkeypatch):
    """A field with a pending option from an earlier narrow, re-narrowed with
    a fresh call that returns nothing for it this time, must have that stale
    option removed from the merged panel -- not left behind."""
    client, stores_root, config_path = app_client
    client.post("/stores", data={"slug": "demo"})
    config_path.write_text(json.dumps({"openrouter_api_key": "k"}), encoding="utf-8")

    class FakeRefiner:
        def __init__(self, api_key, model, post=None):
            pass

        def refine_picos(self, picos, research_question, field=None):
            return {"clarifying_questions": [], "options": {}}  # nothing for any field this time

    import living_evidence.webapp.routes.protocol as protocol_mod
    monkeypatch.setattr(protocol_mod, "OpenRouterIntentRefiner", FakeRefiner)

    r = client.post("/store/demo/protocol/narrow", data={
        "narrow_field": "population",
        "research_question": ANSWERS["research_question"],
        **{f: ANSWERS[f] for f in PICO_FIELDS},
        "option_population_0_wording": "stale population option",
        "option_population_0_reasoning": "should be dropped",
    })
    assert r.status_code == 200
    assert "stale population option" not in r.text


def test_narrow_scoped_note_does_not_stick_after_a_later_success(app_client, monkeypatch):
    """A prior failed scoped narrow's note must not persist into a later
    successful scoped narrow's rendered response."""
    client, stores_root, config_path = app_client
    client.post("/stores", data={"slug": "demo"})
    config_path.write_text(json.dumps({"openrouter_api_key": "k"}), encoding="utf-8")

    from living_evidence.tools.intent.refine import RefineUnreachable

    class FailingRefiner:
        def __init__(self, api_key, model, post=None):
            pass

        def refine_picos(self, picos, research_question, field=None):
            raise RefineUnreachable("network error: boom")

    import living_evidence.webapp.routes.protocol as protocol_mod
    monkeypatch.setattr(protocol_mod, "OpenRouterIntentRefiner", FailingRefiner)

    r1 = client.post("/store/demo/protocol/narrow", data={
        "narrow_field": "population",
        "research_question": ANSWERS["research_question"],
        **{f: ANSWERS[f] for f in PICO_FIELDS},
    })
    assert "unreachable" in r1.text
    narrow_note = _extract_hidden(r1.text, "narrow_note")
    assert "unreachable" in narrow_note

    class WorkingRefiner:
        def __init__(self, api_key, model, post=None):
            pass

        def refine_picos(self, picos, research_question, field=None):
            return {"clarifying_questions": [],
                    "options": {"intervention": [{"wording": "semaglutide", "reasoning": "named agent"}]}}

    monkeypatch.setattr(protocol_mod, "OpenRouterIntentRefiner", WorkingRefiner)

    r2 = client.post("/store/demo/protocol/narrow", data={
        "narrow_field": "intervention",
        "research_question": ANSWERS["research_question"],
        **{f: ANSWERS[f] for f in PICO_FIELDS},
        "narrow_note": narrow_note,  # carried forward as a real browser would
    })
    assert r2.status_code == 200
    assert "semaglutide" in r2.text
    assert "unreachable" not in r2.text  # the stale note from r1 must not survive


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


def test_pico_page_has_per_field_narrow_buttons_and_section_anchors(app_client):
    client, stores_root, config_path = app_client
    client.post("/stores", data={"slug": "demo"})
    r = client.post("/store/demo/protocol",
                    data={"step": "research_question", "research_question": ANSWERS["research_question"]})
    assert r.status_code == 200
    for f in PICO_FIELDS:
        assert f'id="section-{f}"' in r.text
        assert f'name="narrow_field" value="{f}"' in r.text
        assert f'formaction="/store/demo/protocol/narrow#section-{f}"' in r.text
    assert 'id="pico-actions"' in r.text
    assert ">Narrow with AI<" not in r.text  # the old whole-page button is gone
    assert "Narrow this with AI" in r.text


def test_apply_button_anchors_to_next_field_section(app_client, monkeypatch):
    client, stores_root, config_path = app_client
    client.post("/stores", data={"slug": "demo"})
    config_path.write_text(json.dumps({"openrouter_api_key": "k"}), encoding="utf-8")

    class FakeRefiner:
        def __init__(self, api_key, model, post=None):
            pass

        def refine_picos(self, picos, research_question, field=None):
            return {"clarifying_questions": [],
                    "options": {"population": [{"wording": "adults with T2D", "reasoning": "r"}],
                                "study_design": [{"wording": "RCT only", "reasoning": "r"}]}}

    import living_evidence.webapp.routes.protocol as protocol_mod
    monkeypatch.setattr(protocol_mod, "OpenRouterIntentRefiner", FakeRefiner)

    r = client.post("/store/demo/protocol",
                    data={"step": "research_question", "research_question": ANSWERS["research_question"]})
    assert r.status_code == 200
    # population's apply button points at the NEXT field (intervention).
    assert 'formaction="/store/demo/protocol/pico/apply#section-intervention"' in r.text
    # study_design is the LAST field -- its apply button points at the actions row.
    assert 'formaction="/store/demo/protocol/pico/apply#pico-actions"' in r.text
