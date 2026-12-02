"""A model response that cannot become a valid claim must not be cached as a
success, must not stop the run, and must be retried on the next run."""
import json

import pytest

from living_evidence.agent import dual_extractor
from living_evidence.agent.dual_extractor import DualExtractorReconciler
from living_evidence.tools.extract.claims import draft_error
from living_evidence.tools.extract.extractor import ExtractorUnreachable
from living_evidence.tools.pipeline.extract_run import run_extract
from living_evidence.tools.schema.mdio import read_node, write_node
from living_evidence.tools.schema.models import Study

TEXT = {
    "s_aaa": "Adults with T2D received GLP-1 RA versus DPP-4i. Thyroid cancer HR 1.20 (0.90-1.60).",
    "s_bbb": "Adults with obesity received semaglutide versus placebo. Pancreatic cancer HR 0.95 (0.70-1.30).",
}


def _draft(text: str, *, malformed: bool) -> dict:
    sentences = text.split(". ")
    return {
        "frame": "PICO",
        "population": {"label": "adults", "quote": text.split(" received")[0], "confidence": 0.9},
        "intervention": {"label": "GLP-1 RA", "quote": None, "confidence": 0.9},
        "outcome": {"label": "cancer", "quote": None, "confidence": 0.9},
        "finding": {"effect": "HR", "value": 1.0, "ci": [0.9, 1.6], "direction": "null",
                    "quote": sentences[1].rstrip(".")},
        "claim_relevance": {"disposition": "protocol_specific", "reason": "in scope"},
        # A number where the schema needs text: the shape that wedged extraction.
        "estimate_attributes": {"analysis_id": 1 if malformed else "main"},
    }


class _Model:
    """Stand-in for the model API. `bad` names the studies it answers badly;
    `defect` replaces the default malformed field with another one."""

    def __init__(self, bad: set[str], defect: dict | None = None):
        self.bad = set(bad)
        self.defect = defect
        self.calls: list[str] = []

    def post(self, url, headers, body):
        user = json.loads(body)["messages"][1]["content"]
        study = "s_aaa" if "Thyroid cancer" in user else "s_bbb"
        self.calls.append(study)
        if study in self.bad and self.defect is not None:
            draft = {**_draft(TEXT[study], malformed=False), **self.defect}
        else:
            draft = _draft(TEXT[study], malformed=study in self.bad)
        return json.dumps({"choices": [{"message": {"content": json.dumps([draft])}}]}).encode()


def _store(tmp_path):
    store = tmp_path / "store"
    (store / "studies").mkdir(parents=True)
    (store / "fulltext").mkdir()
    for i, (study_id, text) in enumerate(TEXT.items(), 1):
        write_node(Study(study_id=study_id, venue_type="peer-reviewed-journal",
                         identifiers={"pmid": str(30000000 + i)}, title=f"Study {study_id}",
                         study_class="observational"),
                   store / "studies" / f"{study_id}.json")
        (store / "fulltext" / f"{study_id}.txt").write_text(text, encoding="utf-8")
    return store


def _extract(store, model):
    extractor = DualExtractorReconciler("k", "model-a", "model-b", "model-j",
                                        post=model.post, sleep=lambda _s: None)
    return run_extract(store, extractor, scope="GLP-1 RA and cancer", fetch=None,
                       sleep=lambda _s: None)


def _claims(store, study_id):
    return read_node(store / "studies" / f"{study_id}.json").claims


def _checkpoint_statuses(store, study_id):
    root = store / "_audit" / "chunk-checkpoints" / study_id
    return [json.loads(p.read_text(encoding="utf-8"))["status"] for p in sorted(root.rglob("*.json"))]


def test_draft_error_names_the_problem_and_passes_a_good_draft():
    assert draft_error(_draft(TEXT["s_aaa"], malformed=False)) is None
    assert "analysis_id" in draft_error(_draft(TEXT["s_aaa"], malformed=True))


