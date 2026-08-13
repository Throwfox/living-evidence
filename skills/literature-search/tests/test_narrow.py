"""AI-assist for the Protocol form: narrowing vague PICOS fields into
concrete wording options, and drafting inclusion/exclusion/scope_string.
Both take an injected `complete_json` (screen.py's own convention) so this
is fully offline-testable -- the real network call only happens behind the
protocol-narrow/protocol-draft CLI subcommands, which are not unit-tested
here (same boundary as cmd_screen's real OpenRouter call)."""
from lit_search.narrow import detect_vague_fields, draft_criteria, draft_picos, draft_queries, narrow_picos

BASE_PROTOCOL = {
    "research_objective": "Does drug X affect outcome Y?",
    "population": "patients", "intervention": "drug X", "comparator": "placebo",
    "outcome": "outcome Y", "study_design": "cohort",
}


# --- detect_vague_fields ------------------------------------------------------

def test_generic_population_is_vague():
    v = detect_vague_fields({"population": "patients", "intervention": "GLP-1 RA",
                             "outcome": "cancer incidence"})
    assert "population" in v and "intervention" not in v and "outcome" not in v


def test_empty_field_is_vague():
    v = detect_vague_fields({"population": "", "comparator": None})
    assert v["population"] == "empty" and v["comparator"] == "empty"


def test_comparator_any_none_not_flagged_generic():
    v = detect_vague_fields({"population": "adults with T2D", "intervention": "GLP-1 RA",
                             "comparator": "any/none", "outcome": "pancreatic cancer"})
    assert "comparator" not in v


def test_fully_specified_picos_is_not_vague():
    v = detect_vague_fields({"population": "adults with type 2 diabetes or obesity",
                             "intervention": "semaglutide", "comparator": "non-user",
                             "outcome": "colorectal cancer", "study_design": "cohort"})
    assert v == {}


# --- narrow_picos --------------------------------------------------------------

def _fake_complete_json(response):
    calls = []

    def fn(prompt):
        calls.append(prompt)
        return response

    fn.calls = calls
    return fn


def test_narrow_prompt_includes_study_year_period_and_study_type():
    fake = _fake_complete_json({"options": {}})
    narrow_picos({**BASE_PROTOCOL, "study_year_period": "2018-2026", "study_type": "cohort"},
                 fake, field="comparator")
    assert "2018-2026" in fake.calls[0] and "cohort" in fake.calls[0]


def test_global_narrow_only_calls_llm_for_vague_fields():
    fake = _fake_complete_json({
        "clarifying_questions": ["What condition defines the population?"],
        "options": {"population": [{"wording": "adults with T2D", "reasoning": "specific condition"}]},
    })
    result = narrow_picos(BASE_PROTOCOL, fake)
    assert result["note"] is None
    assert result["options"] == {"population": [{"wording": "adults with T2D", "reasoning": "specific condition"}]}
    assert result["clarifying_questions"] == ["What condition defines the population?"]
    assert "population" in fake.calls[0] and "outcome Y" in fake.calls[0]


def test_global_narrow_skips_llm_call_when_nothing_is_vague():
    fake = _fake_complete_json({"options": {}})
    result = narrow_picos({**BASE_PROTOCOL, "population": "adults with T2D or obesity"}, fake)
    assert fake.calls == []
    assert result == {"clarifying_questions": [], "options": {}, "note": "no vague fields detected"}


def test_scoped_narrow_bypasses_vagueness_gate():
    """An explicit per-field 'Narrow this field' click should work even if
    that field isn't flagged vague -- the user asked for alternatives."""
    fake = _fake_complete_json({"options": {"comparator": [{"wording": "usual care", "reasoning": "clearer"}]}})
    result = narrow_picos(BASE_PROTOCOL, fake, field="comparator")
    assert fake.calls != []
    assert result["options"] == {"comparator": [{"wording": "usual care", "reasoning": "clearer"}]}


def test_scoped_narrow_filters_out_other_fields_from_response():
    fake = _fake_complete_json({"options": {
        "comparator": [{"wording": "usual care", "reasoning": "clearer"}],
        "population": [{"wording": "should be dropped", "reasoning": "not requested"}],
    }})
    result = narrow_picos(BASE_PROTOCOL, fake, field="comparator")
    assert result["options"] == {"comparator": [{"wording": "usual care", "reasoning": "clearer"}]}


def test_llm_failure_fails_open():
    def raising(prompt):
        raise RuntimeError("network down")

    result = narrow_picos(BASE_PROTOCOL, raising)
    assert result["options"] == {} and result["clarifying_questions"] == []
    assert "network down" in result["note"]


