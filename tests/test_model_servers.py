"""Models on another OpenAI-compatible server: where each call goes, what it carries, what
it costs, and that the steps run without an OpenRouter key. Offline: every transport here
is a stand-in, and the server and its models are made up."""
import io
import json
from urllib.error import HTTPError

import pytest

from living_evidence.agent import model_call, openrouter_judge
from living_evidence.agent.model_call import send_chat
from living_evidence.tools.config import config_warnings
from living_evidence.tools.cost.meter import BudgetExceeded, CostMeter, metering
from living_evidence.tools.cost.prices import price_table
from living_evidence.tools.effective_settings import effective_settings
from living_evidence.tools.model_servers import (
    ModelAccess, ModelServerError, model_access, read_servers, served_models)
from living_evidence.tools.schema import steps
from living_evidence.tools.schema.cli import main
from living_evidence.tools.schema.models import Claim, Facet, Finding
from living_evidence.tools.state.io import load_state
from tests.test_cli_extract_budget import project  # noqa: F401  (fixture)
from tests.test_completeness_check import needs_a_model

KEY = "sk-campus-SECRET"
CHAT = "https://llm.example.org/v1/chat/completions"
OPENROUTER = "https://openrouter.ai/api/v1/chat/completions"
CAMPUS = {"base_url": "https://llm.example.org/v1", "api_key": KEY,
          "models": ["demo-27b", "demo-31b-it", "demo-120b"], "timeout": 240}
SERVERS = {"model_servers": {"campus": CAMPUS}}
A, B, C = CAMPUS["models"]
EVERY_STEP = {
    "relevance_judge": {"reviewer_a_model": A, "reviewer_b_model": B, "tiebreaker_model": C},
    "extract": {"extractor_a_model": A, "extractor_b_model": B, "judge_model": C},
    "fidelity_judge": {"model": C}, "protocol_draft": {"model": C}, "models": {"intent": C},
    "synthesis": {"code": {"model_a": A, "model_b": B, "judge_model": C},
                  "label": {"model_a": A, "model_b": B, "judge_model": C}},
}
ONLY_SERVERS = {**SERVERS, **EVERY_STEP}


def _reply(content="{}", model="demo-27b", **usage):
    return json.dumps({"model": model, "choices": [{"message": {"content": content}, "finish_reason": "stop"}],
                       "usage": {"prompt_tokens": 1000, "completion_tokens": 500, **usage}}).encode()


def _http(code, headers=None):
    return HTTPError(CHAT, code, "refused", headers or {}, io.BytesIO(b"{}"))


class _Post:
    """Records each request; answers with the queued replies, then with the last one."""

    def __init__(self, *replies):
        self.replies = list(replies) or [_reply()]
        self.sent = []

    def __call__(self, url, headers, body):
        self.sent.append((url, headers, json.loads(body)))
        reply = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        if isinstance(reply, BaseException):
            raise reply
        return reply

    @property
    def bodies(self):
        return [body for _url, _headers, body in self.sent]


@pytest.fixture
def waits(monkeypatch):
    slept = []
    monkeypatch.setattr(model_call.time, "sleep", slept.append)
    return slept


# ---- the settings block ----------------------------------------------------------------

def _config(tmp_path, cfg):
    path = tmp_path / "config.json"
    path.write_text(json.dumps(cfg), encoding="utf-8")
    return path


def test_the_block_is_read_and_reported_as_a_known_setting(tmp_path):
    servers, problems = read_servers({"model_servers": {"_note": "x", "campus": {**CAMPUS, "_note": "x"}}})
    assert problems == [] and [s.name for s in servers] == ["campus"]
    assert servers[0].models == (A, B, C) and servers[0].timeout == 240
    assert config_warnings(_config(tmp_path, SERVERS)) == []
    assert served_models(SERVERS) == {A, B, C} and served_models({}) == set()


def test_a_trailing_slash_and_an_absent_time_limit_are_fine():
    access = model_access({"model_servers": {"campus": {
        "base_url": "https://llm.example.org/v1/", "api_key": KEY, "models": [A]}}}, [A])
    assert access.route(A).url == CHAT and access.server(A).timeout == 300


