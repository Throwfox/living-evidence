"""Offline tests for PICOS refine: deterministic vagueness, fail-open augmentation,
the OpenRouter backend (fake `post`), and the `intent refine` CLI wiring."""
import json

import pytest

from living_evidence.tools.intent.refine import (
    RefineUnreachable, detect_vague_fields, refine_picos,
)


# --- deterministic vagueness pre-check --------------------------------------

def test_generic_population_is_vague():
    v = detect_vague_fields({"population": "patients", "intervention": "GLP-1 RA",
                             "outcome": "cancer incidence"})
    assert "population" in v and "intervention" not in v and "outcome" not in v


def test_specific_complete_picos_is_not_vague():
    v = detect_vague_fields({"population": "adults with type 2 diabetes or obesity",
                             "intervention": "semaglutide", "comparator": "non-user",
                             "outcome": "colorectal cancer", "study_design": "cohort"})
    assert v == {}


def test_empty_fields_flagged_for_every_component():
    v = detect_vague_fields({"population": "", "comparator": None})
    assert v["population"] == "empty" and v["comparator"] == "empty"


def test_comparator_any_none_not_flagged_generic():
    # comparator generic-but-non-empty is a legitimate answer, not vagueness
    v = detect_vague_fields({"population": "adults with T2D", "intervention": "GLP-1 RA",
                             "comparator": "any/none", "outcome": "pancreatic cancer"})
    assert "comparator" not in v


# --- orchestration: fail-open ------------------------------------------------

def test_no_agent_returns_deterministic_only():
    r = refine_picos({"population": "patients"}, "does GLP-1 cause cancer?")
    assert r["llm"] is False
    assert r["clarifying_questions"] == [] and r["options"] == {}
    assert "population" in r["vague_fields"] and "note" in r


class _FakeAgent:
    def __init__(self, out=None, exc=None):
        self._out, self._exc = out, exc
        self.received_field = "NOT_CALLED"

    def refine_picos(self, picos, rq, field=None):
        self.received_field = field
        if self._exc:
            raise self._exc
        return self._out


def test_agent_success_keeps_wellshaped_options_capped_at_three():
    agent = _FakeAgent(out={
        "clarifying_questions": ["Which cancer types?"],
        "options": {
            "population": [
                {"wording": "adults with type 2 diabetes or obesity", "reasoning": "broadens to at-risk population"},
                {"wording": "adults with type 2 diabetes and pre-existing hypertension", "reasoning": "narrows to hypertensive subgroup"},
                {"wording": "adults aged 40-70 with type 2 diabetes", "reasoning": "adds an age boundary"},
                {"wording": "a fourth option that should be dropped", "reasoning": "over the cap"},
            ],
            "bogus_key": [{"wording": "ignored", "reasoning": "ignored"}],
        }})
    r = refine_picos({"population": "patients"}, "GLP-1 and cancer", agent=agent)
    assert r["llm"] is True
    assert r["clarifying_questions"] == ["Which cancer types?"]
    assert list(r["options"].keys()) == ["population"]
    assert len(r["options"]["population"]) == 3
    assert r["options"]["population"][0] == {
        "wording": "adults with type 2 diabetes or obesity",
        "reasoning": "broadens to at-risk population"}


def test_agent_options_with_malformed_entries_are_dropped():
    agent = _FakeAgent(out={
        "clarifying_questions": [],
        "options": {
            "population": "not a list",                       # whole field dropped
            "intervention": [{"wording": ""}, "not a dict",     # both entries dropped
                             {"wording": "GLP-1 RA use"}],       # kept, reasoning defaults to ""
            "outcome": [],                                      # empty list -> field absent from result
        }})
    r = refine_picos({}, "rq", agent=agent)
    assert "population" not in r["options"]
    assert "outcome" not in r["options"]
    assert r["options"]["intervention"] == [{"wording": "GLP-1 RA use", "reasoning": ""}]