def test_malformed_options_are_dropped_not_raised():
    fake = _fake_complete_json({"options": {
        "population": "not a list",
        "not_a_field": [{"wording": "x", "reasoning": "y"}],
        "intervention": [{"reasoning": "missing wording"}, {"wording": "", "reasoning": "blank wording"}],
    }})
    result = narrow_picos(BASE_PROTOCOL, fake)
    assert result["options"] == {}


def test_options_capped_at_three_per_field():
    fake = _fake_complete_json({"options": {
        "population": [{"wording": f"opt{i}", "reasoning": "r"} for i in range(5)],
    }})
    result = narrow_picos(BASE_PROTOCOL, fake)
    assert len(result["options"]["population"]) == 3


def test_non_list_clarifying_questions_sanitized_to_empty():
    fake = _fake_complete_json({"clarifying_questions": "not a list", "options": {}})
    result = narrow_picos(BASE_PROTOCOL, fake)
    assert result["clarifying_questions"] == []


# --- draft_picos ---------------------------------------------------------------

DRAFT_PICOS_FIELDS = ("population", "intervention", "comparator", "outcome",
                     "study_design", "study_year_period", "study_type")


def test_draft_picos_returns_all_seven_fields():
    fake = _fake_complete_json({
        "population": "adults with type 2 diabetes", "intervention": "semaglutide",
        "comparator": "non-user", "outcome": "colorectal cancer incidence",
        "study_design": "observational cohort", "study_year_period": "2018-2026",
        "study_type": "target-trial-emulation",
    })
    result = draft_picos("Does semaglutide affect colorectal cancer risk?", fake)
    assert result == {
        "population": "adults with type 2 diabetes", "intervention": "semaglutide",
        "comparator": "non-user", "outcome": "colorectal cancer incidence",
        "study_design": "observational cohort", "study_year_period": "2018-2026",
        "study_type": "target-trial-emulation", "note": None,
    }
    assert "Does semaglutide affect colorectal cancer risk?" in fake.calls[0]


def test_draft_picos_llm_failure_fails_open_to_blank_fields():
    def raising(prompt):
        raise RuntimeError("network down")

    result = draft_picos("Some research question", raising)
    assert all(result[f] == "" for f in DRAFT_PICOS_FIELDS)
    assert "network down" in result["note"]


def test_draft_picos_malformed_response_sanitized_to_blank_strings():
    fake = _fake_complete_json({"population": ["not", "a", "string"], "intervention": None})
    result = draft_picos("Some research question", fake)
    assert result["population"] == "" and result["intervention"] == ""


def test_draft_picos_prompt_distinguishes_study_design_from_study_type():
    """SKILL.md's Protocol phase treats study_design (data-source type: claims/
    EHR/registry/human-only) and study_type (the paper's design of interest:
    RCT/cohort/target-trial-emulation) as distinct questions -- without an
    explicit distinction in the prompt the LLM tends to answer both the same
    way."""
    fake = _fake_complete_json({f: "" for f in DRAFT_PICOS_FIELDS})
    draft_picos("Some research question", fake)
    assert "distinct from" in fake.calls[0]


def test_draft_picos_prompt_embeds_pico_writing_rules():
    """Mirrors draft_criteria's use of criteria-writing-rules.md: both the
    conversational skill and this AI-assist path should draft PICO against
    the same style guide -- see skills/literature-search/PICO-writing-rules.md."""
    fake = _fake_complete_json({f: "" for f in DRAFT_PICOS_FIELDS})
    draft_picos("Some research question", fake)
    assert "Pick ONE of these explicitly" in fake.calls[0]


# --- draft_criteria ------------------------------------------------------------

def test_draft_criteria_returns_llm_shape():
    fake = _fake_complete_json({
        "inclusion": ["Human study of drug X reporting outcome Y"],
        "exclusion": ["Preclinical only"],
        "scope_string": "Adults on drug X vs placebo for outcome Y.",
    })
    result = draft_criteria(BASE_PROTOCOL, fake)
    assert result == {
        "inclusion": ["Human study of drug X reporting outcome Y"],
        "exclusion": ["Preclinical only"],
        "scope_string": "Adults on drug X vs placebo for outcome Y.",
        "note": None,
    }


def test_draft_criteria_llm_failure_fails_open():
    def raising(prompt):
        raise RuntimeError("timeout")

    result = draft_criteria(BASE_PROTOCOL, raising)
    assert result["inclusion"] == [] and result["exclusion"] == [] and result["scope_string"] == ""
    assert "timeout" in result["note"]


def test_draft_criteria_malformed_response_sanitized():
    fake = _fake_complete_json({"inclusion": "not a list", "exclusion": None, "scope_string": None})
    result = draft_criteria(BASE_PROTOCOL, fake)
    assert result["inclusion"] == [] and result["exclusion"] == [] and result["scope_string"] == ""


