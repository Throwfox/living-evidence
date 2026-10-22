"""AI-assist for the Protocol form: narrowing vague PICOS fields into
concrete wording options, and drafting inclusion/exclusion/scope_string.
Both take an injected `complete_json` (screen.py's own convention) so this
is fully offline-testable -- the real network call only happens behind the
protocol-narrow/protocol-draft CLI subcommands, which are not unit-tested
here (same boundary as cmd_screen's real OpenRouter call)."""
from lit_search.narrow import detect_vague_fields, draft_criteria, draft_picos, draft_queries, narrow_picos
from lit_search.protocol import CRITERIA_CATEGORIES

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
                     "study_year_period", "study_type")  # study_design/data_source_type are lists


def test_draft_picos_returns_every_field():
    fake = _fake_complete_json({
        "population": "adults with type 2 diabetes", "intervention": "semaglutide",
        "comparator": "non-user", "outcome": "colorectal cancer incidence",
        "study_design": ["target trial emulation"], "data_source_type": ["administrative claims"],
        "study_year_period": "2018-2026", "study_type": "target-trial-emulation",
    })
    result = draft_picos("Does semaglutide affect colorectal cancer risk?", fake)
    assert result["population"] == "adults with type 2 diabetes"
    assert result["study_design"] == ["target trial emulation"]
    assert result["data_source_type"] == ["administrative claims"]
    assert result["note"] is None
    assert "Does semaglutide affect colorectal cancer risk?" in fake.calls[0]


def test_draft_picos_keeps_study_design_inside_the_offered_options():
    """study_design/data_source_type are multi-selects now, so a value the form
    has no checkbox for would silently vanish -- drop it instead of pretending
    it was selected."""
    fake = _fake_complete_json({"study_design": ["target trial emulation", "something invented"],
                                "data_source_type": "administrative claims"})
    result = draft_picos("q", fake)

    assert result["study_design"] == ["target trial emulation"]
    assert result["data_source_type"] == ["administrative claims"]  # bare string tolerated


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
    assert "the research objective didn't give" in fake.calls[0]


def test_draft_picos_prompt_asks_for_one_or_two_sentences_per_field():
    """A live evaluation against references/Extracted_database_0420.csv (79
    real TTE studies) found draft_picos producing paragraph-length fields
    that invented protocol-level specifics (exact enrollment windows, named
    registries) the research objective never gave -- appropriate for
    describing one already-completed study, wrong for a PICO meant to seed a
    literature SEARCH across many not-yet-found studies on a topic. The
    prompt must say so explicitly."""
    fake = _fake_complete_json({f: "" for f in DRAFT_PICOS_FIELDS})
    draft_picos("Some research question", fake)
    assert "one or two sentences" in fake.calls[0].lower()
    assert "literature search" in fake.calls[0].lower()


def test_draft_picos_prompt_forbids_inventing_unconfirmed_specifics():
    fake = _fake_complete_json({f: "" for f in DRAFT_PICOS_FIELDS})
    draft_picos("Some research question", fake)
    assert "never invent" in fake.calls[0].lower()


# --- draft_criteria ------------------------------------------------------------

def test_draft_criteria_returns_criteria_categorized_by_pico_component():
    """Criteria are grouped Population / Intervention / Comparison / Outcome /
    Study design, each with its own include and exclude bucket -- the bucket
    says the direction, so no criterion text carries an "Include:"/"Exclude:"
    prefix any more."""
    fake = _fake_complete_json({"criteria": {
        "population": {"include": ["Adults with type 2 diabetes or obesity"],
                       "exclude": ["Non-human or preclinical-only studies"]},
        "outcome": {"include": ["Any cancer outcome"], "exclude": []},
    }, "scope_string": "..."})

    result = draft_criteria(BASE_PROTOCOL, fake)
    assert result["criteria"]["population"]["include"] == ["Adults with type 2 diabetes or obesity"]
    assert result["criteria"]["population"]["exclude"] == ["Non-human or preclinical-only studies"]
    assert result["criteria"]["comparison"] == {"include": [], "exclude": []}
    # flattened for LE's two-list ledger shape, still prefix-free
    assert result["inclusion"] == ["Adults with type 2 diabetes or obesity", "Any cancer outcome"]
    assert result["exclusion"] == ["Non-human or preclinical-only studies"]


def test_draft_criteria_prompt_forbids_include_exclude_prefixes():
    fake = _fake_complete_json({"criteria": {}, "scope_string": ""})
    draft_criteria(BASE_PROTOCOL, fake)
    assert "do NOT prefix" in fake.calls[0]