@pytest.mark.parametrize("entry, said", [
    ("https://llm.example.org/v1", "must be a block"),
    ({**CAMPUS, "base_url": None}, "base_url"),
    ({**CAMPUS, "base_url": "llm.example.org/v1"}, "base_url"),
    ({**CAMPUS, "models": []}, "models"),
    ({**CAMPUS, "models": "demo-27b"}, "models"),
    ({**CAMPUS, "timeout": 0}, "timeout"),
    ({**CAMPUS, "timeout": "300"}, "timeout"),
    ({**CAMPUS, "api_key": KEY + "\nmore"}, "api_key"),
    ({**CAMPUS, "api_key": 12}, "api_key"),
])
def test_a_wrong_entry_is_named_and_stops_a_run_instead_of_going_to_openrouter(tmp_path, entry, said):
    cfg = {"openrouter_api_key": "k", "model_servers": {"campus": entry}}
    text = "\n".join(config_warnings(_config(tmp_path, cfg)))
    assert "model_servers.campus" in text and said in text and "SECRET" not in text
    with pytest.raises(ModelServerError, match="model_servers.campus") as refused:
        model_access(cfg, [A])
    assert "SECRET" not in str(refused.value)


def test_a_misspelt_name_inside_a_server_is_reported(tmp_path):
    text = "\n".join(config_warnings(_config(tmp_path, {"model_servers": {"campus": {**CAMPUS, "url": "x"}}})))
    assert "model_servers.campus.url" in text


def test_a_model_on_two_servers_is_refused():
    cfg = {"model_servers": {"campus": CAMPUS, "lab": {**CAMPUS, "models": [B]}}}
    with pytest.raises(ModelServerError, match=B):
        model_access(cfg, [A])


def test_no_key_appears_when_one_of_these_is_printed():
    access = model_access({**SERVERS, "openrouter_api_key": "sk-or-SECRET"}, [A])
    for shown in (access, access.server(A), access.route(A), access.route("x/other")):
        assert "SECRET" not in repr(shown) and "SECRET" not in str(shown)


# ---- where a call goes, and what it carries ----------------------------------------------

def test_each_model_goes_to_its_own_server():
    access = model_access({**SERVERS, "openrouter_api_key": "or"}, [A, "x/other"])
    campus, other = access.route(A), access.route("x/other")
    assert campus.url == CHAT and campus.headers["Authorization"] == f"Bearer {KEY}"
    assert other.url == OPENROUTER and other.headers["Authorization"] == "Bearer or"
    assert campus.headers["Content-Type"] == other.headers["Content-Type"] == "application/json"


def test_a_server_without_a_key_gets_no_authorization():
    for key in (None, "", "REPLACE_ME"):
        access = model_access({"model_servers": {"campus": {**CAMPUS, "api_key": key}}}, [A])
        assert "Authorization" not in access.route(A).headers


PAYLOAD = {"messages": [{"role": "user", "content": "é"}], "temperature": 0, "max_tokens": 9,
           "response_format": {"type": "json_object"}, "provider": {"require_parameters": True},
           "usage": {"include": True}, "reasoning": {"effort": "low"}}


def test_openrouter_requests_are_sent_exactly_as_they_were_built():
    sent = []
    access = model_access({**SERVERS, "openrouter_api_key": "or"}, ["x/other"])
    payload = {"model": "x/other", **PAYLOAD}
    send_chat(lambda *request: sent.append(request) or b"{}", access, payload)
    assert sent == [(OPENROUTER, {"Authorization": "Bearer or", "Content-Type": "application/json"},
                     json.dumps(payload).encode())]


def test_openrouter_only_fields_are_left_out_and_reasoning_is_translated():
    post = _Post()
    payload = {"model": A, **PAYLOAD}
    send_chat(post, model_access(SERVERS, [A]), payload)
    assert post.bodies == [{"model": A, "messages": PAYLOAD["messages"], "temperature": 0, "max_tokens": 9,
                            "response_format": {"type": "json_object"}, "reasoning_effort": "low"}]
    assert "provider" in payload                     # the caller's own request is left as it was