def test_agent_options_not_a_dict_is_empty():
    agent = _FakeAgent(out={"clarifying_questions": [], "options": ["not", "a", "dict"]})
    r = refine_picos({}, "rq", agent=agent)
    assert r["options"] == {}


def test_agent_unreachable_falls_back_to_deterministic():
    agent = _FakeAgent(exc=RefineUnreachable("boom"))
    r = refine_picos({"population": "patients"}, "q", agent=agent)
    assert r["llm"] is False and "unreachable" in r["note"]
    assert "population" in r["vague_fields"]


def test_field_scoped_call_forwards_field_and_filters_result():
    agent = _FakeAgent(out={
        "clarifying_questions": ["Ignored, not about population"],
        "options": {
            "population": [{"wording": "adults with T2D", "reasoning": "core condition"}],
            "intervention": [{"wording": "should be dropped", "reasoning": "not asked about"}],
        }})
    r = refine_picos({"population": "patients"}, "rq", agent=agent, field="population")
    assert agent.received_field == "population"
    assert list(r["options"].keys()) == ["population"]
    assert "intervention" not in r["options"]


def test_field_scoped_call_with_no_matching_field_in_response_is_empty():
    agent = _FakeAgent(out={"clarifying_questions": [], "options": {"intervention": [{"wording": "x"}]}})
    r = refine_picos({}, "rq", agent=agent, field="population")
    assert r["options"] == {}


def test_unscoped_call_passes_field_none():
    agent = _FakeAgent(out={"clarifying_questions": [], "options": {}})
    refine_picos({}, "rq", agent=agent)
    assert agent.received_field is None


# --- OpenRouter backend (fake post) -----------------------------------------

def _fake_post(content: str):
    payload = {"choices": [{"message": {"content": content}}]}
    return lambda url, headers, body: json.dumps(payload).encode()


def test_backend_parses_json_content():
    from living_evidence.agent.openrouter_intent import OpenRouterIntentRefiner
    body = json.dumps({"clarifying_questions": ["Q1"],
                       "options": {"outcome": [{"wording": "colorectal cancer incidence",
                                                "reasoning": "specific endpoint"}]}})
    r = OpenRouterIntentRefiner("k", "m", post=_fake_post(body))
    out = r.refine_picos({"population": "patients"}, "rq")
    assert out["clarifying_questions"] == ["Q1"]
    assert out["options"]["outcome"] == [{"wording": "colorectal cancer incidence",
                                          "reasoning": "specific endpoint"}]


def test_backend_strips_code_fences():
    from living_evidence.agent.openrouter_intent import OpenRouterIntentRefiner
    fenced = "```json\n" + json.dumps({"clarifying_questions": [], "options": {}}) + "\n```"
    r = OpenRouterIntentRefiner("k", "m", post=_fake_post(fenced))
    out = r.refine_picos({}, "rq")
    assert out == {"clarifying_questions": [], "options": {}}


def test_backend_network_error_raises_unreachable():
    from living_evidence.agent.openrouter_intent import OpenRouterIntentRefiner

    def boom(url, headers, body):
        raise OSError("no network")

    r = OpenRouterIntentRefiner("k", "m", post=boom)
    with pytest.raises(RefineUnreachable):
        r.refine_picos({}, "rq")


def test_backend_unparseable_raises_unreachable():
    from living_evidence.agent.openrouter_intent import OpenRouterIntentRefiner
    r = OpenRouterIntentRefiner("k", "m", post=_fake_post("not json"))
    with pytest.raises(RefineUnreachable):
        r.refine_picos({}, "rq")


