import hashlib
import json

import pytest

from living_evidence.agent.openrouter_extractor import OpenRouterClaimExtractor
from living_evidence.tools.schema.models import (
    Study, VenueType, Provenance)
from living_evidence.tools.schema.mdio import write_node, read_node
from living_evidence.tools.extract.extractor import FakeExtractor
from living_evidence.tools.pipeline.extract_run import extraction_decision, run_extract
from living_evidence.tools.state.ledger import SCHEMA_VERSION


def _study(**kw):
    base = dict(study_id="s_1", venue_type=VenueType.peer_reviewed_journal, title="T")
    base.update(kw)
    return Study(**base)


def _full_text(**kw):
    return _study(claims=["c_1"], extracted_schema_version=SCHEMA_VERSION,
                  provenance=Provenance(fetched="full-text"), **kw)


def test_extraction_decision_extracts_what_is_new_incomplete_or_changed():
    assert extraction_decision(_study(), has_fulltext=True) == (True, "not extracted yet")
    current = _full_text()
    assert extraction_decision(current, has_fulltext=True) == (False, "up to date")
    assert extraction_decision(current, has_fulltext=True, force=True) == (True, "forced")
    assert extraction_decision(current, has_fulltext=True, source_changed=True) == (
        True, "full text is new or changed")
    partial = _full_text(extraction_coverage={"coverage_status": "partial"})
    assert extraction_decision(partial, has_fulltext=True) == (
        True, "previous extraction incomplete")
    abstract_prior = _study(claims=["c_1"], extracted_schema_version=SCHEMA_VERSION,
                            provenance=Provenance(fetched="abstract"))
    assert extraction_decision(abstract_prior, has_fulltext=True) == (
        True, "full text now available")


def test_extraction_decision_keeps_work_done_with_an_earlier_version_unless_asked():
    # A different schema version or recipe (model, prompt, chunking) is never a
    # reason to pay for extraction again by itself.
    older_schema = _study(claims=["c_1"], extracted_schema_version=SCHEMA_VERSION - 1,
                          provenance=Provenance(fetched="full-text"))
    kept = (False, "kept: extracted with an earlier version or recipe")
    assert extraction_decision(older_schema, has_fulltext=True) == kept
    assert extraction_decision(_full_text(), has_fulltext=True, recipe_current=False) == kept
    redo = (True, "extracted with an earlier version or recipe")
    assert extraction_decision(older_schema, has_fulltext=True, reextract_outdated=True) == redo
    assert extraction_decision(_full_text(), has_fulltext=True, recipe_current=False,
                               reextract_outdated=True) == redo


def _seed(tmp_path, **study_kw):
    (tmp_path / "studies").mkdir(); (tmp_path / "fulltext").mkdir()
    write_node(_study(**study_kw), tmp_path / "studies" / "s_1.json")
    (tmp_path / "fulltext" / "s_1.txt").write_text("text", encoding="utf-8")


def _drafts():
    return [{"outcome": {"label": "o"}, "population": {"label": "p"},
             "intervention": {"label": "i"}}]


def test_run_extract_skips_current_study(tmp_path):
    _seed(tmp_path, claims=["c_old"], extracted_schema_version=SCHEMA_VERSION,
          provenance=Provenance(fetched="full-text"))
    # extractor would raise if called -> proves skip
    class Boom:
        def extract(self, *a, **k):
            raise AssertionError("extractor called on a current study")
    res = run_extract(tmp_path, Boom(), sleep=lambda *a: None)
    assert res["skipped"] == 1 and res["studies_extracted"] == 0


def test_run_extract_stamps_schema_and_bumps_version(tmp_path):
    _seed(tmp_path)  # no claims -> extracts
    res = run_extract(tmp_path, FakeExtractor(_drafts()), sleep=lambda *a: None)
    assert res["studies_extracted"] == 1
    s = read_node(tmp_path / "studies" / "s_1.json")
    assert s.extracted_schema_version == SCHEMA_VERSION
    assert s.version == 2  # claim set changed (none -> one) -> bump


def test_second_run_extract_skips_after_first(tmp_path):
    # Migrate-then-skip: first run extracts + stamps schema + full-text provenance;
    # the second run must SKIP (this is the live bug — study provenance was never set).
    _seed(tmp_path)
    run_extract(tmp_path, FakeExtractor(_drafts()), sleep=lambda *a: None)

    class Boom:
        def extract(self, *a, **k):
            raise AssertionError("re-extracted an already-current study")
    res2 = run_extract(tmp_path, Boom(), sleep=lambda *a: None)
    assert res2["skipped"] == 1 and res2["studies_extracted"] == 0