def _claim():
    return Claim(claim_id="c", study_id="s", frame="PICO", population=Facet(label="Adults", quote="Adults"),
                 intervention=Facet(label="GLP-1 RA", quote="GLP-1 RA"), comparator=Facet(label="DPP-4i", quote="DPP-4i"),
                 outcome=Facet(label="cancer", quote="cancer"),
                 finding=Finding(effect="HR", value=0.84, ci=[0.73, 0.97], quote=TEXT.strip()))


TEXT = "Adults on GLP-1 RA vs DPP-4i: cancer HR 0.84 (0.73-0.97).\n"


def _judge(access, post):
    from living_evidence.agent.openrouter_judge import OpenRouterRelevanceJudge
    OpenRouterRelevanceJudge(access, A, post=post).judge("q", "s", "t", "a")


def _intent(access, post):
    from living_evidence.agent.openrouter_intent import OpenRouterIntentRefiner
    OpenRouterIntentRefiner(access, A, post=post).refine_picos({}, "q")


def _completeness(access, post):
    from living_evidence.agent.openrouter_fidelity import OpenRouterFidelityJudge
    OpenRouterFidelityJudge(access, A, post=post).settle("t", "a", [
        {"n": 1, "kind": "ratio", "measure": "HR", "value": "0.8", "low": None, "high": None, "percent": False, "text": "HR 0.8"}], [])


def _normalizer(access, post):
    from living_evidence.agent.openrouter_normalizer import OpenRouterFieldNormalizer
    from living_evidence.tools.normalize.vocab import Vocab
    OpenRouterFieldNormalizer(access, A, post=post).normalize("x", "outcome", Vocab.load("outcome"))


def _verifier(access, post):
    from living_evidence.agent.openrouter_verifier import OpenRouterClaimVerifier
    OpenRouterClaimVerifier(access, A, post=post, max_attempts=1).verify(_claim(), TEXT)


def _verify_judge(access, post):
    from living_evidence.agent.dual_verifier import DualVerifier
    DualVerifier(access, B, B, A, post=post, max_attempts=1)._judge(_claim(), TEXT, {"status": "verified"},
                                                                    {"status": "mismatch"})


def _extractor(access, post):
    from living_evidence.agent.openrouter_extractor import OpenRouterClaimExtractor
    OpenRouterClaimExtractor(access, A, post=post).extract(TEXT, "s", "t")


def _extraction_judge(access, post):
    from living_evidence.agent.dual_extractor import DualExtractorReconciler
    from living_evidence.tools.extract.chunks import plan_chunks
    chunk = plan_chunks(TEXT, max_chars=9000, overlap_chars=0, max_chunks=2).chunks[0]
    DualExtractorReconciler(access, B, B, A, post=post)._judge(chunk, "s", "t", [{}], [{}])


def _context_card(access, post):
    from living_evidence.agent.study_context import OpenRouterStudyContext
    OpenRouterStudyContext(access, A, post=post).write(TEXT, "t")


def _figures(access, post):
    from living_evidence.agent.figure_reader import FigureReader
    FigureReader(access, A, B, post=post, max_attempts=1).read(A, "F", "c", b"i", "image/png")


def _terms(access, post):
    from living_evidence.agent.json_chat import JsonChat
    JsonChat(access, post=post, max_attempts=1).ask(A, "s", "u", "v1")


def _drafting(access, post):
    from living_evidence.webapp.drafting import OpenRouterProtocolDrafter
    OpenRouterProtocolDrafter(access, A, post=post)._call("s", "u")


CALLERS = [_judge, _intent, _completeness, _normalizer, _verifier, _verify_judge, _extractor, _extraction_judge,
           _context_card, _figures, _terms, _drafting]


@pytest.mark.parametrize("call", CALLERS)
def test_every_kind_of_call_goes_to_the_server_that_has_its_model(call):
    post = _Post()
    try:
        call(model_access(SERVERS, [A]), post)
    except Exception:                                # "{}" is not a usable answer for each of them
        pass
    assert post.sent, "nothing was sent"
    for url, headers, body in post.sent:
        assert url == CHAT and headers["Authorization"] == f"Bearer {KEY}" and body["model"] == A
        assert not {"provider", "usage", "reasoning"} & set(body)


