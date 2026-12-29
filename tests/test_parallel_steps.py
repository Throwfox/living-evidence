"""The paid steps with one worker and with four: the same findings, verdicts and codes, and
the same rules for stopping and going on. The transport is a stand-in that takes a while."""
import json
import re
import threading
import time

import pytest

from living_evidence.tools.cost.meter import BudgetExceeded, CostMeter, RunCancelled, metering_in_context
from living_evidence.tools.schema import steps
from living_evidence.tools.schema.mdio import write_node
from living_evidence.tools.schema.models import Study
from living_evidence.tools.state.io import load_state, save_state
from living_evidence.tools.state.ledger import new_state
from tests.fake_models import FakeModels, paper, project_files, scrubbed
from tests.test_completeness_check import needs_a_model

NOW = "2026-01-01T00:00:00+00:00"
SERVER = "openrouter.ai"


def _cfg(workers=1, at_once=4):
    return {"openrouter_api_key": "or", "openrouter_max_parallel": at_once,
            "relevance_judge": {"workers": workers}, "fidelity_judge": {"workers": workers},
            "extract": {"workers": workers, "numeric_claims_only": True, "max_attempts": 1,
                        "chunking": {"max_chars": 1500, "overlap_chars": 100}},
            "synthesis": {"code": {"workers": workers}, "label": {"workers": workers}}}


def _project(root, studies=8):
    store = root / "store"
    for folder in ("studies", "fulltext", "claims"):
        (store / folder).mkdir(parents=True)
    save_state(new_state("p", now=NOW, query="glp-1"), store)
    for i in range(1, studies + 1):
        write_node(Study(study_id=f"s_{i:02}", venue_type="peer-reviewed-journal", title=f"Study {i}",
                         identifiers={"pmid": f"{30000000 + i}"}, study_class="observational",
                         body=f"Adults with T2D. Thyroid cancer in cohort {i}."), store / "studies" / f"s_{i:02}.json")
        (store / "fulltext" / f"s_{i:02}.txt").write_text(paper(i), encoding="utf-8")
    return store


def _quiet(_event):
    pass


def _extract(store, workers, meter=None, at_once=4, on_progress=_quiet):
    with metering_in_context(meter or CostMeter()):
        return steps.extract_step(store, _cfg(workers, at_once), look_online=False, on_progress=on_progress)


def _same_names(value, store, run):
    """Without the names of this copy of the project and of this run, and the times."""
    return json.loads(json.dumps(scrubbed(value)).replace(str(store), "store").replace(run.name, "run"))


def _finished(store):
    return {p.stem for p in (store / "studies").glob("s_*.json") if json.loads(p.read_text())["claims"]}


def _content(store):
    """Every study and finding, without the names of the runs that wrote them and without the
    note of which calls a finding came from: a chunk read before a stop is noted as "local"."""
    files = scrubbed(project_files(store, "studies", "claims"))
    for node in files.values():
        for name in ("backend", "model", "prompt_version"):
            (node.get("relevance") or {}).pop(name, None)
    text = json.dumps(files).replace(str(store), "store")
    return json.loads(re.sub(r"extract-\d{8}T\d{6}Z-\w{8}", "run", text))


# ---- extraction --------------------------------------------------------------------------

def test_extraction_gives_the_same_project_with_one_worker_and_with_four(tmp_path, monkeypatch):
    models, made, seen = FakeModels(delay=0.004).install(monkeypatch), {}, {}
    for workers in (1, 4):
        store = _project(tmp_path / str(workers))
        models.most.clear()
        result = _extract(store, workers)
        run, = (store / "_audit" / "runs").iterdir()
        made[workers] = (*_same_names([result, project_files(store, "studies", "claims")], store, run),
                         {p.relative_to(run) for p in run.rglob("*.json")})
        seen[workers] = models.most[SERVER]
    assert made[1][0]["claims"] == 48 and made[1][0]["studies_extracted"] == 8
    assert made[1] == made[4]
    assert seen == {1: 1, 4: 4}


