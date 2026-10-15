import json
from pathlib import Path

import pytest

from living_evidence.agent.openrouter_extractor import OpenRouterClaimExtractor
from living_evidence.agent.dual_extractor import DualExtractorReconciler
from living_evidence.agent.openrouter_verifier import OpenRouterClaimVerifier
from living_evidence.tools.extract.chunks import (
    ChunkPlanError, anchor_draft, consolidate_drafts, plan_chunks,
    repair_draft_evidence, source_quote_matches,
)
from living_evidence.tools.extract.claims import build_claims
from living_evidence.tools.extract.extractor import ExtractorUnreachable
from living_evidence.tools.pipeline.extract_run import needs_reextract, run_extract
from living_evidence.tools.review.identity import study_content_key
from living_evidence.tools.schema.mdio import read_node, write_node
from living_evidence.tools.schema.models import Claim, Facet, Study, VenueType
from living_evidence.tools.state.ledger import SCHEMA_VERSION


def _resp(content):
    return json.dumps({"choices": [{"message": {"content": content}}]}).encode()


def _draft(label, quote, value=0.8):
    return {
        "frame": "PICO",
        "claim_relevance": {"disposition": "protocol_specific", "reason": "in scope"},
        "population": {"label": "adults", "quote": quote, "confidence": 0.9},
        "intervention": {"label": "semaglutide", "quote": quote, "confidence": 0.9},
        "comparator": {"label": "non-users", "quote": quote, "confidence": 0.9},
        "outcome": {"label": label, "quote": quote, "confidence": 0.9},
        "finding": {"effect": "HR", "value": value, "ci": [0.7, 0.9],
                    "direction": "lower", "quote": quote},
    }


def test_chunk_plan_covers_every_non_whitespace_character_and_is_stable():
    text = "Title\n\nMethods\n\n" + ("method sentence " * 900) + "\n\nTable 8\nlate result"
    first = plan_chunks(text, max_chars=2_000, overlap_chars=250, max_chunks=32)
    second = plan_chunks(text, max_chars=2_000, overlap_chars=250, max_chunks=32)
    assert len(first.chunks) > 1
    assert first.coverage_complete
    assert first.covered_non_whitespace_characters == first.non_whitespace_characters
    assert [c.chunk_id for c in first.chunks] == [c.chunk_id for c in second.chunks]
    assert all(len(c.text) <= 2_000 for c in first.chunks)


def test_extractor_finds_beginning_middle_and_end_and_keeps_exact_anchors():
    markers = {
        "BEGIN supported result": "beginning outcome",
        "MIDDLE supported result": "middle outcome",
        "END supported result": "ending outcome",
    }
    text = ("BEGIN supported result\n\n" + "A " * 2_500 + "\n\n" +
            "MIDDLE supported result\n\n" + "B " * 2_500 + "\n\n" +
            "END supported result")

    def post(_url, _headers, body):
        prompt = json.loads(body)["messages"][1]["content"]
        drafts = [_draft(label, marker) for marker, label in markers.items()
                  if marker in prompt]
        return _resp(json.dumps(drafts))

    extractor = OpenRouterClaimExtractor(
        "k", "m", post=post, max_chunk_chars=2_500,
        overlap_chars=300, max_chunks=16)
    drafts = extractor.extract(text, "scope", "Title")
    assert {d["outcome"]["label"] for d in drafts} == set(markers.values())
    assert extractor.last_chunk_plan["coverage_complete"] is True
    assert extractor.last_chunk_plan["chunk_count"] > 1
    for draft in drafts:
        assert draft["_source_evidence"]
        assert all(e["valid"] for e in draft["_source_evidence"])
        assert all(text[e["start_char"]:e["end_char"]] == e["quote"]
                   for e in draft["_source_evidence"])


