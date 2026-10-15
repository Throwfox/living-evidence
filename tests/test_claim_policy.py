import json

from living_evidence.tools.canonical.rollup import build_canonical_questions
from living_evidence.tools.claim_policy import assess_claim_content, synthesis_route
from living_evidence.tools.extract.claims import build_claims
from living_evidence.tools.extract.extractor import FakeExtractor
from living_evidence.tools.extract.verifier import FakeVerifier, VerifierUnreachable
from living_evidence.tools.normalize.normalizer import FakeNormalizer
from living_evidence.tools.pipeline.extract_run import _verify_claim, run_extract
from living_evidence.tools.pipeline.normalize_run import run_normalize
from living_evidence.tools.review.project import project_corrections
from living_evidence.tools.review.queue import build_queue
from living_evidence.tools.review.reviews_io import record_verdict
from living_evidence.tools.schema.mdio import read_node, write_node
from living_evidence.tools.schema.models import (
    Claim, ClaimRelevance, EvidenceSpan, Facet, Finding, Study, VenueType, Verification,
)


def _draft(disposition="protocol_specific", *, finding=None):
    return {
        "population": {"label": "adults", "quote": "adults", "confidence": .9},
        "intervention": {"label": "semaglutide", "quote": "semaglutide", "confidence": .9},
        "outcome": {"label": "cancer", "quote": "cancer", "confidence": .9},
        "finding": finding or {"effect": "HR", "value": .8, "quote": "HR 0.8"},
        "claim_relevance": {"disposition": disposition, "reason": f"test {disposition}"},
    }


def _claim(cid, *, relevance="protocol_specific", status="verified",
           finding=None, outcome_code="o1"):
    return Claim(
        claim_id=cid, study_id="s_1", frame="PICO", content_key="ck_" + cid,
        population=Facet(label="adults", code="p1"),
        intervention=Facet(label="semaglutide", code="i1"),
        comparator=Facet(label="placebo", code="c1"),
        outcome=Facet(label="cancer", code=outcome_code),
        finding=finding or Finding(effect="HR", value=.8, quote="HR 0.8"),
        relevance=ClaimRelevance(disposition=relevance, reason="test"),
        extraction_check=(Verification(status=status) if status else None),
        evidence=[EvidenceSpan(
            field="finding", quote="HR 0.8", chunk_id="ch_1",
            document_sha256="doc", start_char=0, end_char=6, valid=True)],
        code_status="validated",
    )


def _store(tmp_path):
    (tmp_path / "claims").mkdir()
    (tmp_path / "studies").mkdir()
    write_node(Study(study_id="s_1", venue_type=VenueType.peer_reviewed_journal,
                     study_system="human", identifiers={"pmid": "1"}),
               tmp_path / "studies" / "s_1.json")
    return tmp_path


def test_claim_relevance_is_independent_within_one_eligible_study():
    drafts = [_draft("protocol_specific"),
              {**_draft("out_of_scope"),
               "outcome": {"label": "weight loss", "quote": "weight loss", "confidence": .9}}]
    claims = build_claims("s_1", drafts, scope="GLP-1 and cancer")
    assert [c.relevance.disposition for c in claims] == ["protocol_specific", "out_of_scope"]
    assert claims[0].relevance.judged_against == "GLP-1 and cancer"
    assert not claims[0].needs_review
    assert not claims[1].needs_review


def test_missing_or_legacy_relevance_fails_open_to_review():
    fresh = build_claims("s_1", [{k: v for k, v in _draft().items()
                                   if k != "claim_relevance"}])[0]
    assert fresh.relevance.disposition == "uncertain" and fresh.needs_review
    legacy = Claim.model_validate({
        "node_type": "claim", "claim_id": "c_old", "study_id": "s_1", "frame": "PICO",
        "population": {"label": "adults"}, "intervention": {"label": "drug"},
        "outcome": {"label": "cancer"},
    })
    assert legacy.relevance.disposition == "uncertain"
    assert legacy.content_assessment.disposition == "insufficient_content"
    assert legacy.needs_review
    assert synthesis_route(legacy)[0] is None