def test_a_chunks_two_extractors_run_together_and_the_judge_after_both(tmp_path, monkeypatch):
    from living_evidence.agent import dual_extractor, openrouter_judge
    models, spans, lock = FakeModels(delay=0.02), [], threading.Lock()

    def send(url, headers, body, timeout=30):
        system, user = (m["content"] for m in json.loads(body)["messages"])
        kind = ("judge" if system == dual_extractor._DECISION_JUDGE_SYSTEM else
                "reader" if "Paper text:\n" in user else "other")
        started = time.monotonic()
        reply = models(url, headers, body, timeout)
        with lock:
            spans.append((kind, started, time.monotonic()))
        return reply
    monkeypatch.setattr(openrouter_judge, "_send", send)
    store = _project(tmp_path, studies=2)
    (store / "studies" / "s_02.json").unlink()
    (store / "fulltext" / "s_02.txt").unlink()
    _extract(store, 4)
    readers = sorted(s[1:] for s in spans if s[0] == "reader")
    judges = sorted(s[1:] for s in spans if s[0] == "judge")
    pairs = list(zip(readers[::2], readers[1::2]))
    assert len(pairs) == len(judges) >= 2
    for (a, b), judge in zip(pairs, judges):
        assert b[0] < a[1]                       # B started before A was back
        assert judge[0] >= max(a[1], b[1])       # the judge only after both


@pytest.mark.parametrize("workers, at_once", [(8, 2), (8, 3), (2, 8)])
def test_extraction_stays_within_max_parallel(tmp_path, monkeypatch, workers, at_once):
    models = FakeModels(delay=0.003).install(monkeypatch)
    _extract(_project(tmp_path), workers, at_once=at_once)
    assert models.most[SERVER] == min(at_once, 2 * workers)


def test_a_cancelled_extraction_finishes_its_calls_and_starts_no_more(tmp_path, monkeypatch):
    store, meter = _project(tmp_path), CostMeter()
    at_cancel = {}

    def on_call(number):
        if number == 60:
            time.sleep(0.01)
            at_cancel.update(sent=models.calls + sum(models.now.values()))
            meter.cancel()
    models = FakeModels(delay=0.01, cost=0.01, on_call=on_call).install(monkeypatch)
    with pytest.raises(RunCancelled):
        _extract(store, 4, meter)
    assert models.calls <= at_cancel["sent"] + 1 and meter.in_flight == 0
    assert meter.calls == models.calls           # those in flight were waited for, and counted
    assert not list(store.rglob("*.tmp"))


@pytest.mark.parametrize("workers", [1, 4])
def test_a_stopped_extraction_goes_on_where_it_was(tmp_path, monkeypatch, workers):
    whole = _project(tmp_path / "whole")
    models = FakeModels(delay=0.001, cost=0.01).install(monkeypatch)
    _extract(whole, 1)
    asked_once = dict(models.asked)

    store, meter = _project(tmp_path / "stopped"), CostMeter()
    stopped = FakeModels(delay=0.002, cost=0.01,
                         on_call=lambda n: meter.cancel() if n == 130 else None).install(monkeypatch)
    with pytest.raises(RunCancelled):
        _extract(store, workers, meter)
    before, chunks = _finished(store), {        # the chunks that were read, and the study cards
        p for p in (store / "_audit" / "chunk-checkpoints").rglob("*.json")
        if json.loads(p.read_text()).get("status", "card") in ("success", "card")}
    kept = {p: p.read_bytes() for p in chunks}
    assert before and len(before) < 8
    resumed = FakeModels(delay=0.001, cost=0.01).install(monkeypatch)
    result = _extract(store, workers)
    assert result["skipped"] == len(before)
    assert all(p.read_bytes() == raw for p, raw in kept.items())
    assert result["chunk_checkpoints_reused"] == len([p for p in chunks if p.parent.name not in before])
    assert _content(store) == _content(whole)
    # Only the calls of a chunk (or a study's checks) that was cut short are made twice.
    twice = {q: n for q, n in (stopped.asked + resumed.asked).items() if n > asked_once[q]}
    assert set(stopped.asked + resumed.asked) == set(asked_once) and len(twice) <= 13 * workers