def test_overlap_recovers_boundary_context_for_a_late_table_claim():
    population = "Adults receiving semaglutide"
    finding = "Cancer mortality HR 0.80 (95% CI 0.70-0.91)"
    first_block = ("background sentence " * 55) + population
    table = f"Table 8\nOutcome | Estimate\n{finding}"
    text = f"# Results\n\n{first_block}\n\n{table}"
    draft = _draft("cancer mortality", finding)
    draft["population"]["quote"] = population

    def post(_url, _headers, body):
        prompt = json.loads(body)["messages"][1]["content"]
        found = population in prompt and finding in prompt
        return _resp(json.dumps([draft] if found else []))

    extractor = OpenRouterClaimExtractor(
        "k", "m", post=post, max_chunk_chars=1_100,
        overlap_chars=300, max_chunks=8)
    drafts = extractor.extract(text, "scope", "Title")

    assert len(drafts) == 1
    assert extractor.last_chunk_plan["chunk_count"] > 1
    assert any(chunk["start_char"] < chunk["core_start_char"]
               for chunk in extractor.last_chunk_plan["chunks"][1:])
    anchored_fields = {e["field"] for e in drafts[0]["_source_evidence"] if e["valid"]}
    assert {"population", "finding"} <= anchored_fields


def test_overlap_duplicates_merge_but_different_findings_are_quarantined():
    first = _draft("cancer incidence", "supported result", value=0.8)
    first["_source_evidence"] = [{"field": "finding", "quote": "supported result",
                                   "chunk_id": "ch_a", "section": "Results",
                                   "document_sha256": "x", "start_char": 10,
                                   "end_char": 26, "valid": True}]
    duplicate = json.loads(json.dumps(first))
    duplicate["_source_evidence"][0]["chunk_id"] = "ch_b"
    different = _draft("cancer incidence", "supported result 2", value=1.3)
    merged, _ = consolidate_drafts([first, duplicate, different])
    assert len(merged) == 2
    assert len(merged[0]["_source_evidence"]) == 2
    assert all(any("cross-chunk claim conflict" in reason
                   for reason in draft["_review"]) for draft in merged)


def test_study_metadata_is_accumulated_and_conflicts_are_visible():
    a = _draft("outcome", "quote")
    b = json.loads(json.dumps(a))
    a["synthesis"] = {"n_studies": 10, "databases": ["MEDLINE"]}
    b["synthesis"] = {"n_studies": 11, "databases": ["Embase"]}
    a["_source_chunk"] = {"chunk_id": "ch_a", "document_sha256": "doc",
                          "start_char": 0, "end_char": 100}
    b["_source_chunk"] = {"chunk_id": "ch_b", "document_sha256": "doc",
                          "start_char": 100, "end_char": 200}
    merged, conflicts = consolidate_drafts([a, b])
    assert merged[0]["synthesis"]["databases"] == ["MEDLINE", "Embase"]
    assert any("synthesis.n_studies" in value for value in conflicts)
    assert "study metadata conflict" in merged[0]["_review"]
    assert {item["source_chunk"]["chunk_id"]
            for item in merged[0]["_study_metadata_sources"]} == {"ch_a", "ch_b"}


def test_verifier_uses_late_source_anchor_instead_of_document_prefix():
    late = "LATE exact HR 0.80"
    text = "P" * 25_000 + "\n\nResults\n\n" + late

    def extract_post(_url, _headers, body):
        prompt = json.loads(body)["messages"][1]["content"]
        return _resp(json.dumps([_draft("late outcome", late)] if late in prompt else []))

    extractor = OpenRouterClaimExtractor(
        "k", "m", post=extract_post, max_chunk_chars=8_000,
        overlap_chars=800, max_chunks=10)
    drafts = extractor.extract(text, "scope", "Title")
    claim = build_claims("s_1", drafts, fetched="full-text")[0]
    captured = {}

    def verify_post(_url, _headers, body):
        captured.update(json.loads(body))
        return _resp(json.dumps({"status": "verified", "cause": "supported",
                                 "reason": "exact late evidence", "source_value": "0.80"}))

    verdict = OpenRouterClaimVerifier("k", "v", post=verify_post).verify(claim, text)
    verifier_text = captured["messages"][1]["content"]
    assert verdict["status"] == "verified"
    assert late in verifier_text
    assert len(verifier_text) < 12_000


