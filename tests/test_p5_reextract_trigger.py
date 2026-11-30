import hashlib
import json

import pytest

from living_evidence.agent.openrouter_extractor import OpenRouterClaimExtractor
from living_evidence.tools.schema.models import (
    Study, VenueType, Provenance)
from living_evidence.tools.schema.mdio import write_node, read_node
from living_evidence.tools.extract.extractor import FakeExtractor
from living_evidence.tools.pipeline.extract_run import run_extract, needs_reextract
from living_evidence.tools.state.ledger import SCHEMA_VERSION


def _study(**kw):
    base = dict(study_id="s_1", venue_type=VenueType.peer_reviewed_journal, title="T")
    base.update(kw)
    return Study(**base)


def test_needs_reextract_predicate():
    no_claims = _study()
    assert needs_reextract(no_claims, has_fulltext=True) is True
    stale = _study(claims=["c_1"], extracted_schema_version=SCHEMA_VERSION - 1)
    assert needs_reextract(stale, has_fulltext=True) is True
    current = _study(claims=["c_1"], extracted_schema_version=SCHEMA_VERSION,
                     provenance=Provenance(fetched="full-text"))
    assert needs_reextract(current, has_fulltext=True) is False
    assert needs_reextract(current, has_fulltext=True, force=True) is True
    abstract_prior = _study(claims=["c_1"], extracted_schema_version=SCHEMA_VERSION,
                            provenance=Provenance(fetched="abstract"))
    assert needs_reextract(abstract_prior, has_fulltext=True) is True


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


def test_real_extractor_migrates_missing_signature_then_skips_unchanged_source(tmp_path):
    _seed(tmp_path, claims=["c_old"], extracted_schema_version=SCHEMA_VERSION,
          provenance=Provenance(fetched="full-text"))
    calls = []
    extractor = _recording_extractor(calls)
    first = run_extract(tmp_path, extractor, scope="kidney outcomes")
    assert first["studies_extracted"] == 1 and len(calls) == 1
    saved = read_node(tmp_path / "studies/s_1.json")
    assert saved.extraction_coverage["extraction_signature"] == extractor.extraction_signature(
        "kidney outcomes", "T", None)
    assert saved.extraction_coverage["source_text_sha256"] == hashlib.sha256(b"text").hexdigest()
    second = run_extract(tmp_path, extractor, scope="kidney outcomes")
    assert second["skipped"] == 1 and len(calls) == 1


@pytest.mark.parametrize("change", ["scope", "model", "source"])
def test_real_extractor_reextracts_when_recipe_or_rendered_source_changes(tmp_path, change):
    _seed(tmp_path)
    calls = []
    extractor = _recording_extractor(calls)
    run_extract(tmp_path, extractor, scope="kidney outcomes")
    previous = read_node(tmp_path / "studies/s_1.json").extraction_coverage
    scope = "kidney outcomes"
    if change == "scope":
        scope = "cardiovascular outcomes"
    elif change == "model":
        extractor = _recording_extractor(calls, model="m2")
    else:
        (tmp_path / "fulltext/s_1.txt").write_text("text with newly rendered table")
    result = run_extract(tmp_path, extractor, scope=scope)
    assert result["studies_extracted"] == 1 and len(calls) == 2
    saved = read_node(tmp_path / "studies/s_1.json").extraction_coverage
    changed_key = "source_text_sha256" if change == "source" else "extraction_signature"
    assert saved[changed_key] != previous[changed_key]


def test_failed_new_recipe_does_not_stamp_old_claims_as_current(tmp_path):
    _seed(tmp_path)
    calls = []
    run_extract(tmp_path, _recording_extractor(calls), scope="kidney outcomes")
    previous = read_node(tmp_path / "studies/s_1.json")

    def unavailable(*_args):
        raise OSError("offline simulated model outage")

    extractor = OpenRouterClaimExtractor("offline-test-key", "changed-model", post=unavailable)
    result = run_extract(tmp_path, extractor, scope="kidney outcomes")
    assert result["extractor_unreachable"] == 1
    saved = read_node(tmp_path / "studies/s_1.json")
    assert saved.claims == previous.claims
    assert saved.extraction_coverage == previous.extraction_coverage