def test_a_budget_stop_leaves_whole_studies_and_overshoots_by_the_calls_in_flight(tmp_path, monkeypatch):
    models = FakeModels(delay=0.003, cost=0.01).install(monkeypatch)
    store, meter = _project(tmp_path), CostMeter(cap_usd=1.0)
    with pytest.raises(BudgetExceeded, match="cost cap reached"):
        _extract(store, 4, meter)
    assert 1.0 <= meter.spent_usd < 1.0 + 4 * 0.01 and meter.calls == models.calls
    for path in (store / "studies").glob("s_*.json"):
        claims = json.loads(path.read_text())["claims"]
        assert len(claims) in (0, 6) and all((store / "claims" / f"{c}.json").is_file() for c in claims)


def test_an_unexpected_error_in_one_study_ends_the_run_as_before(tmp_path, monkeypatch):
    from living_evidence.tools.pipeline import extract_run
    FakeModels(delay=0.001).install(monkeypatch)
    real = extract_run._commit_claim_set

    def commit(study, *args):
        if study.study_id == "s_03":
            raise OSError("disk full")
        return real(study, *args)
    monkeypatch.setattr(extract_run, "_commit_claim_set", commit)
    store = _project(tmp_path)
    with pytest.raises(OSError, match="disk full"):
        _extract(store, 4)
    assert "s_03" not in _finished(store) and {"s_01", "s_02"} <= _finished(store)


def test_progress_counts_every_study_once_and_in_order(tmp_path, monkeypatch):
    FakeModels(delay=0.001).install(monkeypatch)
    events = []
    _extract(_project(tmp_path), 4, on_progress=events.append)
    assert [e["i"] for e in events] == list(range(9)) and {e["n"] for e in events} == {8}
    assert sorted(e["item"] for e in events[1:]) == [f"s_{i:02}" for i in range(1, 9)]


def test_an_extractor_that_cannot_be_copied_is_used_by_one_worker(tmp_path):
    from living_evidence.tools.pipeline.extract_run import run_extract
    threads = set()

    class _Extractor:
        def extract(self, *_args, **_more):
            threads.add(threading.current_thread())
            return []
    run_extract(_project(tmp_path), _Extractor(), look_online=False, workers=4)
    assert threads == {threading.current_thread()}


def test_a_workers_copy_shares_nothing_that_reading_a_study_changes():
    extractor = steps.build_extractor(_cfg(), "key", steps.extraction_models(_cfg())[0])
    judge = steps.build_screener(_cfg())
    for client, parts in ((extractor, ("_a", "_b", "_context_writer")), (judge, ("_a", "_b", "_tb"))):
        copy = client.for_worker()
        assert copy is not client and all(getattr(copy, p) is not getattr(client, p) for p in parts)
    assert extractor.for_worker().extraction_signature("s", "t") == extractor.extraction_signature("s", "t")


def test_studies_finished_at_the_same_moment_are_all_marked_in_the_full_text_index(tmp_path, monkeypatch):
    import hashlib
    from living_evidence.tools.pipeline import extract_run
    FakeModels().install(monkeypatch)
    store = _project(tmp_path)
    texts = sorted((store / "fulltext").glob("*.txt"))
    for number, text in enumerate(texts, 1):     # a collected text must name its own paper
        text.write_text(f"Study {number}\nPMID: {30000000 + number}\n\n{text.read_text()}", encoding="utf-8")
    (store / "fulltext" / "index.json").write_text(json.dumps({
        p.stem: {"active_path": p.name, "sha256": hashlib.sha256(p.read_bytes()).hexdigest(),
                 "extraction_pending": True} for p in texts}), encoding="utf-8")
    real = extract_run._write_fulltext_index
    monkeypatch.setattr(extract_run, "_write_fulltext_index",
                        lambda *args: time.sleep(0.02) or real(*args))      # read, a pause, then written
    assert _extract(store, 4)["studies_extracted"] == 8
    index = json.loads((store / "fulltext" / "index.json").read_text())
    assert [entry["extraction_pending"] for entry in index.values()] == [False] * 8