@pytest.mark.parametrize("call", CALLERS)
def test_every_kind_of_call_still_takes_a_plain_openrouter_key(call):
    post = _Post()
    try:
        call("or-key", post)
    except Exception:
        pass
    assert {url for url, _h, _b in post.sent} == {OPENROUTER}
    assert {headers["Authorization"] for _u, headers, _b in post.sent} == {"Bearer or-key"}


def test_one_run_can_use_both_and_the_record_says_which():
    from living_evidence.agent.dual_reviewer_judge import DualReviewerRelevanceJudge
    verdict = json.dumps({"relevant": True, "confidence": 0.9, "reason": "r", "study_class": None,
                          "study_design": None})
    post = _Post(_reply(verdict))
    access = model_access({**SERVERS, "openrouter_api_key": "or"}, [A, "x/other"])
    made = DualReviewerRelevanceJudge(access, A, "x/other", post=post).judge("q", "s", "t", "a")
    assert [url for url, _h, _b in post.sent] == [CHAT, OPENROUTER]
    assert [entry["backend"] for entry in made.decision_trace] == ["model_server", "openrouter"]
    assert made.backend == "model_server+openrouter" and KEY not in made.model_dump_json()


# ---- answers that are not an answer ------------------------------------------------------

def test_a_400_for_the_response_format_is_asked_again_once_without_it(waits):
    access = model_access(SERVERS, [A, B])
    post = _Post(_http(400), _reply("first"), _reply("second"))
    assert b"first" in send_chat(post, access, {"model": A, **PAYLOAD})
    assert ["response_format" in body for body in post.bodies] == [True, False] and waits == []
    send_chat(post, access, {"model": A, **PAYLOAD})     # known now: not offered to this model again
    send_chat(post, access, {"model": B, **PAYLOAD})     # another model is asked with it
    assert ["response_format" in body for body in post.bodies[2:]] == [False, True]


def test_a_400_that_stays_is_raised_after_the_one_retry(waits):
    access, post = model_access(SERVERS, [A]), _Post(_http(400))
    with pytest.raises(HTTPError):
        send_chat(post, access, {"model": A, **PAYLOAD})
    assert len(post.sent) == 2
    with pytest.raises(HTTPError):                       # it was not the format: still offered
        send_chat(post, access, {"model": A, **PAYLOAD})
    assert "response_format" in post.bodies[2]
    plain = _Post(_http(400))
    with pytest.raises(HTTPError):
        send_chat(plain, access, {"model": A, "messages": []})
    assert len(plain.sent) == 1


def test_the_existing_parsing_reads_an_answer_without_the_format(waits):
    from living_evidence.agent.openrouter_judge import OpenRouterRelevanceJudge
    fenced = '```json\n{"relevant": false, "confidence": 0.7, "reason": "animals", "study_class": null, "study_design": null}\n```'
    post = _Post(_http(400), _reply(fenced))
    made = OpenRouterRelevanceJudge(model_access(SERVERS, [A]), A, post=post).judge("q", "s", "t", "a")
    assert made.relevant is False and made.reason == "animals"


@pytest.mark.parametrize("code", [429, 500, 502, 503])
def test_a_busy_server_is_asked_again_after_longer_and_longer_waits(waits, code):
    post = _Post(_http(code), _http(code), _http(code), _reply("done"))
    assert b"done" in send_chat(post, model_access(SERVERS, [A]), {"model": A, **PAYLOAD})
    assert len(post.sent) == 4 and waits == sorted(waits) and len(set(waits)) == 3
    assert all("response_format" in body for body in post.bodies)


def test_a_server_that_stays_busy_is_given_up_on(waits):
    post = _Post(_http(429))
    with pytest.raises(HTTPError):
        send_chat(post, model_access(SERVERS, [A]), {"model": A, **PAYLOAD})
    assert len(post.sent) == len(model_call.WAITS) + 1 and sum(waits) >= 60       # a limit per minute has passed


def test_the_wait_the_server_asks_for_is_kept_within_a_limit(waits):
    post = _Post(_http(429, {"Retry-After": "17"}), _http(429, {"Retry-After": "86400"}),
                 _http(429, {"Retry-After": "soon"}), _reply())
    send_chat(post, model_access(SERVERS, [A]), {"model": A, **PAYLOAD})
    assert waits[0] == 17 and waits[1] == model_call.LONGEST_WAIT and waits[2] == model_call.WAITS[2]


