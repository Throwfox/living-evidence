import json
from pathlib import Path
from living_evidence.tools.canonical.rollup import build_canonical_questions
from living_evidence.tools.claims.role import parse_roles
from living_evidence.tools.schema.mdio import read_node, write_node
from living_evidence.tools.schema.models import (
    Claim, ClaimRelevance, EvidenceSpan, Facet, Finding, RWEMethods, Study,
    VenueType, Verification,
)


def _setup(tmp_path):
    (tmp_path / "studies").mkdir(); (tmp_path / "claims").mkdir()
    vroot = tmp_path / "vocab"; vroot.mkdir()
    (vroot / "outcomes.json").write_text(
        '[{"code":"MACE","label":"MACE","broader":["ctcae-cardiac-ge2"],"status":"validated"},'
        '{"code":"ctcae-cardiac-ge2","label":"CTCAE cardiac","status":"validated"}]', encoding="utf-8")
    for d in ("interventions","populations","comparators"):
        (vroot / f"{d}.json").write_text("[]", encoding="utf-8")
    write_node(Study(study_id="s_1", venue_type=VenueType.peer_reviewed_journal, study_system="human"),
               tmp_path / "studies" / "s_1.json")
    return tmp_path, vroot


def _coded_claim(cid, ocode):
    return Claim(claim_id=cid, study_id="s_1", frame="PICO",
                 intervention=Facet(label="GLP-1 RA", code="glp1-ra"),
                 outcome=Facet(label="o", code=ocode),
                 population=Facet(label="T2D", code="t2d"),
                 comparator=Facet(label="non-user", code="non-user"),
                 finding=Finding(effect="HR", value=1.0, quote="HR 1.0"),
                 evidence=[EvidenceSpan(field="finding", quote="HR 1.0",
                                        chunk_id="ch_1", document_sha256="doc",
                                        start_char=0, end_char=6, valid=True)],
                 relevance=ClaimRelevance(disposition="protocol_specific", reason="in scope"),
                 extraction_check=Verification(status="verified", cause="supported"),
                 code_status="validated", content_key="ck_"+cid)


def test_groups_claims_by_codes(tmp_path):
    store, vroot = _setup(tmp_path)
    # two claims, same codes -> one question with 2 answered_by
    write_node(_coded_claim("c_1", "MACE"), store / "claims" / "c_1.json")
    write_node(_coded_claim("c_2", "MACE"), store / "claims" / "c_2.json")
    write_node(_coded_claim("c_3", "ctcae-cardiac-ge2"), store / "claims" / "c_3.json")
    res = build_canonical_questions(store, vocab_root=vroot, allow_incomplete=True,
                                    override_reason="unit test fixture")
    qs = [read_node(p) for p in sorted((store / "canonical_question").glob("q_*.json"))]
    assert res["questions"] == 2
    mace = next(q for q in qs if q.key.outcome == "MACE")
    assert sorted(mace.answered_by) == ["c_1", "c_2"]
    assert mace.status == "validated"


def test_skips_uncoded_outcome(tmp_path):
    store, vroot = _setup(tmp_path)
    write_node(_coded_claim("c_1", "MACE"), store / "claims" / "c_1.json")
    bad = _coded_claim("c_2", "MACE").model_copy(update={"outcome": Facet(label="o", code=None)})
    write_node(bad, store / "claims" / "c_2.json")
    res = build_canonical_questions(store, vocab_root=vroot, allow_incomplete=True,
                                    override_reason="unit test fixture")
    mace = next(read_node(p) for p in (store / "canonical_question").glob("q_*.json"))
    assert mace.answered_by == ["c_1"]


def test_hierarchical_rollup_unions_narrower(tmp_path):
    store, vroot = _setup(tmp_path)
    write_node(_coded_claim("c_1", "MACE"), store / "claims" / "c_1.json")
    write_node(_coded_claim("c_2", "ctcae-cardiac-ge2"), store / "claims" / "c_2.json")
    build_canonical_questions(store, vocab_root=vroot, hierarchical=True,
                              allow_incomplete=True, override_reason="unit test fixture")
    qs = [read_node(p) for p in (store / "canonical_question").glob("q_*.json")]
    broad = next(q for q in qs if q.key.outcome == "ctcae-cardiac-ge2")
    # broader question's answered_by unions its own claim + MACE (a narrower code)
    assert sorted(broad.answered_by) == ["c_1", "c_2"]