def test_stale_anchor_cannot_be_reported_as_verified():
    text = "Results\n\nexact evidence"
    plan = plan_chunks(text)
    draft = _draft("outcome", "exact evidence")
    from living_evidence.tools.extract.chunks import anchor_draft
    claim = build_claims("s_1", [anchor_draft(draft, plan.chunks[0])])[0]
    called = {"value": False}

    def post(*_args):
        called["value"] = True
        return _resp("{}")

    verdict = OpenRouterClaimVerifier("k", "v", post=post).verify(
        claim, text.replace("exact evidence", "altered evidence"))
    assert verdict["status"] == "unsupported"
    assert verdict["cause"] == "source_not_found"
    assert called["value"] is False


def test_model_returned_provenance_is_discarded_and_rebuilt():
    text = "Results\n\nexact evidence"
    chunk = plan_chunks(text).chunks[0]
    draft = _draft("outcome", "exact evidence")
    draft["_source_evidence"] = [{
        "field": "finding", "quote": "invented", "chunk_id": "model_chunk",
        "section": "invented", "document_sha256": "wrong", "start_char": 999,
        "end_char": 1007, "valid": True,
    }]
    anchored = anchor_draft(draft, chunk)
    assert all(value["document_sha256"] == chunk.document_sha256
               for value in anchored["_source_evidence"])
    assert all(value["chunk_id"] == chunk.chunk_id
               for value in anchored["_source_evidence"])
    assert all(value["quote"] == "exact evidence" and value["valid"]
               for value in anchored["_source_evidence"])


def test_safe_quote_normalization_returns_exact_source_offsets():
    source = "Result: HR 0.80\n  (95% CI 0.70–0.90)."
    quote = "result: HR 0.80 (95% CI 0.70-0.90)."

    matches = source_quote_matches(source, quote)

    assert len(matches) == 1
    start, end = matches[0]
    assert source[start:end] == "Result: HR 0.80\n  (95% CI 0.70–0.90)."


def test_safe_quote_normalization_folds_pdf_line_end_hyphenation():
    source = "GLP-\n1RA medications had long-\nterm follow-up."

    matches = source_quote_matches(
        source, "GLP-1RA medications had long-term follow-up.")

    assert matches == [(0, len(source))]


def test_safe_quote_normalization_ignores_invisible_rendering_marks():
    source = "GLP-\u00ad1RA\u200b follow-up"

    matches = source_quote_matches(source, "GLP-1RA follow-up")

    assert matches == [(0, len(source))]


def test_anchor_replaces_normalized_or_ellipsis_quote_with_verbatim_source():
    text = ("Results\n\nnew users of dipeptidyl peptidase 4 inhibitors "
            "(DPP-4is) were the comparator")
    chunk = plan_chunks(text).chunks[0]
    draft = _draft("outcome", "Results")
    draft["comparator"] = {
        "label": "DPP-4 inhibitors",
        "quote": "new users of... dipeptidyl peptidase 4 inhibitors (DPP-4is)",
        "confidence": 0.9,
    }

    anchored = anchor_draft(draft, chunk)
    comparator = next(span for span in anchored["_source_evidence"]
                      if span["field"] == "comparator")

    assert comparator["valid"] is True
    assert comparator["quote"] == "dipeptidyl peptidase 4 inhibitors (DPP-4is)"
    assert anchored["comparator"]["quote"] == comparator["quote"]
    assert text[comparator["start_char"]:comparator["end_char"]] == comparator["quote"]


def test_full_document_repair_relocates_only_unique_quote():
    text = "Title population phrase\n\n" + ("A " * 700) + "\n\nResults here"
    plan = plan_chunks(text, max_chars=900, overlap_chars=100, max_chunks=8)
    late = plan.chunks[-1]
    draft = _draft("outcome", "Results here")
    anchored = anchor_draft(draft, late)
    anchored["population"]["quote"] = "Title population phrase"
    anchored["_source_evidence"].append({
        "field": "population", "quote": "Title population phrase",
        "chunk_id": late.chunk_id, "section": late.section,
        "document_sha256": plan.document_sha256,
        "start_char": None, "end_char": None, "valid": False,
    })

    repaired = repair_draft_evidence(anchored, plan, text)
    population = [span for span in repaired["_source_evidence"]
                  if span["field"] == "population"][-1]

    assert population["valid"] is True
    assert population["chunk_id"] == plan.chunks[0].chunk_id
    assert text[population["start_char"]:population["end_char"]] == population["quote"]


