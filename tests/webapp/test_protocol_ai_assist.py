"""Narrow-PICO-with-AI and draft-criteria-with-AI: the two endpoints the
embedded literature-search form's postMessage handlers call. Both shell out
to literature-search's protocol-narrow/protocol-draft CLI (a real OpenRouter
call), so unlike test_protocol_embed.py's real-subprocess style, these
monkeypatch the launcher functions directly on the routes module -- the
network boundary this repo's tests never cross."""
import json
from pathlib import Path

import living_evidence.webapp.routes.protocol as protocol_routes


def _configure(config_path, **extra):
    cfg = {"literature_search_home": "/fake/lit-search", "openrouter_api_key": "sk-test", **extra}
    config_path.write_text(json.dumps(cfg), encoding="utf-8")


def _fake_run_protocol_ui(calls):
    def fn(home, *, slug, output_dir, mode, prefill_path=None, shell_brand=None,
           narrow_result_path=None, term_expansion_path=None, scope_baseline_path=None, runner=None):
        calls.append({
            "slug": slug, "output_dir": output_dir, "mode": mode,
            "prefill": json.loads(Path(prefill_path).read_text(encoding="utf-8")) if prefill_path else None,
            "narrow_result": (json.loads(Path(narrow_result_path).read_text(encoding="utf-8"))
                              if narrow_result_path else None),
            "term_expansion": (json.loads(Path(term_expansion_path).read_text(encoding="utf-8"))
                               if term_expansion_path else None),
            "scope_baseline": (json.loads(Path(scope_baseline_path).read_text(encoding="utf-8"))
                               if scope_baseline_path else None),
        })
        Path(output_dir, f"protocol-{slug}.html").write_text("<html>form</html>", encoding="utf-8")
        Path(output_dir, f"search-{slug}.html").write_text("<html>shell</html>", encoding="utf-8")

        class _Result:
            returncode = 0
            stdout = ""
            stderr = ""
        return _Result()
    return fn


PROTOCOL = {
    "research_objective": "Does drug X affect outcome Y?", "population": "patients",
    "intervention": "drug X", "comparator": "placebo", "outcome": "outcome Y",
    "study_design": "", "study_year_period": "2022-2026", "study_type": "",
    "inclusion": [], "exclusion": [], "scope_string": "",
}


# --- /protocol/narrow ----------------------------------------------------------

def test_narrow_404s_for_unknown_store(app_client):
    client, stores_root, config_path = app_client
    _configure(config_path)
    r = client.post("/store/nope/protocol/narrow", json={"protocol": PROTOCOL, "field": None, "existing": None})
    assert r.status_code == 404


def test_narrow_400s_when_openrouter_api_key_missing(app_client):
    client, stores_root, config_path = app_client
    config_path.write_text(json.dumps({"literature_search_home": "/fake/lit-search"}), encoding="utf-8")
    client.post("/stores", data={"slug": "demo"})

    r = client.post("/store/demo/protocol/narrow", json={"protocol": PROTOCOL, "field": None, "existing": None})
    assert r.status_code == 400


