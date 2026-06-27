from living_evidence.agent.openrouter_extractor import _system_for


def test_base_tail_documents_new_fields():
    sys = _system_for("primary")
    # extended estimand attributes
    assert "variable_endpoint" in sys
    assert "population_summary_measure" in sys
    # per-facet code lists + validation
    assert "code_list" in sys
    assert "validation" in sys
    # RWE methods block
    assert "rwe" in sys
    assert "confounding_adjustment_method" in sys


def test_synthesis_tier_requests_grade_and_synthesis():
    sys = _system_for("synthesis")
    assert "grade" in sys.lower()
    assert "synthesis" in sys.lower()
    # the five GRADE downgrade domains are named
    assert "indirectness" in sys.lower()


def test_case_report_tier_unaffected_and_still_null_findings():
    sys = _system_for("case_report")
    assert "CASE REPORT" in sys
    assert "NULL findings" in sys