def test_invalid_null_confidence_interval_is_omitted_and_flagged():
    draft = _draft("outcome", "supported result")
    draft["finding"]["ci"] = [None, None]

    claim = build_claims("s_1", [draft], fetched="full-text")[0]

    assert claim.finding.ci is None
    assert claim.needs_review is True
    assert "invalid confidence interval omitted" in claim.review_reasons


def test_dual_extractor_checkpoints_successful_chunks_and_resumes_only_failures(tmp_path):
    text = "First section\n\n" + ("A " * 520) + "\n\nSecond section\n\n" + ("B " * 520)
    assert len(plan_chunks(text, max_chars=1_200, overlap_chars=100,
                           max_chunks=8).chunks) >= 2
    calls = {"a": 0, "b": 0, "judge": 0}
    fail_second_b = {"value": True}

    def post(_url, _headers, body):
        payload = json.loads(body)
        model = payload["model"]
        calls[model] += 1
        if model == "b" and calls["b"] == 2 and fail_second_b["value"]:
            raise OSError("second chunk temporarily unavailable")
        return _resp("[]")

    extractor = DualExtractorReconciler(
        "k", "a", "b", "judge", post=post, max_chunk_chars=1_200,
        overlap_chars=100, max_chunks=8)
    checkpoint_dir = tmp_path / "checkpoints"
    extractor.set_checkpoint_context(checkpoint_dir, "s_resume")

    assert extractor.extract(text, "scope", "Title") == []
    first = extractor.last_chunk_completion
    assert first["coverage_status"] == "partial"
    assert first["successful_chunks"] >= 1
    assert first["failed_chunks"]
    successful_before = first["successful_chunks"]
    a_before, b_before, judge_before = calls["a"], calls["b"], calls["judge"]

    fail_second_b["value"] = False
    assert extractor.extract(text, "scope", "Title") == []
    second = extractor.last_chunk_completion
    assert second["coverage_status"] == "complete"
    assert second["successful_chunks"] == second["total_chunks"]
    assert sum(bool(x.get("checkpoint_reused")) for x in extractor.last_trace) == successful_before
    # Only the chunks that failed in the first run invoke A, B and the judge again.
    failed_before = len(first["failed_chunks"])
    assert calls["a"] - a_before == failed_before
    assert calls["b"] - b_before == failed_before
    assert calls["judge"] - judge_before == failed_before


def test_partial_chunk_results_are_persisted_annotated_and_scheduled_for_resume(tmp_path):
    (tmp_path / "studies").mkdir()
    (tmp_path / "claims").mkdir()
    (tmp_path / "fulltext").mkdir()
    study = Study(
        study_id="s_partial", venue_type=VenueType.peer_reviewed_journal,
        identifiers={}, title="Partial extraction", study_type="primary",
        extracted_schema_version=SCHEMA_VERSION - 1)
    write_node(study, tmp_path / "studies" / "s_partial.json")
    (tmp_path / "fulltext" / "s_partial.txt").write_text(
        "Results\n\nfirst supported result", encoding="utf-8")

    class PartialExtractor:
        last_trace = []
        last_metadata_conflicts = []

        def __init__(self):
            self.calls = 0
            self.last_chunk_plan = None
            self.last_chunk_completion = None

        def set_checkpoint_context(self, *_args):
            return None

        def extract(self, *_args, **_kwargs):
            self.calls += 1
            self.last_chunk_plan = {"coverage_complete": True, "chunk_count": 2}
            self.last_chunk_completion = {
                "coverage_status": "partial", "total_chunks": 2,
                "successful_chunks": 1,
                "successful_chunk_ids": ["ch_1"],
                "failed_chunks": [{"chunk_id": "ch_2", "error": "timeout"}],
            }
            return [_draft("new outcome", "first supported result")]

    extractor = PartialExtractor()
    first = run_extract(tmp_path, extractor, fetch=None)
    saved = read_node(tmp_path / "studies" / "s_partial.json")
    assert first["studies_partially_extracted"] == 1
    assert first["studies_extracted"] == 0
    assert saved.claims
    assert saved.extraction_coverage["successful_chunks"] == 1
    assert any("1/2 chunks successful" in reason for reason in saved.review_reasons)
    assert needs_reextract(saved, has_fulltext=True) is True

    # A normal continuation does not skip this current-schema partial study.
    second = run_extract(tmp_path, extractor, fetch=None)
    assert extractor.calls == 2
    assert second["studies_partially_extracted"] == 1