def test_protocol_change_reextracts_current_studies_in_new_chunk_namespace(tmp_path):
    from living_evidence.tools.state.io import save_state
    from living_evidence.tools.state.ledger import new_state, set_protocol, Protocol, Picos, record_extract
    _seed(tmp_path, claims=["c_old"], extracted_schema_version=SCHEMA_VERSION,
          provenance=Provenance(fetched="full-text"))
    state = new_state(str(tmp_path), now="2026-01-01")
    set_protocol(state, Protocol(research_question="old", picos=Picos(), scope_string="old"), now="2026-01-01")
    record_extract(state, {}, now="2026-01-01")
    set_protocol(state, Protocol(research_question="new", picos=Picos(), scope_string="new"), now="2026-02-01")
    save_state(state, tmp_path)

    class CapturingExtractor(FakeExtractor):
        def set_checkpoint_context(self, path, study_id):
            self.checkpoint_path = path

    extractor = CapturingExtractor(_drafts())
    result = run_extract(tmp_path, extractor, scope="new", sleep=lambda *args: None)
    assert result["skipped"] == 0 and result["studies_extracted"] == 1
    assert extractor.checkpoint_path.name == "protocol-v2"


def _recording_extractor(calls, *, model="m1"):
    def post(_url, _headers, body):
        calls.append(json.loads(body))
        return json.dumps({"choices": [{"message": {"content": json.dumps(_drafts())}}]}).encode()

    return OpenRouterClaimExtractor("offline-test-key", model, post=post)


def test_store_extracted_before_recipes_were_recorded_is_not_reextracted(tmp_path):
    # Stores written before extraction recipes were recorded carry no signature.
    # Opening one with this version must not pay to extract every study again.
    _seed(tmp_path, claims=["c_old"], extracted_schema_version=SCHEMA_VERSION,
          provenance=Provenance(fetched="full-text"))
    calls = []
    result = run_extract(tmp_path, _recording_extractor(calls), scope="kidney outcomes")
    assert calls == []
    assert result["skipped"] == 1 and result["studies_extracted"] == 0
    assert result["kept_outdated"] == 1
    assert read_node(tmp_path / "studies/s_1.json").claims == ["c_old"]


def test_asking_for_outdated_studies_reextracts_and_records_the_recipe(tmp_path):
    _seed(tmp_path, claims=["c_old"], extracted_schema_version=SCHEMA_VERSION,
          provenance=Provenance(fetched="full-text"))
    calls = []
    extractor = _recording_extractor(calls)
    first = run_extract(tmp_path, extractor, scope="kidney outcomes", reextract_outdated=True)
    assert first["studies_extracted"] == 1 and len(calls) == 1
    saved = read_node(tmp_path / "studies/s_1.json")
    assert saved.extraction_coverage["extraction_signature"] == extractor.extraction_signature(
        "kidney outcomes", "T", None)
    assert saved.extraction_coverage["source_text_sha256"] == hashlib.sha256(b"text").hexdigest()
    second = run_extract(tmp_path, extractor, scope="kidney outcomes", reextract_outdated=True)
    assert second["skipped"] == 1 and second["kept_outdated"] == 0 and len(calls) == 1


@pytest.mark.parametrize("change", ["scope", "model"])
def test_a_changed_recipe_alone_does_not_reextract(tmp_path, change):
    _seed(tmp_path)
    calls = []
    extractor = _recording_extractor(calls)
    run_extract(tmp_path, extractor, scope="kidney outcomes")
    previous = read_node(tmp_path / "studies/s_1.json")
    scope = "kidney outcomes"
    if change == "scope":
        scope = "cardiovascular outcomes"
    else:
        extractor = _recording_extractor(calls, model="m2")

    kept = run_extract(tmp_path, extractor, scope=scope)
    assert kept["kept_outdated"] == 1 and len(calls) == 1
    assert read_node(tmp_path / "studies/s_1.json").extraction_coverage == previous.extraction_coverage

    redone = run_extract(tmp_path, extractor, scope=scope, reextract_outdated=True)
    assert redone["studies_extracted"] == 1 and len(calls) == 2
    saved = read_node(tmp_path / "studies/s_1.json").extraction_coverage
    assert saved["extraction_signature"] != previous.extraction_coverage["extraction_signature"]