def _role_claim(cid, *, is_primary=None, olabel="o", subgroup=None):
    rwe = RWEMethods(subgroup_analyses=list(subgroup or [])) if subgroup else None
    return Claim(claim_id=cid, study_id="s_1", frame="PICO",
                 intervention=Facet(label="GLP-1 RA", code="glp1-ra"),
                 outcome=Facet(label=olabel, code="MACE", is_primary=is_primary),
                 population=Facet(label="T2D", code="t2d"),
                 comparator=Facet(label="non-user", code="non-user"),
                 finding=Finding(effect="HR", value=1.0, quote="HR 1.0"),
                 evidence=[EvidenceSpan(field="finding", quote="HR 1.0",
                                        chunk_id="ch_1", document_sha256="doc",
                                        start_char=0, end_char=6, valid=True)],
                 relevance=ClaimRelevance(disposition="protocol_specific", reason="in scope"),
                 extraction_check=Verification(status="verified", cause="supported"),
                 code_status="validated", content_key="ck_" + cid, rwe=rwe)


def test_roles_filter_excludes_subgroup_claims(tmp_path):
    store, vroot = _setup(tmp_path)
    write_node(_role_claim("c_p", is_primary=True), store / "claims" / "c_p.json")
    write_node(_role_claim("c_s", is_primary=False), store / "claims" / "c_s.json")
    write_node(_role_claim("c_g", is_primary=False, olabel="MACE in BMI 30-40 kg/m²",
                           subgroup=["BMI 30-40 kg/m²"]), store / "claims" / "c_g.json")
    # no filter: all three share the MACE code -> one question with all three
    build_canonical_questions(store, vocab_root=vroot, allow_incomplete=True,
                              override_reason="unit test fixture")
    mace = next(read_node(p) for p in (store / "canonical_question").glob("q_*.json"))
    assert sorted(mace.answered_by) == ["c_g", "c_p", "c_s"]
    # focus main (primary+secondary): the subgroup claim drops out
    build_canonical_questions(store, vocab_root=vroot, roles=parse_roles("main"),
                              allow_incomplete=True, override_reason="unit test fixture")
    mace = next(read_node(p) for p in (store / "canonical_question").glob("q_*.json"))
    assert sorted(mace.answered_by) == ["c_p", "c_s"]


def test_broadened_status_reflects_own_provisional_claim(tmp_path):
    # Same (pop,int,comp,system): narrower MACE claim is validated, but the
    # broader ctcae code's OWN direct claim is provisional. The broadened ctcae
    # question unions BOTH (c_1 narrower + c_2 own), so its status must be
    # provisional. The buggy code derived the broadened flag only from the
    # narrower group's validity, ignoring the broader code's own claims, and
    # wrongly wrote status="validated".
    store, vroot = _setup(tmp_path)
    write_node(_coded_claim("c_1", "MACE"), store / "claims" / "c_1.json")
    ctcae = _coded_claim("c_2", "ctcae-cardiac-ge2").model_copy(
        update={"code_status": "provisional"})
    write_node(ctcae, store / "claims" / "c_2.json")
    build_canonical_questions(store, vocab_root=vroot, hierarchical=True,
                              allow_incomplete=True, override_reason="unit test fixture")
    qs = [read_node(p) for p in (store / "canonical_question").glob("q_*.json")]
    broad = next(q for q in qs if q.key.outcome == "ctcae-cardiac-ge2")
    assert sorted(broad.answered_by) == ["c_1", "c_2"]
    assert broad.status == "provisional"


def test_completeness_is_separate_from_code_validation(tmp_path):
    store, vroot = _setup(tmp_path)
    claim = _coded_claim("c_1", "MACE").model_copy(update={"comparator": None})
    write_node(claim, store / "claims" / "c_1.json")

    result = build_canonical_questions(
        store, vocab_root=vroot, allow_incomplete=True,
        override_reason="unit test fixture")

    question = next(read_node(p) for p in (store / "canonical_question").glob("q_*.json"))
    assert question.status == "validated"
    assert question.code_validation_status == "validated"
    assert question.completeness_status == "incomplete"
    assert question.formal_synthesis_eligible is False
    assert question.formal_synthesis_exclusions == ["canonical:missing_comparator_code"]
    assert result["incomplete_questions"] == 1
    assert result["formal_synthesis_eligible_questions"] == 0