def test_middle_chunk_failure_preserves_prior_claim_set_and_completion_stamp(tmp_path):
    (tmp_path / "studies").mkdir()
    (tmp_path / "claims").mkdir()
    (tmp_path / "fulltext").mkdir()
    study = Study(
        study_id="s_long", venue_type=VenueType.peer_reviewed_journal,
        identifiers={}, title="Long study", study_type="primary",
        claims=["c_old"], extracted_schema_version=3)
    old = Claim(
        claim_id="c_old", study_id="s_long", frame="PICO",
        population=Facet(label="adults"), intervention=Facet(label="semaglutide"),
        outcome=Facet(label="old outcome"))
    write_node(study, tmp_path / "studies" / "s_long.json")
    write_node(old, tmp_path / "claims" / "c_old.json")
    source = "First result\n\n" + "A " * 1_500 + "\n\n" + "Middle\n\n" + "B " * 1_500
    (tmp_path / "fulltext" / "s_long.txt").write_text(source)
    calls = {"n": 0}

    def post(_url, _headers, _body):
        calls["n"] += 1
        if calls["n"] == 2:
            raise OSError("middle chunk unavailable")
        return _resp(json.dumps([_draft("new outcome", "First result")]))

    extractor = OpenRouterClaimExtractor(
        "k", "m", post=post, max_chunk_chars=2_000,
        overlap_chars=200, max_chunks=10)
    result = run_extract(tmp_path, extractor, fetch=None)
    after = read_node(tmp_path / "studies" / "s_long.json")
    assert result["extractor_unreachable"] == 1
    assert result["studies_extracted"] == 0
    assert after.claims == ["c_old"] and after.extracted_schema_version == 3
    assert (tmp_path / "claims" / "c_old.json").exists()
    assert list((tmp_path / "claims").glob("c_*.json")) == [tmp_path / "claims" / "c_old.json"]
    run_dir = tmp_path / "_audit" / "runs" / result["run_id"]
    plan_artifact = json.loads((run_dir / "chunk-plans" / "s_long.json").read_text())
    assert plan_artifact["coverage_complete"] is True
    call_artifact = json.loads((run_dir / "calls" / "extractor-s_long.json").read_text())
    assert any("middle chunk unavailable" in (entry.get("error") or "")
               for entry in call_artifact["call_trace"])