# ---- screening ---------------------------------------------------------------------------

def _records():
    from living_evidence.tools.sources.records import SourceRecord
    titles = ["GLP-1 and thyroid cancer", "GLP-1 in a rabbit model", "GLP-1 and gallstones", "A rabbit study"] * 3
    return [SourceRecord(source="pubmed", venue_type="peer-reviewed-journal", raw_id=str(i), pmid=str(40000000 + i), title=f"{t} {i}",
                         abstract=f"Abstract {i}", pub_types=["Review"] if i == 5 else ["Journal Article"])
            for i, t in enumerate(titles, 1)]


def _screen(store, workers, meter=None):
    from living_evidence.tools.digest.gate import FakeGate
    from living_evidence.tools.pipeline.find_digest import run_find_digest
    cfg = _cfg(workers)
    gate = FakeGate({f"pmid:{r.pmid}": {"status": "verified", "title": r.title} for r in _records()})
    with metering_in_context(meter or CostMeter()):
        return run_find_digest(_records(), [], gate, store, judge=steps.build_screener(cfg), query="glp-1",
                               workers=steps.workers_in(cfg, "find"))


def test_screening_decides_the_same_with_one_worker_and_with_four(tmp_path, monkeypatch):
    models, made = FakeModels(delay=0.004).install(monkeypatch), {}
    for workers in (1, 4):
        store = tmp_path / str(workers)
        models.most.clear()
        result = _screen(store, workers)
        run, = (store / "_audit" / "runs").iterdir()
        ledger = json.loads((run / "screening-ledger.json").read_text())
        made[workers] = _same_names([result, ledger, project_files(
            store, "studies", "_rejected", "_queue")], store, run)
        assert models.most[SERVER] == workers
    assert made[1] == made[4]
    assert made[1][0]["accepted"] and made[1][0]["rejected"] and len(made[1][1]) == 12


def test_every_worker_keeps_the_trace_of_its_own_record_when_a_judge_is_down(tmp_path, monkeypatch):
    from living_evidence.agent import openrouter_judge
    models = FakeModels(delay=0.003)

    def send(url, headers, body, timeout=30):
        if b"gallstones" in body:
            raise OSError("down for gallstones")
        return models(url, headers, body, timeout)
    monkeypatch.setattr(openrouter_judge, "_send", send)
    monkeypatch.setattr(openrouter_judge.time, "sleep", lambda _s: None)
    _screen(tmp_path, 4)
    run, = (tmp_path / "_audit" / "runs").iterdir()
    for entry in json.loads((run / "screening-ledger.json").read_text()):
        failed = [d for d in entry["decisions"] if d.get("error")]
        assert bool(failed) == ("gallstones" in entry["input"]["title"])


def test_a_judge_that_keeps_notes_is_copied_for_every_record(tmp_path):
    from living_evidence.tools.digest.gate import FakeGate
    from living_evidence.tools.find.relevance import JudgeUnreachable
    from living_evidence.tools.pipeline.find_digest import run_find_digest
    together = threading.Barrier(4)

    class _Judge:
        def for_worker(self):
            return _Judge()

        def judge(self, query, scope, title, abstract):
            self.last_trace = [{"reviewer": "a", "title": title}]
            together.wait(5)                     # the others write their notes now
            raise JudgeUnreachable("down")
    records = [r for r in _records() if r.pub_types == ["Journal Article"]][:8]
    run_find_digest(records, [], FakeGate({}), tmp_path, judge=_Judge(), query="q", workers=4)
    run, = (tmp_path / "_audit" / "runs").iterdir()
    ledger = json.loads((run / "screening-ledger.json").read_text())
    assert len(ledger) == 8
    assert all(entry["decisions"][0]["title"] == entry["input"]["title"] for entry in ledger)


# ---- the completeness check, the terms and the estimates ----------------------------------