def test_narrow_calls_launcher_and_regenerates_form(app_client, monkeypatch):
    client, stores_root, config_path = app_client
    _configure(config_path)
    client.post("/stores", data={"slug": "demo"})

    narrow_calls = []

    def fake_run_protocol_narrow(home, *, input_path, output_path, api_key, model,
                                 field=None, existing_path=None, runner=None):
        narrow_calls.append({
            "input": json.loads(Path(input_path).read_text(encoding="utf-8")),
            "api_key": api_key, "model": model, "field": field,
            "existing": json.loads(Path(existing_path).read_text(encoding="utf-8")) if existing_path else None,
        })
        Path(output_path).write_text(json.dumps({
            "clarifying_questions": ["What condition?"],
            "options": {"population": [{"wording": "adults with T2D", "reasoning": "specific"}]},
            "note": None,
        }), encoding="utf-8")

        class _Result:
            returncode = 0
            stdout = ""
            stderr = ""
        return _Result()

    ui_calls = []
    monkeypatch.setattr(protocol_routes, "run_protocol_narrow", fake_run_protocol_narrow)
    monkeypatch.setattr(protocol_routes, "run_protocol_ui", _fake_run_protocol_ui(ui_calls))

    r = client.post("/store/demo/protocol/narrow",
                     json={"protocol": PROTOCOL, "field": "population", "existing": None})
    assert r.status_code == 200
    assert r.json()["ok"] is True

    assert narrow_calls[0]["input"] == PROTOCOL
    assert narrow_calls[0]["field"] == "population"
    assert narrow_calls[0]["api_key"] == "sk-test"

    assert ui_calls[0]["prefill"] == PROTOCOL
    assert ui_calls[0]["narrow_result"]["options"]["population"][0]["wording"] == "adults with T2D"


def test_narrow_400s_on_subprocess_failure(app_client, monkeypatch):
    client, stores_root, config_path = app_client
    _configure(config_path)
    client.post("/stores", data={"slug": "demo"})

    def failing(home, **kwargs):
        class _Result:
            returncode = 1
            stdout = ""
            stderr = "boom"
        return _Result()

    monkeypatch.setattr(protocol_routes, "run_protocol_narrow", failing)
    r = client.post("/store/demo/protocol/narrow", json={"protocol": PROTOCOL, "field": None, "existing": None})
    assert r.status_code == 400


# --- /protocol/draft-criteria ---------------------------------------------------

def test_draft_criteria_calls_launcher_and_merges_into_regenerated_prefill(app_client, monkeypatch):
    client, stores_root, config_path = app_client
    _configure(config_path)
    client.post("/stores", data={"slug": "demo"})

    def fake_run_protocol_draft_criteria(home, *, input_path, output_path, api_key, model, runner=None):
        Path(output_path).write_text(json.dumps({
            "criteria": {"population": {"include": ["Human study of drug X reporting outcome Y"],
                                        "exclude": ["Preclinical only"]}},
            "inclusion": ["Human study of drug X reporting outcome Y"],
            "exclusion": ["Preclinical only"],
            "scope_string": "Adults on drug X vs placebo for outcome Y.",
            "note": None,
        }), encoding="utf-8")

        class _Result:
            returncode = 0
            stdout = ""
            stderr = ""
        return _Result()

    ui_calls = []
    monkeypatch.setattr(protocol_routes, "run_protocol_draft_criteria", fake_run_protocol_draft_criteria)
    monkeypatch.setattr(protocol_routes, "run_protocol_ui", _fake_run_protocol_ui(ui_calls))

    r = client.post("/store/demo/protocol/draft-criteria", json={"protocol": PROTOCOL})
    assert r.status_code == 200
    assert r.json()["ok"] is True

    prefill = ui_calls[0]["prefill"]
    assert prefill["inclusion"] == ["Human study of drug X reporting outcome Y"]
    assert prefill["exclusion"] == ["Preclinical only"]
    assert prefill["scope_string"] == "Adults on drug X vs placebo for outcome Y."
    assert prefill["population"] == "patients"  # other fields preserved from the posted draft


def test_draft_criteria_400s_when_openrouter_api_key_missing(app_client):
    client, stores_root, config_path = app_client
    config_path.write_text(json.dumps({"literature_search_home": "/fake/lit-search"}), encoding="utf-8")
    client.post("/stores", data={"slug": "demo"})

    r = client.post("/store/demo/protocol/draft-criteria", json={"protocol": PROTOCOL})
    assert r.status_code == 400


# --- /protocol/draft-picos -------------------------------------------------------