def test_prefix_era_schema_reruns_preserves_human_overlay_and_store_integrity(tmp_path):
    (tmp_path / "studies").mkdir()
    (tmp_path / "claims").mkdir()
    (tmp_path / "fulltext").mkdir()
    (tmp_path / "reviews").mkdir()
    identifiers = {"pmid": "49000001"}
    study_key = study_content_key(identifiers)
    draft = _draft("cancer incidence", "supported HR 0.80")
    draft["synthesis"] = {"n_studies": 12, "databases": ["MEDLINE"]}
    draft["_study_metadata_sources"] = [{
        "field": "synthesis",
        "source_chunk": {"chunk_id": "ch_meta", "document_sha256": "doc",
                         "start_char": 10, "end_char": 30},
    }]
    expected = build_claims(
        "s_legacy", [draft], fetched="full-text", study_key=study_key,
        study_type="primary", scope="GLP-1 and cancer")[0]
    old = expected.model_copy(update={"claim_id": "c_old_prefix"})
    study = Study(
        study_id="s_legacy", venue_type=VenueType.peer_reviewed_journal,
        identifiers=identifiers, title="Legacy prefix-era extraction",
        study_type="primary", claims=[old.claim_id],
        extracted_schema_version=SCHEMA_VERSION - 1)
    write_node(study, tmp_path / "studies" / "s_legacy.json")
    write_node(old, tmp_path / "claims" / f"{old.claim_id}.json")
    (tmp_path / "fulltext" / "s_legacy.txt").write_text(
        "Results\n\nsupported HR 0.80", encoding="utf-8")
    (tmp_path / "reviews" / f"{tmp_path.name}.json").write_text(
        json.dumps({"claims": {expected.content_key: {
            "verdict": "approve",
            "field_corrections": {
                "finding.value": {"value": 0.77, "note": "human adjudication"},
            },
        }}}), encoding="utf-8")

    from living_evidence.tools.extract.extractor import FakeExtractor
    result = run_extract(
        tmp_path, FakeExtractor([draft]), scope="GLP-1 and cancer", fetch=None)

    refreshed_study = read_node(tmp_path / "studies" / "s_legacy.json")
    refreshed_claim = read_node(
        tmp_path / "claims" / f"{refreshed_study.claims[0]}.json")
    assert result["studies_extracted"] == 1 and result["skipped"] == 0
    assert refreshed_study.extracted_schema_version == SCHEMA_VERSION
    assert refreshed_study.synthesis.n_studies == 12
    assert refreshed_study.metadata_source_references[0]["source_chunk"]["chunk_id"] == "ch_meta"
    assert refreshed_claim.finding.value == 0.77
    assert any("human-corrected finding.value" in reason
               for reason in refreshed_claim.review_reasons)
    assert not (tmp_path / "claims" / "c_old_prefix.json").exists()
    assert result["store_integrity_errors"] == 0
    run_dir = tmp_path / "_audit" / "runs" / result["run_id"]
    assert json.loads((run_dir / "store-integrity.json").read_text())["status"] == "pass"


def test_late_fatal_verifier_failure_cannot_partially_replace_claim_set(tmp_path):
    (tmp_path / "studies").mkdir()
    (tmp_path / "claims").mkdir()
    (tmp_path / "fulltext").mkdir()
    study = Study(
        study_id="s_verify_gate", venue_type=VenueType.peer_reviewed_journal,
        identifiers={}, title="Verifier completion gate", study_type="primary",
        claims=["c_old"], extracted_schema_version=SCHEMA_VERSION - 1)
    old = Claim(
        claim_id="c_old", study_id=study.study_id, frame="PICO",
        population=Facet(label="adults"), intervention=Facet(label="semaglutide"),
        outcome=Facet(label="old outcome"))
    write_node(study, tmp_path / "studies" / f"{study.study_id}.json")
    write_node(old, tmp_path / "claims" / "c_old.json")
    (tmp_path / "fulltext" / f"{study.study_id}.txt").write_text(
        "Results\n\nfirst result\n\nsecond result", encoding="utf-8")

    drafts = [_draft("first outcome", "first result"),
              _draft("second outcome", "second result")]
    from living_evidence.tools.extract.extractor import FakeExtractor

    class FatalSecondVerifier:
        def __init__(self):
            self.calls = 0

        def verify(self, *_args):
            self.calls += 1
            if self.calls == 2:
                raise RuntimeError("unexpected verifier crash")
            return {"status": "verified", "cause": "supported", "reason": "ok"}

    with pytest.raises(RuntimeError, match="unexpected verifier crash"):
        run_extract(
            tmp_path, FakeExtractor(drafts), verifier=FatalSecondVerifier(),
            scope="GLP-1 and cancer", fetch=None)

    unchanged = read_node(tmp_path / "studies" / f"{study.study_id}.json")
    assert unchanged.claims == ["c_old"]
    assert unchanged.extracted_schema_version == SCHEMA_VERSION - 1
    assert [path.name for path in (tmp_path / "claims").glob("c_*.json")] == ["c_old.json"]


