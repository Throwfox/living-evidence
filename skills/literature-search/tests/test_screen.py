from lit_search import screen


def test_preprint_source_auto_excludes_without_llm_call():
    calls = []

    def complete_json(prompt):
        calls.append(prompt)
        return {"decision": "include", "confidence": "high"}

    record = {"paper_id": "PMID:1", "title": "x", "journal": "medRxiv preprint", "abstract": "abc"}
    entry = screen.screen_record(record, {}, [], complete_json)

    assert entry["final_decision"] == "exclude"
    assert calls == []  # a clear preprint never needs an LLM call


def test_missing_abstract_routes_to_pending_without_llm_call():
    calls = []

    def complete_json(prompt):
        calls.append(prompt)
        return {}

    record = {"paper_id": "PMID:2", "title": "x", "abstract": None}
    entry = screen.screen_record(record, {}, [], complete_json)

    assert entry["final_decision"] == "pending"
    assert calls == []


def test_clear_on_topic_signal_auto_includes():
    def complete_json(prompt):
        return {
            "decision": "include", "confidence": "high",
            "extracted_I": "GLP-1 RA", "extracted_O": "MACE",
        }

    record = {"paper_id": "PMID:3", "title": "x", "abstract": "abc"}
    entry = screen.screen_record(record, {}, [], complete_json)

    assert entry["final_decision"] == "include"
    assert entry["extracted_I"] == "GLP-1 RA"


def test_clear_off_topic_signal_auto_excludes():
    def complete_json(prompt):
        return {"decision": "exclude", "confidence": "high"}

    record = {"paper_id": "PMID:4", "title": "x", "abstract": "abc"}
    entry = screen.screen_record(record, {}, [], complete_json)

    assert entry["final_decision"] == "exclude"


def test_ambiguous_signal_routes_to_human_review():
    def complete_json(prompt):
        return {"decision": "unsure", "confidence": "low"}

    record = {"paper_id": "PMID:5", "title": "x", "abstract": "abc"}
    entry = screen.screen_record(record, {}, [], complete_json)

    assert entry["final_decision"] == "pending"


def test_llm_outage_fails_open_to_human_review():
    def boom(prompt):
        raise RuntimeError("network down")

    record = {"paper_id": "PMID:6", "title": "x", "abstract": "abc"}
    entry = screen.screen_record(record, {}, [], boom)

    assert entry["final_decision"] == "pending"
    assert entry["llm_decision"] is None


def test_prompt_includes_pico_and_exclude_keywords():
    prompt = screen.build_prompt(
        {
            "research_objective": "obj", "P": "adults", "I": "GLP-1",
            "C": "placebo", "O": "MACE", "data_source_type": "claims",
        },
        "some abstract text",
        ["case report", "editorial"],
    )
    assert "adults" in prompt
    assert "case report, editorial" in prompt
    assert "some abstract text" in prompt