def test_malformed_response_is_not_cached_as_a_success(tmp_path):
    model = _Model(bad={"s_aaa"})
    extractor = DualExtractorReconciler("k", "model-a", "model-b", "model-j",
                                        post=model.post, sleep=lambda _s: None)
    extractor.set_checkpoint_context(tmp_path / "ckpt", "s_aaa")

    with pytest.raises(ExtractorUnreachable):
        extractor.extract(TEXT["s_aaa"], "GLP-1 RA and cancer", "Study s_aaa")

    saved = [json.loads(p.read_text(encoding="utf-8")) for p in (tmp_path / "ckpt").glob("*.json")]
    assert [c["status"] for c in saved] == ["failure"]
    assert "invalid model output" in saved[0]["error"]


def test_one_malformed_study_does_not_stop_the_run(tmp_path):
    store = _store(tmp_path)

    result = _extract(store, _Model(bad={"s_aaa"}))

    assert _claims(store, "s_aaa") == []
    assert len(_claims(store, "s_bbb")) == 1
    assert result["studies_extracted"] == 1
    assert result["chunks_failed"] == 1


def test_rerun_retries_only_the_study_that_failed(tmp_path):
    store = _store(tmp_path)
    _extract(store, _Model(bad={"s_aaa"}))

    recovered = _Model(bad=set())
    _extract(store, recovered)

    assert set(recovered.calls) == {"s_aaa"}       # the good study is not paid for twice
    assert len(_claims(store, "s_aaa")) == 1
    assert _checkpoint_statuses(store, "s_aaa") == ["success"]


def test_success_checkpoint_poisoned_by_an_older_version_is_not_reused(tmp_path, monkeypatch):
    store = _store(tmp_path)
    study = read_node(store / "studies" / "s_aaa.json")
    # Reproduce what versions before this fix left behind: the bad draft cached as a success.
    monkeypatch.setattr(dual_extractor, "draft_error", lambda *_a, **_k: None)
    old_version = DualExtractorReconciler("k", "model-a", "model-b", "model-j",
                                          post=_Model(bad={"s_aaa"}).post, sleep=lambda _s: None)
    old_version.set_checkpoint_context(store / "_audit" / "chunk-checkpoints" / "s_aaa", "s_aaa")
    old_version.extract(TEXT["s_aaa"], "GLP-1 RA and cancer", study.title,
                        study_type=study.study_type)
    assert _checkpoint_statuses(store, "s_aaa") == ["success"]
    monkeypatch.undo()

    recovered = _Model(bad=set())
    _extract(store, recovered)

    assert "s_aaa" in recovered.calls
    assert len(_claims(store, "s_aaa")) == 1


class _PlainExtractor:
    """An extractor with no chunk checkpoints that returns whatever it is given."""

    def __init__(self, drafts_by_marker):
        self._drafts = drafts_by_marker

    def extract(self, full_text, scope, title, study_type=None):
        study = "s_aaa" if "Thyroid cancer" in full_text else "s_bbb"
        return [self._drafts[study]]


def test_claims_that_cannot_be_built_fail_only_their_own_study(tmp_path):
    store = _store(tmp_path)
    extractor = _PlainExtractor({
        "s_aaa": _draft(TEXT["s_aaa"], malformed=True),
        "s_bbb": _draft(TEXT["s_bbb"], malformed=False),
    })

    result = run_extract(store, extractor, scope="GLP-1 RA and cancer", fetch=None,
                         sleep=lambda _s: None)

    assert [x["study_id"] for x in result["invalid_model_output"]] == ["s_aaa"]
    assert _claims(store, "s_aaa") == []
    assert len(_claims(store, "s_bbb")) == 1


# Shapes a model has no business returning, each in a different part of a draft.
DEFECTS = {
    "a number where text is needed": {"estimate_attributes": {"analysis_id": 1}},
    "attributes that are not an object": {"estimate_attributes": "main analysis"},
    "a list as a label": {"outcome": {"label": ["thyroid cancer", "any cancer"]}},
    "transparency that is not text": {"transparency": {"funding": ["NIH", "Novo Nordisk"]}},
    "synthesis with the wrong types": {"synthesis": {"databases": "MEDLINE", "model": ["random"]}},
    "review notes that are not a list": {"_review": 7},
}


