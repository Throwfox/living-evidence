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