def test_draft_criteria_prompt_includes_study_year_period_and_study_type():
    fake = _fake_complete_json({"inclusion": [], "exclusion": [], "scope_string": ""})
    draft_criteria({**BASE_PROTOCOL, "study_year_period": "2018-2026", "study_type": "cohort"}, fake)
    assert "2018-2026" in fake.calls[0] and "cohort" in fake.calls[0]


def test_draft_criteria_prompt_asks_to_encode_period_and_type_as_explicit_criteria():
    """Mirrors SKILL.md's Protocol phase: every confirmed boundary (including
    study year period and study type) must show up as its own explicit
    inclusion/exclusion rule, not just live implicitly inside the PICOS
    fields (e.g. "Include: published {period}", "Include: {type} design")."""
    fake = _fake_complete_json({"inclusion": [], "exclusion": [], "scope_string": ""})
    draft_criteria(BASE_PROTOCOL, fake)
    assert "explicit criterion" in fake.calls[0]


def test_draft_criteria_prompt_asks_for_every_boundary_in_scope_string():
    fake = _fake_complete_json({"inclusion": [], "exclusion": [], "scope_string": ""})
    draft_criteria(BASE_PROTOCOL, fake)
    assert "every boundary" in fake.calls[0]


def test_draft_criteria_prompt_embeds_criteria_writing_rules():
    """Both the conversational skill (an agent following SKILL.md directly)
    and this AI-assist path must draft against the SAME style guide -- see
    skills/literature-search/criteria-writing-rules.md -- so criteria read
    the same regardless of which path authored them."""
    fake = _fake_complete_json({"inclusion": [], "exclusion": [], "scope_string": ""})
    draft_criteria(BASE_PROTOCOL, fake)
    assert "one clause, one checkable fact" in fake.calls[0]


# --- draft_queries ---------------------------------------------------------------

PROTOCOL_WITH_CRITERIA = {
    **BASE_PROTOCOL,
    "inclusion": ["Human study of drug X reporting outcome Y"],
    "exclusion": ["Case reports", "Preclinical only"],
}


def test_draft_queries_returns_expanded_term_lists():
    fake = _fake_complete_json({
        "population_terms": ["patients", "adults"],
        "intervention_terms": ["drug X", "drugX-brand"],
        "outcome_terms": ["outcome Y"],
        "study_type_terms": ["case report"],
    })
    result = draft_queries(BASE_PROTOCOL, fake)
    assert result == {
        "population_terms": ["patients", "adults"],
        "intervention_terms": ["drug X", "drugX-brand"],
        "outcome_terms": ["outcome Y"],
        "study_type_terms": ["case report"],
        "note": None,
    }


def test_draft_queries_prompt_is_based_on_picos_not_criteria():
    """Query drafting now runs BEFORE inclusion/exclusion are defined (the
    user fills PICO -> generates queries -> then defines criteria), so the
    prompt must stand on PICO/design/period/type alone."""
    fake = _fake_complete_json({"population_terms": [], "intervention_terms": [],
                                "outcome_terms": [], "study_type_terms": []})
    draft_queries(BASE_PROTOCOL, fake)
    assert "drug X" in fake.calls[0] and "outcome Y" in fake.calls[0]


def test_draft_queries_ignores_inclusion_exclusion_even_if_present():
    fake = _fake_complete_json({"population_terms": [], "intervention_terms": [],
                                "outcome_terms": [], "study_type_terms": []})
    draft_queries(PROTOCOL_WITH_CRITERIA, fake)
    assert "Case reports" not in fake.calls[0] and "Preclinical only" not in fake.calls[0]


def test_draft_queries_prompt_instructs_merging_near_duplicate_terms():
    fake = _fake_complete_json({"population_terms": [], "intervention_terms": [],
                                "outcome_terms": [], "study_type_terms": []})
    draft_queries(BASE_PROTOCOL, fake)
    assert "merge" in fake.calls[0].lower()


def test_draft_queries_llm_failure_fails_open_to_empty_lists():
    def raising(prompt):
        raise RuntimeError("timeout")

    result = draft_queries(BASE_PROTOCOL, raising)
    assert result["population_terms"] == [] and result["intervention_terms"] == []
    assert result["outcome_terms"] == [] and result["study_type_terms"] == []
    assert "timeout" in result["note"]


def test_draft_queries_malformed_response_sanitized():
    fake = _fake_complete_json({"population_terms": "not a list", "intervention_terms": None})
    result = draft_queries(BASE_PROTOCOL, fake)
    assert result["population_terms"] == [] and result["intervention_terms"] == []