def test_a_refused_key_is_not_asked_again(waits):
    post = _Post(_http(401))
    with pytest.raises(HTTPError):
        send_chat(post, model_access(SERVERS, [A]), {"model": A, **PAYLOAD})
    assert len(post.sent) == 1 and waits == []


def test_openrouter_keeps_the_retries_of_each_client(waits):
    post = _Post(_http(429))
    with pytest.raises(HTTPError):
        send_chat(post, ModelAccess("or"), {"model": "x/other", **PAYLOAD})
    assert len(post.sent) == 1 and waits == []


def _fake_urlopen(monkeypatch, reply):
    sent = []

    class _Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def urlopen(request, timeout=None):
        body = json.loads(request.data)
        sent.append({"url": request.full_url, "timeout": timeout, "auth": request.get_header("Authorization"),
                     "body": body})
        return _Resp(reply(body))

    monkeypatch.setattr(openrouter_judge.urllib.request, "urlopen", urlopen)
    return sent


def test_the_real_transport_waits_as_long_as_the_server_is_allowed(monkeypatch):
    from living_evidence.agent import openrouter_intent
    sent = _fake_urlopen(monkeypatch, lambda body: _reply())
    access = model_access({**SERVERS, "openrouter_api_key": "or"}, [A])
    for transport in (openrouter_judge._default_post, openrouter_intent._default_post):
        send_chat(transport, access, {"model": A, **PAYLOAD})
        send_chat(transport, access, {"model": "x/other", **PAYLOAD})
    assert [call["timeout"] for call in sent] == [240, 30, 240, 30]


# ---- what it costs -----------------------------------------------------------------------

def _meter(cfg, cap=None):
    return CostMeter(cap_usd=cap, prices=price_table(cfg), served=served_models(cfg))


def test_a_model_on_a_server_costs_nothing_whatever_its_reply_says(monkeypatch):
    # A server in front of others may answer under another name, or report a cost of its own.
    _fake_urlopen(monkeypatch, lambda body: _reply(model="hosted/other-name", cost=0.5))
    with metering(_meter(SERVERS, cap=1.0)) as meter:
        send_chat(openrouter_judge._default_post, model_access(SERVERS, [A]), {"model": A, **PAYLOAD})
    assert meter.spent_usd == 0 and meter.unpriced_calls == 0 and meter.calls == 1
    assert meter.summary()["by_model"] == {A: {"calls": 1, "usd": 0.0}}


def test_a_price_in_the_settings_is_used_and_the_cap_holds(monkeypatch):
    cfg = {**SERVERS, "pricing": {A: {"input_per_mtok": 1.0, "output_per_mtok": 2.0}}}
    sent = _fake_urlopen(monkeypatch, lambda body: _reply(model="hosted/other-name"))
    access = model_access(cfg, [A])
    with pytest.raises(BudgetExceeded):
        with metering(_meter(cfg, cap=0.003)) as meter:
            for _ in range(5):
                send_chat(openrouter_judge._default_post, access, {"model": A, **PAYLOAD})
    assert meter.spent_usd == pytest.approx(0.004) and len(sent) == 2      # $0.002 a call


def test_a_paid_model_beside_it_is_still_counted_and_capped(monkeypatch):
    cfg = {**SERVERS, "openrouter_api_key": "or"}
    _fake_urlopen(monkeypatch, lambda body: _reply(model=body["model"], cost=0.02))
    access = model_access(cfg, [A, "x/other"])
    with pytest.raises(BudgetExceeded):
        with metering(_meter(cfg, cap=0.03)) as meter:
            for model in (A, "x/other", A, "x/other", A):
                send_chat(openrouter_judge._default_post, access, {"model": model, **PAYLOAD})
    assert meter.spent_usd == pytest.approx(0.04)


