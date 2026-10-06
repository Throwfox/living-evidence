import json

from lit_search import state


def test_new_state_has_documented_defaults():
    s = state.SearchState(slug="demo", base_folder=".")
    assert s.current_phase == 1
    assert s.wos_session == {"authenticated": False}
    assert s.wos_config == {"api_key_present": False}
    assert s.embase_config == {"api_key_present": False, "insttoken_present": False}
    assert set(s.phase_counts) == set(state.PHASE_COUNT_KEYS)
    assert all(v == 0 for v in s.phase_counts.values())


def test_save_and_load_round_trip(tmp_path):
    s = state.SearchState(slug="demo", base_folder="/x")
    s.resource_paths = ["pubmed", "web"]
    s.phase_counts["retrieved"] = 3
    path = tmp_path / "search_state.json"
    s.save(path)

    loaded = state.SearchState.load(path)
    assert loaded.slug == "demo"
    assert loaded.resource_paths == ["pubmed", "web"]
    assert loaded.phase_counts["retrieved"] == 3


def test_load_ignores_unknown_keys(tmp_path):
    path = tmp_path / "search_state.json"
    path.write_text(json.dumps({"slug": "demo", "base_folder": ".", "unknown_field": 1}))
    loaded = state.SearchState.load(path)
    assert loaded.slug == "demo"
    assert not hasattr(loaded, "unknown_field")


def test_screening_results_append_and_resume(tmp_path):
    path = tmp_path / "screening_results.jsonl"
    assert state.load_screening_results(path) == []
    assert state.seen_paper_ids(path) == set()

    state.append_screening_result(path, {"paper_id": "PMID:1", "final_decision": "pending"})
    state.append_screening_result(path, {"paper_id": "PMID:2", "final_decision": "include"})

    assert state.seen_paper_ids(path) == {"PMID:1", "PMID:2"}
    assert len(state.load_screening_results(path)) == 2


def test_rewrite_screening_results_updates_in_place(tmp_path):
    path = tmp_path / "screening_results.jsonl"
    state.append_screening_result(path, {"paper_id": "PMID:1", "final_decision": "pending"})

    records = state.load_screening_results(path)
    records[0]["final_decision"] = "include"
    state.rewrite_screening_results(path, records)

    reloaded = state.load_screening_results(path)
    assert reloaded[0]["final_decision"] == "include"