def test_minimum_content_separates_quantitative_qualitative_and_incomplete():
    quantitative = _claim("c_q")
    qualitative = _claim(
        "c_n", finding=Finding(direction="lower risk", quote="risk appeared lower"))
    incomplete = _claim("c_i", finding=Finding(value=.8, quote="0.8"))
    assert assess_claim_content(quantitative).evidence_type == "quantitative"
    assert assess_claim_content(qualitative).evidence_type == "qualitative"
    assert assess_claim_content(qualitative).disposition == "complete"
    assert assess_claim_content(incomplete).disposition == "insufficient_content"


def test_verification_records_cause_specific_and_technical_dispositions():
    claim = _claim("c_v")
    checked, mismatch, technical = _verify_claim(
        claim, "source", FakeVerifier({"status": "unsupported", "reason": "not found"}),
        input_reference={"sha256": "abc"})
    assert mismatch and not technical
    assert checked.extraction_check.cause == "source_not_found"
    assert checked.extraction_check.input_reference == {"sha256": "abc"}

    class Down:
        def verify(self, *_args):
            raise VerifierUnreachable("down", failure_type="network_error")

    failed, mismatch, technical = _verify_claim(claim, "source", Down())
    assert technical and not mismatch
    assert failed.extraction_check.cause == "technical_failure"
    assert synthesis_route(failed)[0] is None


def test_formal_synthesis_requires_exact_finding_evidence():
    claim = _claim("c_no_evidence").model_copy(update={"evidence": []})

    assert synthesis_route(claim) == (None, "evidence:missing_valid_finding")


def test_formal_synthesis_gate_and_qualitative_route(tmp_path):
    store = _store(tmp_path)
    claims = [
        _claim("c_quant"),
        _claim("c_narr", finding=Finding(direction="lower", quote="appeared lower")),
        _claim("c_out", relevance="out_of_scope"),
        _claim("c_unc", relevance="uncertain"),
        _claim("c_tech", status="technical_failure"),
        _claim("c_bad", finding=Finding(value=.8, quote="0.8")),
        _claim("c_human", status=None),
    ]
    for claim in claims:
        write_node(claim, store / "claims" / f"{claim.claim_id}.json")
    (store / "reviews").mkdir()
    (store / "reviews" / f"{store.name}.json").write_text(json.dumps({
        "claims": {"ck_c_human": {"verdict": "approve"}}
    }), encoding="utf-8")
    result = build_canonical_questions(store, allow_incomplete=True,
                                       override_reason="unit test fixture")
    [question] = [read_node(p) for p in (store / "canonical_question").glob("q_*.json")]
    assert sorted(question.answered_by) == ["c_human", "c_quant"]
    assert question.narrative_answered_by == ["c_narr"]
    assert result["included_quantitative_claims"] == 2
    assert result["included_narrative_claims"] == 1
    assert result["exclusion_counts"] == {
        "content:insufficient_content": 1,
        "relevance:out_of_scope": 1,
        "relevance:uncertain": 1,
        "verification:technical_failure": 1,
    }


def test_normalize_reports_relevance_without_dropping_retained_claim(tmp_path):
    store = _store(tmp_path)
    claim = _claim("c_out", relevance="out_of_scope", outcome_code=None)
    write_node(claim, store / "claims" / "c_out.json")
    vroot = tmp_path / "vocab"
    vroot.mkdir()
    (vroot / "outcomes.json").write_text(
        '[{"code":"o1","label":"cancer","synonyms":["cancer"],"status":"validated"}]',
        encoding="utf-8")
    for dim in ("populations", "interventions", "comparators", "data_sources", "confounders"):
        (vroot / f"{dim}.json").write_text("[]", encoding="utf-8")
    result = run_normalize(store, FakeNormalizer(), vocab_root=vroot)
    retained = read_node(store / "claims" / "c_out.json")
    assert retained.outcome.code == "o1"
    assert result["claims_excluded_by_relevance"] == 1
    assert result["relevance_disposition_counts"] == {"out_of_scope": 1}