def test_dry_runs_know_the_price(project, capsys):  # noqa: F811
    store, cfg = project
    _with_a_finding(store)
    for servers, unknown in ((ONLY_SERVERS, False), (EVERY_STEP, True)):      # the same models, on no server
        cfg.write_text(json.dumps(servers), encoding="utf-8")
        for command in ("extract", "fidelity", "label"):
            assert main([command, "--store", str(store), "--config", str(cfg), "--dry-run"]) == 0
            out, err = capsys.readouterr()
            plan = json.loads(out)
            cost = plan.get("estimated_cost_usd") or plan
            assert plan.get("planned_calls") or plan["calls"], command
            assert cost["expected"] == cost["high"] == 0, command
            assert bool(plan.get("unpriced_models")) is unknown, command
            assert ("No price is known" in out + err) is (unknown and command == "extract"), command


# ---- no OpenRouter key ---------------------------------------------------------------------

def test_the_key_is_asked_for_only_when_a_model_needs_it():
    assert model_access(SERVERS, [A, B, C]) is not None
    assert model_access(SERVERS, [A, "x/other"]) is None and model_access({}, ["x/other"]) is None
    with pytest.raises(ValueError):                    # never "Bearer None"
        model_access(SERVERS, [A]).route("x/other")


ANSWERS = {
    "claims": json.dumps([]),
    "label": json.dumps({"analysis_type": "main", "adjustment": "fully_adjusted", "population_scope": "whole",
                         "author_primary": None, "orientation": "as_listed", "reason": "stated"}),
}


def test_extraction_runs_with_only_a_model_server(project, monkeypatch, capsys):  # noqa: F811
    store, cfg = project
    cfg.write_text(json.dumps(ONLY_SERVERS), encoding="utf-8")
    sent = _fake_urlopen(monkeypatch, lambda body: _reply("[]" if "JSON array" in str(body["messages"][-1]) else "{}"))
    assert main(["extract", "--store", str(store), "--config", str(cfg), "--quiet"]) == 0
    out, err = capsys.readouterr()
    assert json.loads(out)["spent_usd"] == 0 and sent
    assert {call["url"] for call in sent} == {CHAT} and {call["auth"] for call in sent} == {f"Bearer {KEY}"}
    assert load_state(store).spend_usd == {"extract": 0.0}        # recorded, as nothing
    assert "cost: $0.00" in err and "campus" in err and "SECRET" not in out + err
    stored = "".join(p.read_text(encoding="utf-8", errors="replace") for p in store.rglob("*") if p.is_file())
    assert "SECRET" not in stored and "llm.example.org" not in stored


def _with_a_finding(store):
    from living_evidence.tools.schema.mdio import write_node
    (store / "claims").mkdir(exist_ok=True)
    claim = _claim()
    claim.claim_id, claim.study_id = "c_1", "s_1"
    write_node(claim, store / "claims" / "c_1.json")
    needs_a_model(store)


def test_the_term_steps_and_the_completeness_check_run_with_only_a_model_server(project, monkeypatch, capsys):  # noqa: F811
    store, cfg = project
    _with_a_finding(store)
    cfg.write_text(json.dumps(ONLY_SERVERS), encoding="utf-8")
    sent = _fake_urlopen(monkeypatch, lambda body: _reply(
        '{"numbers": []}' if "NUMBERS" in body["messages"][0]["content"] else ANSWERS["label"]))
    assert main(["label", "--store", str(store), "--config", str(cfg)]) == 0
    assert json.loads(capsys.readouterr().out)["labelled"] == 1
    labelled = len(sent)
    assert labelled and all(call["body"]["reasoning_effort"] == "low" for call in sent)
    assert main(["fidelity", "--store", str(store), "--config", str(cfg), "--quiet"]) == 0
    assert json.loads(capsys.readouterr().out)["judge"] == "on" and len(sent) > labelled
    assert {call["url"] for call in sent} == {CHAT}


def test_standardizing_terms_starts_with_only_a_model_server(project, monkeypatch):  # noqa: F811
    import living_evidence.tools.synthesis.code_run as code_run
    store, cfg = project

    class _Index:
        def release(self):
            return "made up"

    monkeypatch.setattr(steps, "open_vocabulary", lambda *a: _Index())
    seen = {}
    monkeypatch.setattr(code_run, "run_codes", lambda store, coder, *a, **kw: seen.update(coder=coder) or {
        "claims": 0, "claims_fully_coded": 0, "distinct_labels": 0, "labels_failed": []})
    assert steps.code_step(store, ONLY_SERVERS, cfg)["claims"] == 0 and seen
    with pytest.raises(steps.StepError, match="openrouter_api_key"):
        steps.code_step(store, SERVERS, cfg)                       # its default models are not on the server


