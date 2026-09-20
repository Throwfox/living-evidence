import json
from datetime import datetime

from lit_search import protocol


def test_default_year_period_is_five_years_inclusive_of_current_year():
    current_year = datetime.now().year
    start, end = protocol.default_year_period().split("-")
    assert int(end) == current_year
    assert int(end) - int(start) == 4  # 5 calendar years inclusive


def test_default_year_period_respects_custom_window():
    current_year = datetime.now().year
    start, end = protocol.default_year_period(years=3).split("-")
    assert int(end) == current_year
    assert int(end) - int(start) == 2


def _sample() -> protocol.Protocol:
    return protocol.Protocol(
        research_objective="Does X reduce Y?",
        population="adults", intervention="GLP-1 RA", comparator="placebo", outcome="MACE",
        study_design="claims", study_year_period="2022-2026", study_type="observational cohort",
        inclusion=["Adult population", "Published in study period"],
        exclusion=["Case report"],
        scope_string="Adults on GLP-1 RA vs placebo for MACE, observational only.",
    )


def test_save_and_load_round_trip(tmp_path):
    p = _sample()
    path = tmp_path / "protocol.json"
    p.save(path)

    loaded = protocol.Protocol.load(path)
    assert loaded == p


def test_to_markdown_includes_every_field_and_criteria():
    md = _sample().to_markdown("demo-slug", ["pubmed", "web"])

    assert "demo-slug" in md
    assert "GLP-1 RA" in md
    assert "2022-2026" in md
    assert "observational cohort" in md
    assert "1. Adult population" in md
    assert "1. Case report" in md
    assert "pubmed, web" in md


def test_to_le_intent_json_matches_les_own_schema_shape():
    data = _sample().to_le_intent_json()

    assert set(data) == {"research_question", "picos", "inclusion", "exclusion", "scope_string"}
    assert set(data["picos"]) == {"population", "intervention", "comparator", "outcome", "study_design"}
    assert data["research_question"] == "Does X reduce Y?"
    # study_year_period/study_type are NOT top-level LE fields - they must already be
    # folded into inclusion/exclusion/scope_string upstream, matching LE's own schema
    # (living_evidence/tools/state/ledger.py's Picos/Protocol models).
    assert "study_year_period" not in data
    assert "study_type" not in data


def test_to_le_intent_json_accepts_a_separate_research_question():
    data = _sample().to_le_intent_json(research_question="A different phrasing")
    assert data["research_question"] == "A different phrasing"


# --- publication-type filters (RCT / systematic review / meta-analysis) -------

def test_publication_types_default_to_any_for_all_three():
    assert _sample().publication_types == {
        "rct": "any", "systematic_review": "any", "meta_analysis": "any",
    }


def test_load_tolerates_a_protocol_json_written_before_publication_types_existed(tmp_path):
    path = tmp_path / "protocol.json"
    path.write_text(json.dumps({
        "research_objective": "q", "population": "adults", "intervention": "X",
        "comparator": "none", "outcome": "Y",
    }), encoding="utf-8")

    loaded = protocol.Protocol.load(path)
    assert loaded.publication_types["rct"] == "any"


def test_publication_type_criteria_renders_one_include_and_one_exclude_line():
    p = _sample()
    p.publication_types = {"rct": "include", "systematic_review": "exclude", "meta_analysis": "exclude"}

    assert p.publication_type_criteria() == [
        "Include: randomized controlled trial (RCT)",
        "Exclude: systematic review, meta-analysis",
    ]


def test_publication_type_criteria_is_empty_when_every_choice_is_any():
    assert _sample().publication_type_criteria() == []


# --- study design / data source type as multi-selects -------------------------

def test_study_design_and_data_source_type_are_multi_select_lists():
    p = protocol.Protocol(research_objective="q", population="", intervention="",
                          comparator="", outcome="")
    assert p.study_design == [] and p.data_source_type == []
    assert "target trial emulation" in protocol.STUDY_DESIGNS
    assert "administrative claims" in protocol.DATA_SOURCE_TYPES


def test_a_legacy_free_text_study_design_is_coerced_to_a_list(tmp_path):
    """study_design used to be one free-text field ("claims, EHR") before it
    split into a study-design multi-select plus its own data-source-type
    multi-select -- an older protocol.json must still load."""
    path = tmp_path / "protocol.json"
    path.write_text(json.dumps({
        "research_objective": "q", "population": "p", "intervention": "i",
        "comparator": "c", "outcome": "o", "study_design": "cohort, claims",
    }), encoding="utf-8")

    assert protocol.Protocol.load(path).study_design == ["cohort", "claims"]


def test_to_le_intent_json_joins_the_study_design_list_into_les_string_field():
    p = _sample()
    p.study_design = ["target trial emulation", "cohort (other)"]

    picos = p.to_le_intent_json()["picos"]
    assert picos["study_design"] == "target trial emulation, cohort (other)"


# --- categorized criteria ------------------------------------------------------

def test_criteria_are_categorized_by_pico_component_with_include_exclude_buckets():
    p = _sample()
    assert set(p.criteria) == set(protocol.CRITERIA_CATEGORIES)
    assert p.criteria["population"] == {"include": [], "exclude": []}


def test_flat_inclusion_exclusion_are_derived_from_the_categorized_criteria():
    """LE's ledger only takes two flat lists, so the categorized structure the
    form edits has to flatten back down for `to_le_intent_json` -- and the
    criterion text itself carries no "Include:"/"Exclude:" prefix, the bucket
    it sits in says which it is."""
    p = protocol.Protocol(
        research_objective="q", population="p", intervention="i", comparator="c", outcome="o",
        criteria={
            "population": {"include": ["Adults with type 2 diabetes"], "exclude": ["Preclinical only"]},
            "outcome": {"include": ["Any cancer outcome"], "exclude": []},
        },
    )

    assert p.inclusion == ["Adults with type 2 diabetes", "Any cancer outcome"]
    assert p.exclusion == ["Preclinical only"]
    assert not any(c.startswith(("Include:", "Exclude:")) for c in p.inclusion + p.exclusion)


def test_flat_criteria_are_left_alone_when_no_categorized_criteria_were_given():
    p = _sample()  # legacy shape: flat inclusion/exclusion, no categories filled in
    assert p.inclusion == ["Adult population", "Published in study period"]


# --- editable query drafts -----------------------------------------------------

def test_keywords_and_query_overrides_round_trip(tmp_path):
    p = _sample()
    p.keywords = {"population": ["adults", "T2D"]}
    p.query_overrides = {"pubmed": "a hand-edited query"}
    path = tmp_path / "protocol.json"
    p.save(path)

    loaded = protocol.Protocol.load(path)
    assert loaded.keywords["population"] == ["adults", "T2D"]
    assert loaded.query_overrides["pubmed"] == "a hand-edited query"


def test_to_markdown_includes_the_publication_type_choices():
    p = _sample()
    p.publication_types = {"rct": "any", "systematic_review": "exclude", "meta_analysis": "exclude"}

    assert "Exclude: systematic review, meta-analysis" in p.to_markdown("s", [])