@pytest.mark.parametrize("defect", DEFECTS.values(), ids=DEFECTS.keys())
def test_any_unusable_response_fails_only_its_study_and_is_retried(tmp_path, defect):
    store = _store(tmp_path)

    first = _extract(store, _Model(bad={"s_aaa"}, defect=defect))

    # The run finished, the good study was extracted, nothing unusable was cached.
    assert len(_claims(store, "s_bbb")) == 1
    assert _claims(store, "s_aaa") == []
    assert "success" not in _checkpoint_statuses(store, "s_aaa")
    assert first["studies_extracted"] == 1

    recovered = _Model(bad=set())
    _extract(store, recovered)

    assert set(recovered.calls) == {"s_aaa"}
    assert len(_claims(store, "s_aaa")) == 1


def test_cached_chunks_are_discarded_when_claims_cannot_be_built_from_them(tmp_path, monkeypatch):
    # Drafts that each pass the check can still fail together when claims are
    # built. The cached chunks must then be discarded, or every rerun replays them.
    import living_evidence.tools.pipeline.extract_run as er
    store = _store(tmp_path)
    real_build = er.build_claims

    def build(study_id, drafts, **kwargs):
        if study_id == "s_aaa":
            raise ValueError("these drafts cannot be combined")
        return real_build(study_id, drafts, **kwargs)

    monkeypatch.setattr(er, "build_claims", build)
    result = _extract(store, _Model(bad=set()))

    failed = result["invalid_model_output"]
    assert [x["study_id"] for x in failed] == ["s_aaa"]
    assert failed[0]["cached_chunks_discarded"] == 1
    assert _checkpoint_statuses(store, "s_aaa") == ["failure"]

    monkeypatch.undo()
    retry = _Model(bad=set())
    _extract(store, retry)
    assert "s_aaa" in retry.calls and len(_claims(store, "s_aaa")) == 1


def test_a_cost_cap_stops_a_real_extraction_between_calls_and_the_rerun_resumes(tmp_path, monkeypatch):
    import io
    from living_evidence.agent import openrouter_judge
    from living_evidence.tools.cost.meter import BudgetExceeded, CostMeter, metering
    store = _store(tmp_path)
    sent = []

    class _Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def urlopen(request, timeout=None):
        body = json.loads(request.data)
        study = "s_aaa" if "Thyroid cancer" in body["messages"][1]["content"] else "s_bbb"
        sent.append(study)
        draft = _draft(TEXT[study], malformed=False)
        return _Resp(json.dumps({
            "model": body["model"], "usage": {"prompt_tokens": 1, "completion_tokens": 1, "cost": 0.10},
            "choices": [{"message": {"content": json.dumps([draft])}}]}).encode())

    monkeypatch.setattr(openrouter_judge.urllib.request, "urlopen", urlopen)

    def extract():
        extractor = DualExtractorReconciler("k", "anthropic/claude-haiku-4.5",
                                            "google/gemini-3-flash-preview",
                                            "anthropic/claude-sonnet-4.6",
                                            sleep=lambda _s: None)   # default, metered transport
        return run_extract(store, extractor, scope="GLP-1 RA and cancer", fetch=None,
                           sleep=lambda _s: None)

    # Three calls per study at $0.10: a $0.45 cap lets the first study finish and
    # stops the second after two calls.
    with pytest.raises(BudgetExceeded):
        with metering(CostMeter(cap_usd=0.45)):
            extract()
    assert sent == ["s_aaa"] * 3 + ["s_bbb"] * 2
    assert len(_claims(store, "s_aaa")) == 1 and _claims(store, "s_bbb") == []

    sent.clear()
    with metering(CostMeter()) as meter:
        extract()
    assert set(sent) == {"s_bbb"}                 # the finished study is not paid for again
    assert len(_claims(store, "s_bbb")) == 1
    assert meter.spent_usd == pytest.approx(0.10 * len(sent))
