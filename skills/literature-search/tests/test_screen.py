from lit_search import screen

PROTOCOL = {
    "research_objective": "obj", "P": "adults", "I": "GLP-1 RA", "C": "placebo", "O": "MACE",
    "study_design": "claims", "study_year_period": "2022-2026", "study_type": "observational cohort",
    "inclusion": ["Adult population", "Published in study period"],
    "exclusion": ["Case report"],
}


def test_preprint_source_auto_excludes_without_llm_call():
    calls = []

    def complete_json(prompt):
        calls.append(prompt)
        return {"decision": "include", "confidence": "high"}

    record = {"paper_id": "PMID:1", "title": "x", "journal": "medRxiv preprint", "abstract": "abc"}
    entry = screen.screen_record(record, PROTOCOL, [], complete_json)

    assert entry["final_decision"] == "exclude"
    assert calls == []  # a clear preprint never needs an LLM call


def test_missing_abstract_routes_to_pending_without_llm_call():
    calls = []

    def complete_json(prompt):
        calls.append(prompt)
        return {}

    record = {"paper_id": "PMID:2", "title": "x", "abstract": None}
    entry = screen.screen_record(record, PROTOCOL, [], complete_json)

    assert entry["final_decision"] == "pending"
    assert calls == []


def test_all_inclusion_met_no_exclusion_triggered_high_confidence_includes():
    def complete_json(prompt):
        return {
            "decision": "include", "confidence": "high",
            "inclusion_met": [True, True], "exclusion_triggered": [False],
        }

    record = {"paper_id": "PMID:3", "title": "x", "abstract": "abc"}
    entry = screen.screen_record(record, PROTOCOL, [], complete_json)

    assert entry["final_decision"] == "include"
    assert entry["inclusion_met"] == [True, True]


def test_exclusion_triggered_excludes_regardless_of_inclusion_met():
    def complete_json(prompt):
        return {
            "decision": "include", "confidence": "high",
            "inclusion_met": [True, True], "exclusion_triggered": [True],
        }

    record = {"paper_id": "PMID:4", "title": "x", "abstract": "abc"}
    entry = screen.screen_record(record, PROTOCOL, [], complete_json)

    assert entry["final_decision"] == "exclude"


def test_partial_inclusion_routes_to_human_review():
    def complete_json(prompt):
        return {
            "decision": "unsure", "confidence": "high",
            "inclusion_met": [True, False], "exclusion_triggered": [False],
        }

    record = {"paper_id": "PMID:5", "title": "x", "abstract": "abc"}
    entry = screen.screen_record(record, PROTOCOL, [], complete_json)

    assert entry["final_decision"] == "pending"


def test_low_confidence_routes_to_human_review_even_if_criteria_look_clear():
    def complete_json(prompt):
        return {
            "decision": "include", "confidence": "low",
            "inclusion_met": [True, True], "exclusion_triggered": [False],
        }

    record = {"paper_id": "PMID:6", "title": "x", "abstract": "abc"}
    entry = screen.screen_record(record, PROTOCOL, [], complete_json)

    assert entry["final_decision"] == "pending"


def test_no_criteria_defined_falls_back_to_plain_decision_signal():
    empty_protocol = {"research_objective": "obj", "P": "a", "I": "i", "C": "c", "O": "o"}

    def complete_json(prompt):
        return {"decision": "exclude", "confidence": "high"}

    record = {"paper_id": "PMID:7", "title": "x", "abstract": "abc"}
    entry = screen.screen_record(record, empty_protocol, [], complete_json)

    assert entry["final_decision"] == "exclude"


def test_llm_outage_fails_open_to_human_review():
    def boom(prompt):
        raise RuntimeError("network down")

    record = {"paper_id": "PMID:8", "title": "x", "abstract": "abc"}
    entry = screen.screen_record(record, PROTOCOL, [], boom)

    assert entry["final_decision"] == "pending"
    assert entry["llm_decision"] is None


def test_prompt_includes_criteria_pico_and_exclude_keywords():
    prompt = screen.build_prompt(PROTOCOL, "some abstract text", ["case report", "editorial"])

    assert "adults" in prompt
    assert "2022-2026" in prompt
    assert "1. Adult population" in prompt
    assert "1. Case report" in prompt
    assert "case report, editorial" in prompt
    assert "some abstract text" in prompt


def test_prompt_marks_missing_criteria_explicitly():
    protocol = {"research_objective": "obj", "P": "a", "I": "i", "C": "c", "O": "o"}
    prompt = screen.build_prompt(protocol, "abstract", [])
    assert "(none specified)" in prompt