def test_human_relevance_survives_machine_rerun_until_explicit_readjudication(tmp_path):
    store = _store(tmp_path)
    path = store / "claims" / "c_1.json"
    write_node(_claim("c_1", relevance="uncertain"), path)
    (store / "reviews").mkdir()
    review_path = store / "reviews" / f"{store.name}.json"
    review_path.write_text(json.dumps({"claims": {"ck_c_1": {
        "verdict": "approve", "relevance_disposition": "protocol_specific",
        "relevance_reason": "reviewed against protocol",
    }}}), encoding="utf-8")
    project_corrections(store)
    first = read_node(path)
    assert first.relevance.disposition == "protocol_specific"
    assert first.relevance.human_adjudicated

    # Simulate a re-extraction overwriting the machine node with a conflicting
    # machine decision; the durable content-key overlay must win again.
    write_node(_claim("c_1", relevance="out_of_scope"), path)
    project_corrections(store)
    assert read_node(path).relevance.disposition == "protocol_specific"

    # Replacing the overlay decision is explicit re-adjudication.
    review_path.write_text(json.dumps({"claims": {"ck_c_1": {
        "verdict": "reject", "relevance_disposition": "out_of_scope",
        "relevance_reason": "explicitly re-adjudicated",
    }}}), encoding="utf-8")
    project_corrections(store)
    assert read_node(path).relevance.disposition == "out_of_scope"


def test_new_human_verdict_does_not_erase_prior_relevance_adjudication(tmp_path):
    store = _store(tmp_path)
    write_node(_claim("c_1"), store / "claims" / "c_1.json")
    record_verdict(store, store.name, "ck_c_1", "approve",
                   relevance_disposition="protocol_specific", note="in scope")
    record_verdict(store, store.name, "ck_c_1", "flag", note="check estimate")
    saved = json.loads((store / "reviews" / f"{store.name}.json").read_text(encoding="utf-8"))
    decision = saved["claims"]["ck_c_1"]
    assert decision["verdict"] == "flag"
    assert decision["relevance_disposition"] == "protocol_specific"
    assert decision["relevance_reason"] == "in scope"


def test_correctness_approval_alone_does_not_hide_uncertain_relevance(tmp_path):
    store = _store(tmp_path)
    claim = _claim("c_1", relevance="uncertain")
    claim = claim.model_copy(update={
        "needs_review": True,
        "review_reasons": ["claim relevance: uncertain"],
    })
    write_node(claim, store / "claims" / "c_1.json")
    (store / "reviews").mkdir()
    (store / "reviews" / f"{store.name}.json").write_text(json.dumps({
        "claims": {"ck_c_1": {"verdict": "approve"}}
    }), encoding="utf-8")
    queue = build_queue(store, store.name)
    assert queue["counts"] == {"flagged": 1, "recorded": 0, "remaining": 1}


def test_extract_rerun_reattaches_human_relevance_by_content_key(tmp_path):
    store = _store(tmp_path)
    (store / "fulltext").mkdir()
    (store / "fulltext" / "s_1.txt").write_text("semaglutide HR 0.8 cancer in adults",
                                                  encoding="utf-8")
    run_extract(store, FakeExtractor([_draft("protocol_specific")]),
                scope="GLP-1 and cancer", fetch=None)
    [first_path] = list((store / "claims").glob("c_*.json"))
    first = read_node(first_path)
    record_verdict(store, store.name, first.content_key, "approve",
                   relevance_disposition="protocol_specific", note="human in scope")
    run_extract(store, FakeExtractor([_draft("out_of_scope")]),
                scope="GLP-1 and cancer", fetch=None, force_extract=True)
    rerun = read_node(first_path)
    assert rerun.relevance.disposition == "protocol_specific"
    assert rerun.relevance.human_adjudicated
    assert rerun.relevance.reason == "human in scope"