def test_draft_criteria_returns_llm_shape():
    fake = _fake_complete_json({
        "criteria": {"population": {"include": ["Human study of drug X reporting outcome Y"],
                                    "exclude": ["Preclinical only"]}},
        "scope_string": "Adults on drug X vs placebo for outcome Y.",
    })
    result = draft_criteria(BASE_PROTOCOL, fake)
    assert result["inclusion"] == ["Human study of drug X reporting outcome Y"]
    assert result["exclusion"] == ["Preclinical only"]
    assert result["scope_string"] == "Adults on drug X vs placebo for outcome Y."
    assert result["note"] is None


def test_draft_criteria_strips_an_include_exclude_prefix_the_model_added_anyway():
    fake = _fake_complete_json({
        "criteria": {"outcome": {"include": ["Include: reports an effect estimate"], "exclude": []}},
        "scope_string": "",
    })
    result = draft_criteria(BASE_PROTOCOL, fake)
    assert result["criteria"]["outcome"]["include"] == ["reports an effect estimate"]


def test_draft_criteria_llm_failure_fails_open():
    def raising(prompt):
        raise RuntimeError("timeout")

    result = draft_criteria(BASE_PROTOCOL, raising)
    assert result["inclusion"] == [] and result["exclusion"] == [] and result["scope_string"] == ""
    assert "timeout" in result["note"]


def test_draft_criteria_malformed_response_sanitized():
    fake = _fake_complete_json({"criteria": {"population": "not a dict", "nope": {"include": ["x"]}},
                                "scope_string": None})
    result = draft_criteria(BASE_PROTOCOL, fake)

    assert result["inclusion"] == [] and result["exclusion"] == [] and result["scope_string"] == ""
    assert set(result["criteria"]) == set(CRITERIA_CATEGORIES)  # unknown categories dropped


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


def test_draft_criteria_prompt_forbids_restating_pico_fields_as_criteria():
    """A live evaluation found generated inclusion lists padded with lines
    that just restate the Intervention/Outcome fields verbatim (e.g.
    "Exposure of interest is a fourth COVID-19 vaccine dose...") instead of
    adding a NEW boundary -- the prompt must say a criterion only earns its
    place when it encodes something not already captured by P/I/C/O."""
    fake = _fake_complete_json({"inclusion": [], "exclusion": [], "scope_string": ""})
    draft_criteria(BASE_PROTOCOL, fake)
    assert "not already captured by the PICO fields" in fake.calls[0]


def test_draft_criteria_prompt_teaches_functional_tte_identification():
    """The three real TTE-literature reviews behind criteria-writing-rules.md
    all accept a paper that implements TTE's core components even when it
    never uses the phrase "target trial emulation" -- the prompt must teach
    this, not just keyword-match the term."""
    fake = _fake_complete_json({"inclusion": [], "exclusion": [], "scope_string": ""})
    draft_criteria(BASE_PROTOCOL, fake)
    assert 'even when the paper never uses the phrase "target trial emulation"' in fake.calls[0]


def test_draft_criteria_prompt_examples_are_screening_not_patient_eligibility():
    """Regression guard: an earlier version of this prompt's "don't restate
    PICO" example list itself gave patient-eligibility examples (a baseline
    enrollment window, a care-setting exclusion) as things worth adding --
    exactly the wrong kind of criterion for a paper-screening decision. That
    specific example list must stay paper-level (publication type, the
    functional TTE check, domain-scope narrowing)."""
    fake = _fake_complete_json({"inclusion": [], "exclusion": [], "scope_string": ""})
    draft_criteria(BASE_PROTOCOL, fake)
    assert "not already captured by the PICO fields above (e.g. a publication-type filter" in fake.calls[0]


def test_draft_criteria_prompt_includes_the_publication_type_choices():
    """The RCT/systematic-review/meta-analysis filters are a publication-type
    screening boundary (criteria-writing-rules.md's first category), and LE's
    ledger has no field for them -- so they have to reach the drafted criteria
    the same way study_year_period/study_type do: through the PICOS brief."""
    fake = _fake_complete_json({"inclusion": [], "exclusion": [], "scope_string": ""})
    draft_criteria({**BASE_PROTOCOL, "publication_types": {
        "rct": "any", "systematic_review": "exclude", "meta_analysis": "exclude"}}, fake)

    assert "systematic_review=exclude" in fake.calls[0]
    assert "meta_analysis=exclude" in fake.calls[0]


def test_draft_criteria_prompt_asks_for_every_boundary_in_scope_string():
    fake = _fake_complete_json({"inclusion": [], "exclusion": [], "scope_string": ""})
    draft_criteria(BASE_PROTOCOL, fake)
    assert "every boundary" in fake.calls[0]