def test_screening_runs_with_only_a_model_server(project, monkeypatch):  # noqa: F811
    from tests.test_steps_module import _searchable
    import living_evidence.tools.digest.gate as gate
    import living_evidence.tools.pipeline.find_digest as find_digest
    import living_evidence.tools.sources.pubmed as pubmed
    _, cfg = project
    store = _searchable(cfg.parent / "another")
    monkeypatch.setattr(gate, "preflight_gate", lambda setup: None)
    monkeypatch.setattr(pubmed, "search_pubmed", lambda query, **kw: [])
    judges = []
    monkeypatch.setattr(find_digest, "run_find_digest", lambda *a, **kw: judges.append(kw["judge"]) or {
        "accepted": 0, "queued": 0, "rejected": 0, "total": 0, "trials": 0})
    steps.find_step(store, ONLY_SERVERS, cfg, query="glp-1")
    steps.find_step(store, SERVERS, cfg, query="glp-1")             # the default models need the key: off, as before
    without_third = {**ONLY_SERVERS, "relevance_judge": {
        "reviewer_a_model": A, "reviewer_b_model": B, "tiebreaker_enabled": False}}
    steps.find_step(store, without_third, cfg, query="glp-1")       # a tiebreaker that is off needs no key
    assert [judge is not None for judge in judges] == [True, False, True]


def test_a_step_that_still_needs_the_key_names_the_models_that_do(project):  # noqa: F811
    store, _ = project
    cfg = {**SERVERS, "extract": {"extractor_a_model": A, "extractor_b_model": B}}
    with pytest.raises(steps.StepError, match="openrouter_api_key.*anthropic/claude-sonnet-4.6") as refused:
        steps.extract_step(store, cfg)
    assert A not in str(refused.value)
    checked_elsewhere = {**ONLY_SERVERS, "verify": {"verifier_a_model": "x/other", "enabled": False}}
    assert steps.extraction_access(checked_elsewhere) is not None     # verification is off: not in use


def test_a_wrong_block_stops_a_command_with_its_reason(project, capsys):  # noqa: F811
    store, cfg = project
    cfg.write_text(json.dumps({**ONLY_SERVERS, "model_servers": {"campus": {**CAMPUS, "models": []}}}))
    for command in ("extract", "label", "fidelity"):
        assert main([command, "--store", str(store), "--config", str(cfg)]) == 1
        assert "model_servers.campus" in json.loads(capsys.readouterr().out)["error"]


# ---- the settings a run says it will use -----------------------------------------------------

@pytest.mark.parametrize("command", ["find", "extract", "fidelity", "code", "label", "refresh",
                                     "read-figures", "intent-refine", "remediate-claims", "normalize"])
def test_the_settings_name_the_server_of_every_model(command):
    cfg = {**ONLY_SERVERS, "openrouter_api_key": "sk-or-SECRET", "figures": {"reader_a_model": A, "reader_b_model": "x/other"},
           "normalize": {"model": A}}
    shown = "\n".join(value for _name, value in effective_settings(command, cfg))
    assert f"{A} (campus)" in shown or f"{C} (campus)" in shown
    assert "SECRET" not in shown and "llm.example.org" not in shown
    for model in (A, B, C):
        assert shown.count(model) == shown.count(f"{model} (campus)")


def test_a_model_on_no_list_is_shown_with_openrouter():
    assert effective_settings("fidelity", SERVERS) == [
        ("model for the check against the abstracts", "anthropic/claude-sonnet-4.6 (OpenRouter)"),
        ("workers for the check", "1"), ("max_parallel", "OpenRouter 4")]


def test_screening_without_the_key_is_shown_as_on_when_the_server_has_its_models():
    shown = dict(effective_settings("find", ONLY_SERVERS))
    assert shown["screening models"] == f"{A} (campus), {B} (campus)"
    assert "off" in dict(effective_settings("find", SERVERS))["screening"]