def test_draft_picos_merges_all_seven_fields_preserving_criteria(app_client, monkeypatch):
    client, stores_root, config_path = app_client
    _configure(config_path)
    client.post("/stores", data={"slug": "demo"})

    def fake_run_protocol_draft_picos(home, *, input_path, output_path, api_key, model, runner=None):
        Path(output_path).write_text(json.dumps({
            "population": "adults with type 2 diabetes", "intervention": "semaglutide",
            "comparator": "non-user", "outcome": "colorectal cancer incidence",
            "study_design": ["target trial emulation"],
            "data_source_type": ["administrative claims"], "study_year_period": "2018-2026",
            "study_type": "target-trial-emulation", "note": None,
        }), encoding="utf-8")

        class _Result:
            returncode = 0
            stdout = ""
            stderr = ""
        return _Result()

    posted = {**PROTOCOL, "inclusion": ["already here"], "scope_string": "already here too"}
    ui_calls = []
    monkeypatch.setattr(protocol_routes, "run_protocol_draft_picos", fake_run_protocol_draft_picos)
    monkeypatch.setattr(protocol_routes, "run_protocol_ui", _fake_run_protocol_ui(ui_calls))

    r = client.post("/store/demo/protocol/draft-picos", json={"protocol": posted})
    assert r.status_code == 200
    assert r.json()["ok"] is True

    prefill = ui_calls[0]["prefill"]
    assert prefill["population"] == "adults with type 2 diabetes"
    assert prefill["study_design"] == ["target trial emulation"]
    assert prefill["data_source_type"] == ["administrative claims"]
    assert prefill["study_year_period"] == "2018-2026"
    assert prefill["study_type"] == "target-trial-emulation"
    assert prefill["inclusion"] == ["already here"]  # untouched by this action
    assert prefill["scope_string"] == "already here too"


def test_draft_picos_400s_when_openrouter_api_key_missing(app_client):
    client, stores_root, config_path = app_client
    config_path.write_text(json.dumps({"literature_search_home": "/fake/lit-search"}), encoding="utf-8")
    client.post("/stores", data={"slug": "demo"})

    r = client.post("/store/demo/protocol/draft-picos", json={"protocol": PROTOCOL})
    assert r.status_code == 400


# --- /protocol/draft-queries ------------------------------------------------------

def test_draft_queries_sets_term_expansion_without_touching_prefill(app_client, monkeypatch):
    client, stores_root, config_path = app_client
    _configure(config_path)
    client.post("/stores", data={"slug": "demo"})

    def fake_run_protocol_draft_queries(home, *, input_path, output_path, api_key, model, runner=None):
        Path(output_path).write_text(json.dumps({
            "population_terms": ["patients", "adults"], "intervention_terms": ["drug X"],
            "outcome_terms": ["outcome Y"], "study_type_terms": [], "note": None,
        }), encoding="utf-8")

        class _Result:
            returncode = 0
            stdout = ""
            stderr = ""
        return _Result()

    ui_calls = []
    monkeypatch.setattr(protocol_routes, "run_protocol_draft_queries", fake_run_protocol_draft_queries)
    monkeypatch.setattr(protocol_routes, "run_protocol_ui", _fake_run_protocol_ui(ui_calls))

    r = client.post("/store/demo/protocol/draft-queries", json={"protocol": PROTOCOL})
    assert r.status_code == 200
    assert r.json()["ok"] is True

    assert ui_calls[0]["prefill"] == PROTOCOL  # unchanged -- this action doesn't touch PICO fields
    assert ui_calls[0]["term_expansion"]["population_terms"] == ["patients", "adults"]


def test_draft_queries_400s_when_openrouter_api_key_missing(app_client):
    client, stores_root, config_path = app_client
    config_path.write_text(json.dumps({"literature_search_home": "/fake/lit-search"}), encoding="utf-8")
    client.post("/stores", data={"slug": "demo"})

    r = client.post("/store/demo/protocol/draft-queries", json={"protocol": PROTOCOL})
    assert r.status_code == 400