def test_backend_field_scoped_message_includes_focus_instruction():
    from living_evidence.agent.openrouter_intent import OpenRouterIntentRefiner
    captured = {}

    def capture_post(url, headers, body):
        captured["body"] = json.loads(body)
        payload = {"choices": [{"message": {"content": json.dumps(
            {"clarifying_questions": [], "options": {}})}}]}
        return json.dumps(payload).encode()

    r = OpenRouterIntentRefiner("k", "m", post=capture_post)
    r.refine_picos({"population": "patients"}, "rq", field="population")
    user_message = captured["body"]["messages"][1]["content"]
    assert "Focus ONLY on the 'population' component" in user_message


def test_backend_unscoped_message_has_no_focus_instruction():
    from living_evidence.agent.openrouter_intent import OpenRouterIntentRefiner
    captured = {}

    def capture_post(url, headers, body):
        captured["body"] = json.loads(body)
        payload = {"choices": [{"message": {"content": json.dumps(
            {"clarifying_questions": [], "options": {}})}}]}
        return json.dumps(payload).encode()

    r = OpenRouterIntentRefiner("k", "m", post=capture_post)
    r.refine_picos({}, "rq")
    user_message = captured["body"]["messages"][1]["content"]
    assert "Focus ONLY" not in user_message


# --- CLI wiring (offline: no openrouter key -> deterministic fail-open) ------

def _write_draft(tmp_path, picos):
    p = tmp_path / "draft.json"
    p.write_text(json.dumps({"research_question": "GLP-1 and cancer?", "picos": picos}),
                 encoding="utf-8")
    return p


def _empty_config(tmp_path):
    c = tmp_path / "config.json"
    c.write_text(json.dumps({"models": {"classify": "x"}}), encoding="utf-8")  # no key
    return c


def test_cli_refine_from_draft_no_key_is_deterministic(tmp_path, capsys):
    from living_evidence.tools.schema.cli import main
    draft = _write_draft(tmp_path, {"population": "patients", "intervention": "GLP-1 RA"})
    rc = main(["intent-refine", "--store", str(tmp_path), "--config",
               str(_empty_config(tmp_path)), "--from", str(draft)])
    out = json.loads(capsys.readouterr().out)
    assert rc == 0
    assert out["llm"] is False
    assert "population" in out["vague_fields"]
    assert "note" in out


def test_cli_refine_bad_draft_errors(tmp_path, capsys):
    from living_evidence.tools.schema.cli import main
    bad = tmp_path / "nope.json"
    rc = main(["intent-refine", "--store", str(tmp_path), "--config",
               str(_empty_config(tmp_path)), "--from", str(bad)])
    out = json.loads(capsys.readouterr().out)
    assert rc == 1 and "error" in out


def test_cli_refine_from_state_protocol(tmp_path, capsys):
    from living_evidence.tools.schema.cli import main
    # init + intent to persist a vague protocol, then refine reads it from state
    main(["init", str(tmp_path), "--query", "glp1 cancer"])
    capsys.readouterr()
    proto = tmp_path / "proto.json"
    proto.write_text(json.dumps({
        "research_question": "GLP-1 and cancer?",
        "picos": {"population": "patients", "intervention": "GLP-1 RA",
                  "comparator": "none", "outcome": "outcomes", "study_design": "cohort"},
        "scope_string": "s"}), encoding="utf-8")
    main(["intent", "--store", str(tmp_path), "--from", str(proto)])
    capsys.readouterr()
    rc = main(["intent-refine", "--store", str(tmp_path),
               "--config", str(_empty_config(tmp_path))])
    out = json.loads(capsys.readouterr().out)
    assert rc == 0
    # bare-generic 'patients' population + 'outcomes' outcome flagged
    assert "population" in out["vague_fields"] and "outcome" in out["vague_fields"]


def test_cli_refine_no_state_no_draft_errors(tmp_path, capsys):
    from living_evidence.tools.schema.cli import main
    rc = main(["intent-refine", "--store", str(tmp_path),
               "--config", str(_empty_config(tmp_path))])
    out = json.loads(capsys.readouterr().out)
    assert rc == 1 and "error" in out