def test_claim_set_commit_rolls_back_if_a_node_write_fails(tmp_path, monkeypatch):
    import living_evidence.tools.pipeline.extract_run as extract_module

    (tmp_path / "studies").mkdir()
    (tmp_path / "claims").mkdir()
    (tmp_path / "fulltext").mkdir()
    study = Study(
        study_id="s_commit_gate", venue_type=VenueType.peer_reviewed_journal,
        identifiers={}, title="Atomic Claim-set commit", study_type="primary",
        claims=["c_old"], extracted_schema_version=SCHEMA_VERSION - 1)
    old = Claim(
        claim_id="c_old", study_id=study.study_id, frame="PICO",
        population=Facet(label="adults"), intervention=Facet(label="semaglutide"),
        outcome=Facet(label="old outcome"))
    write_node(study, tmp_path / "studies" / f"{study.study_id}.json")
    write_node(old, tmp_path / "claims" / "c_old.json")
    (tmp_path / "fulltext" / f"{study.study_id}.txt").write_text(
        "Results\n\nfirst result\n\nsecond result", encoding="utf-8")

    real_write = extract_module.write_node
    writes = {"new_claims": 0}

    def fail_second_new_claim(obj, path, *args, **kwargs):
        target = Path(path)
        if target.parent.name == "claims" and target.name != "c_old.json":
            writes["new_claims"] += 1
            if writes["new_claims"] == 2:
                raise OSError("simulated Claim commit failure")
        return real_write(obj, path, *args, **kwargs)

    monkeypatch.setattr(extract_module, "write_node", fail_second_new_claim)
    from living_evidence.tools.extract.extractor import FakeExtractor
    with pytest.raises(OSError, match="simulated Claim commit failure"):
        run_extract(
            tmp_path,
            FakeExtractor([_draft("first outcome", "first result"),
                           _draft("second outcome", "second result")]),
            scope="GLP-1 and cancer", fetch=None)

    unchanged = read_node(tmp_path / "studies" / f"{study.study_id}.json")
    assert unchanged.claims == ["c_old"]
    assert unchanged.extracted_schema_version == SCHEMA_VERSION - 1
    assert [path.name for path in (tmp_path / "claims").glob("c_*.json")] == ["c_old.json"]


def test_chunk_budget_exhaustion_is_explicit_and_makes_no_calls():
    called = {"n": 0}

    def post(*_args):
        called["n"] += 1
        return _resp("[]")

    extractor = OpenRouterClaimExtractor(
        "k", "m", post=post, max_chunk_chars=100,
        overlap_chars=10, max_chunks=2)
    with pytest.raises(ExtractorUnreachable, match="chunk plan failed"):
        extractor.extract("x " * 500, "scope", "Title")
    assert extractor.last_chunk_plan["coverage_complete"] is False
    assert called["n"] == 0


def test_raw_planner_budget_exception_is_specific():
    with pytest.raises(ChunkPlanError):
        plan_chunks("x " * 500, max_chars=100, overlap_chars=10, max_chunks=2)


def test_dual_extractor_reports_each_chunk_step_to_progress_callback(tmp_path):
    text = "First section\n\n" + ("A " * 520) + "\n\nSecond section\n\n" + ("B " * 520)
    total = len(plan_chunks(text, max_chars=1_200, overlap_chars=100, max_chunks=8).chunks)
    extractor = DualExtractorReconciler(
        "k", "a", "b", "judge", post=lambda *_: _resp("[]"), max_chunk_chars=1_200,
        overlap_chars=100, max_chunks=8)
    seen = []
    extractor.set_progress_callback(seen.append)
    extractor.extract(text, "scope", "Title")
    assert [e["step"] for e in seen if e["chunk"] == 1] == ["extractor A", "extractor B", "judge"]
    assert {e["chunks"] for e in seen} == {total}
    assert max(e["chunk"] for e in seen) == total

    # A resumed run reports reused checkpoints rather than going silent.
    extractor.set_checkpoint_context(tmp_path / "ck", "s_p")
    extractor.extract(text, "scope", "Title")
    seen.clear()
    extractor.extract(text, "scope", "Title")
    assert [e["step"] for e in seen] == ["checkpoint reused"] * total