def test_changed_full_text_is_reextracted_without_being_asked(tmp_path):
    _seed(tmp_path)
    calls = []
    extractor = _recording_extractor(calls)
    run_extract(tmp_path, extractor, scope="kidney outcomes")
    previous = read_node(tmp_path / "studies/s_1.json").extraction_coverage
    (tmp_path / "fulltext/s_1.txt").write_text("text with newly rendered table")

    result = run_extract(tmp_path, extractor, scope="kidney outcomes")

    assert result["studies_extracted"] == 1 and len(calls) == 2
    saved = read_node(tmp_path / "studies/s_1.json").extraction_coverage
    assert saved["source_text_sha256"] != previous["source_text_sha256"]


def test_failed_new_recipe_does_not_stamp_old_claims_as_current(tmp_path):
    _seed(tmp_path)
    calls = []
    run_extract(tmp_path, _recording_extractor(calls), scope="kidney outcomes")
    previous = read_node(tmp_path / "studies/s_1.json")

    def unavailable(*_args):
        raise OSError("offline simulated model outage")

    extractor = OpenRouterClaimExtractor("offline-test-key", "changed-model", post=unavailable)
    result = run_extract(tmp_path, extractor, scope="kidney outcomes", reextract_outdated=True)
    assert result["extractor_unreachable"] == 1
    saved = read_node(tmp_path / "studies/s_1.json")
    assert saved.claims == previous.claims
    assert saved.extraction_coverage == previous.extraction_coverage


def _empty_answer_extractor(calls):
    """A full extractor whose model finds nothing to extract."""
    from living_evidence.agent.dual_extractor import DualExtractorReconciler

    def post(_url, _headers, body):
        calls.append(json.loads(body)["model"])
        return json.dumps({"choices": [{"message": {"content": "[]"}}]}).encode()

    return DualExtractorReconciler("k", "model-a", "model-b", "model-j", post=post,
                                   sleep=lambda _s: None)


def test_a_study_with_nothing_to_extract_is_not_paid_for_on_every_run(tmp_path):
    _seed(tmp_path)
    calls = []
    first = run_extract(tmp_path, _empty_answer_extractor(calls), scope="kidney outcomes")
    assert read_node(tmp_path / "studies/s_1.json").claims == []
    paid_for = len(calls)
    assert paid_for > 0 and first["studies_extracted"] == 1

    second = run_extract(tmp_path, _empty_answer_extractor(calls), scope="kidney outcomes")

    assert len(calls) == paid_for
    assert second["skipped"] == 1


def _state_with_changed_protocol(store):
    from living_evidence.tools.state.io import save_state
    from living_evidence.tools.state.ledger import Picos, Protocol, new_state, record_extract, set_protocol
    state = new_state(str(store), now="2026-01-01")
    set_protocol(state, Protocol(research_question="old", picos=Picos(), scope_string="old"),
                 now="2026-01-01")
    record_extract(state, {}, now="2026-01-01")
    set_protocol(state, Protocol(research_question="new", picos=Picos(), scope_string="new"),
                 now="2026-02-01")
    save_state(state, store)


def test_a_changed_protocol_forces_each_study_once_even_if_the_run_never_finishes(tmp_path):
    # After a protocol change every study is extracted again. If that run is cut
    # short (a cost cap), the studies it finished must not be forced, and paid
    # for, again on every later run.
    for study_id in ("s_1", "s_2"):
        (tmp_path / "studies").mkdir(exist_ok=True)
        (tmp_path / "fulltext").mkdir(exist_ok=True)
        write_node(_study(study_id=study_id, claims=["c_old"],
                          extracted_schema_version=SCHEMA_VERSION,
                          provenance=Provenance(fetched="full-text")),
                   tmp_path / "studies" / f"{study_id}.json")
        (tmp_path / "fulltext" / f"{study_id}.txt").write_text(f"text of {study_id}",
                                                               encoding="utf-8")
    _state_with_changed_protocol(tmp_path)
    extracted = []

    class StopsAfterOne(FakeExtractor):
        def extract(self, full_text, scope, title, study_type=None):
            if len(extracted) >= 1:
                raise KeyboardInterrupt("stand-in for a cost stop")
            extracted.append(full_text)
            return super().extract(full_text, scope, title, study_type=study_type)

    with pytest.raises(KeyboardInterrupt):
        run_extract(tmp_path, StopsAfterOne(_drafts()), sleep=lambda *a: None)
    assert extracted == ["text of s_1"]

    class Recording(FakeExtractor):
        def extract(self, full_text, scope, title, study_type=None):
            extracted.append(full_text)
            return super().extract(full_text, scope, title, study_type=study_type)

    run_extract(tmp_path, Recording(_drafts()), sleep=lambda *a: None)

    assert extracted == ["text of s_1", "text of s_2"]     # s_1 was not forced again