def test_draft_criteria_prompt_embeds_criteria_writing_rules():
    """Both the conversational skill (an agent following SKILL.md directly)
    and this AI-assist path must draft against the SAME style guide -- see
    skills/literature-search/criteria-writing-rules.md -- so criteria read
    the same regardless of which path authored them. These are SCREENING
    criteria (does a found paper belong in the corpus), not the patient-
    eligibility criteria of one underlying TTE study -- conflating the two
    was a real bug an earlier version of this guide had."""
    fake = _fake_complete_json({"inclusion": [], "exclusion": [], "scope_string": ""})
    draft_criteria(BASE_PROTOCOL, fake)
    assert "Conflating the two produces exactly the wrong kind of criterion" in fake.calls[0]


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
    assert result["population_terms"] == ["patients", "adults"]
    assert result["intervention_terms"] == ["drug X", "drugX-brand"]
    assert result["outcome_terms"] == ["outcome Y"]
    assert result["study_type_terms"] == ["case report"]
    assert result["note"] is None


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


def test_draft_queries_covers_every_query_component_not_just_p_i_o():
    """The keywords panel has a row per component -- comparator, study design
    and data source type included -- so the expansion has to fill all of them."""
    fake = _fake_complete_json({})
    result = draft_queries(BASE_PROTOCOL, fake)

    for key in ("population_terms", "intervention_terms", "comparator_terms", "outcome_terms",
                "study_design_terms", "data_source_type_terms", "study_type_terms"):
        assert key in result


def test_draft_queries_prompt_says_a_blank_field_means_no_filter():
    """Keep-blank mechanism: a component the user deliberately left blank must
    come back with an EMPTY term list, not an invented one -- otherwise the AI
    expansion silently reintroduces a filter the user opted out of."""
    fake = _fake_complete_json({})
    draft_queries(BASE_PROTOCOL, fake)

    assert "leave that term list EMPTY" in fake.calls[0]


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


def test_draft_queries_splits_boolean_or_out_of_terms():
    """Regression (live): the prompt used to ask for merged terms like
    "GLP-1 receptor agonist OR GLP-1 RA"; the builder quotes each term as ONE exact
    phrase, so PubMed searched that literal text and the whole query hit 0."""
    fake = _fake_complete_json({
        "intervention_terms": ["GLP-1 receptor agonist OR GLP-1 RA", "(semaglutide OR Ozempic)",
                               '"Wegovy"', "glp-1 ra"],
        "outcome_terms": ["cancer"],
    })
    result = draft_queries(BASE_PROTOCOL, fake)
    assert result["intervention_terms"] == ["GLP-1 receptor agonist", "GLP-1 RA", "semaglutide",
                                            "Ozempic", "Wegovy"]   # split, unwrapped, de-duplicated
    assert result["outcome_terms"] == ["cancer"]


def test_draft_queries_prompt_asks_for_single_terms_without_boolean_operators():
    fake = _fake_complete_json({"population_terms": [], "intervention_terms": [],
                                "outcome_terms": [], "study_type_terms": []})
    draft_queries(BASE_PROTOCOL, fake)
    prompt = fake.calls[0]
    assert "GLP-1 receptor agonist OR GLP-1 RA" not in prompt     # the old contradicting example
    assert "Boolean" in prompt and "exact phrase" in prompt


def test_draft_queries_prompt_distils_field_descriptions_into_keywords():
    """Regression (tte-vaccine): "Any vaccine (broad, not restricted to a specific vaccine
    or platform)" went into the query as "Any vaccine (broad"[tiab] ... because the prompt
    said to START FROM the field text. The field is a description of the component, not a
    term list: the model must distil it into plain keywords."""
    fake = _fake_complete_json({})
    draft_queries(BASE_PROTOCOL, fake)
    prompt = fake.calls[0]
    assert "start from whatever" not in prompt
    assert "DESCRIPTION" in prompt and "keywords" in prompt
    assert '"any"' in prompt and "not restricted to" in prompt          # filler to drop
    assert "Any vaccine (broad, not restricted to a specific vaccine or platform)" in prompt  # worked example
    assert "Any outcome" in prompt                                      # generic -> EMPTY list


def test_draft_queries_drops_terms_a_search_cannot_use():
    """Safety net behind the prompt: whatever the model returns, a quantifier/descriptor
    never reaches the query builder as an exact phrase."""
    fake = _fake_complete_json({
        "intervention_terms": ["Any vaccine (broad", "not restricted to a specific vaccine or platform)",
                               "Any vaccine", "any COVID-19 vaccine", "vaccination", "Vaccines",
                               "regardless of platform", "Any treatment"],
        "outcome_terms": ["Any outcome (effectiveness, safety, mortality)", "any outcome", "mortality",
                          "a very long sentence describing what the user might possibly want to see"],
        "study_design_terms": ["all cause mortality", "all-cause mortality", "target trial emulation"],
    })
    result = draft_queries(BASE_PROTOCOL, fake)
    assert result["intervention_terms"] == ["vaccine", "COVID-19 vaccine", "vaccination", "Vaccines"]
    assert result["outcome_terms"] == ["mortality"]
    assert result["study_design_terms"] == ["all cause mortality", "all-cause mortality", "target trial emulation"]