@pytest.fixture
def extracted(tmp_path, monkeypatch):
    """A function that gives a fresh copy of an extracted project."""
    import shutil
    FakeModels().install(monkeypatch)
    first = _project(tmp_path / "first", studies=6)
    _extract(first, 4)
    for path in (first / "studies").glob("s_*.json"):
        needs_a_model(first, path.stem)

    def copy(name):
        shutil.copytree(first, tmp_path / name)
        return tmp_path / name
    return copy


def test_the_completeness_check_gives_the_same_with_one_worker_and_with_four(extracted, monkeypatch):
    models, made = FakeModels(delay=0.01).install(monkeypatch), {}
    for workers in (1, 4):
        store, events = extracted(f"check{workers}"), []
        models.most.clear()
        result = steps.fidelity_step(store, _cfg(workers), on_progress=events.append)
        made[workers] = scrubbed([result, project_files(store, "studies", "fidelity"), events])
        assert models.most[SERVER] == workers
    # `checked_at` differs; everything else is the same.
    assert made[1] == made[4] and made[1][0]["checked"] == made[1][0]["asked"] == made[1][0]["missing"] == 6


def test_a_cancelled_completeness_check_waits_for_its_calls(extracted, monkeypatch):
    store, meter = extracted("cancelled"), CostMeter()
    models = FakeModels(delay=0.02, on_call=lambda n: meter.cancel() if n == 2 else None).install(monkeypatch)
    with metering_in_context(meter), pytest.raises(RunCancelled):
        steps.fidelity_step(store, _cfg(3), on_progress=_quiet)
    assert models.calls == meter.calls <= 3 and meter.in_flight == 0


def _label_and_code(store, workers, monkeypatch):
    from tests.test_synthesis_code_run import VOCAB
    monkeypatch.setattr(VOCAB, "release", lambda: "test", raising=False)
    monkeypatch.setattr(steps, "open_vocabulary", lambda *_a: VOCAB)
    cfg = _cfg(workers)
    return [steps.code_step(store, cfg, "config.json"), steps.label_step(store, cfg)]


def test_terms_and_estimates_are_the_same_with_one_worker_and_with_four(extracted, monkeypatch):
    models, made = FakeModels(delay=0.004).install(monkeypatch), {}
    for workers in (1, 4):
        store = extracted(f"terms{workers}")
        models.most.clear()
        models.asked.clear()
        results = _label_and_code(store, workers, monkeypatch)
        made[workers] = scrubbed([results, project_files(store, "standard_codes", "estimate_labels")])
        assert models.most[SERVER] == workers
        assert max(models.asked.values()) == 1   # no question is paid for twice
    assert made[1] == made[4] and made[1][0][1]["labelled"] == 36
    assert made[1][0][1]["study_design"]["abstracts_read"] == 6


@pytest.mark.parametrize("step", ["code", "label"])
def test_the_command_lines_workers_come_before_the_setting(extracted, monkeypatch, step):
    models = FakeModels(delay=0.004).install(monkeypatch)
    from tests.test_synthesis_code_run import VOCAB
    monkeypatch.setattr(VOCAB, "release", lambda: "test", raising=False)
    monkeypatch.setattr(steps, "open_vocabulary", lambda *_a: VOCAB)
    run = {"code": lambda **k: steps.code_step(extracted("a"), _cfg(4), "config.json", **k),
           "label": lambda **k: steps.label_step(extracted("a"), _cfg(4), **k)}[step]
    run(workers=2)
    assert models.most[SERVER] == 2


def test_a_whole_run_adds_its_spend_to_the_ledger_once(tmp_path, monkeypatch):
    from living_evidence.webapp.jobs import JobRegistry
    models = FakeModels(delay=0.001, cost=0.01).install(monkeypatch)
    store, jobs, cfg = _project(tmp_path, studies=4), JobRegistry(), _cfg(4)
    jobs.start("p", "extract", store, lambda control: steps.extract_step(
        store, cfg, look_online=False, on_progress=control.on_progress), cfg=cfg)
    job = jobs.wait("p")
    assert job.error is None and load_state(store).spend_usd == {"extract": pytest.approx(models.calls * 0.01)}
