import json
from pathlib import Path
from living_evidence.tools.claims.role import parse_roles
from living_evidence.tools.review.queue import build_queue
from living_evidence.tools.schema.mdio import write_node
from living_evidence.tools.schema.models import (
    Claim, ClaimContentAssessment, ClaimRelevance, Facet, Finding, RWEMethods,
    Study, Verification, VenueType,
)


def _store(tmp_path):
    (tmp_path / "claims").mkdir()
    (tmp_path / "studies").mkdir()
    return tmp_path


def _study(sid, title, pmid):
    return Study(study_id=sid, title=title, identifiers={"pmid": pmid},
                 venue_type=VenueType.peer_reviewed_journal)


def _claim(cid, sid, *, ck, reasons, status=None, needs_review=True):
    ec = Verification(status=status, note=f"note-{status}") if status else None
    return Claim(claim_id=cid, study_id=sid, frame="PICO",
                 intervention=Facet(label="GLP-1 RA"), outcome=Facet(label=f"out-{cid}"),
                 population=Facet(label="pop"), content_key=ck,
                 finding=Finding(effect="HR", value=1.0, quote="HR 1.0"),
                 relevance=ClaimRelevance(disposition="protocol_specific", reason="in scope"),
                 content_assessment=ClaimContentAssessment(
                     evidence_type="quantitative", disposition="complete"),
                 needs_review=needs_review, review_reasons=reasons, extraction_check=ec)


def test_correctness_tier_first_mismatch_before_unsupported(tmp_path):
    store = _store(tmp_path)
    write_node(_study("s_1", "Study One", "111"), store / "studies" / "s_1.json")
    write_node(_claim("c_1", "s_1", ck="ck_uns", reasons=["finding"], status="unsupported"),
               store / "claims" / "c_1.json")
    write_node(_claim("c_2", "s_1", ck="ck_mis", reasons=["finding"], status="mismatch"),
               store / "claims" / "c_2.json")
    q = build_queue(store, "slugx")
    corr = q["tiers"][0]
    assert corr["tier"] == "correctness"
    assert [i["content_key"] for i in corr["items"]] == ["ck_mis", "ck_uns"]


def test_technical_failure_is_in_correctness_tier(tmp_path):
    store = _store(tmp_path)
    write_node(_study("s_1", "Study One", "111"), store / "studies" / "s_1.json")
    write_node(_claim("c_1", "s_1", ck="ck_tech", reasons=["technical"],
                      status="technical_failure"),
               store / "claims" / "c_1.json")
    q = build_queue(store, "slugx")
    assert [i["content_key"] for i in q["tiers"][0]["items"]] == ["ck_tech"]


def test_verifier_diagnostics_are_exposed_in_review_bundle(tmp_path):
    store = _store(tmp_path)
    write_node(_study("s_1", "Study One", "111"), store / "studies" / "s_1.json")
    claim = _claim("c_1", "s_1", ck="ck_tech", reasons=["technical"],
                   status="technical_failure")
    claim = claim.model_copy(update={"extraction_check": Verification(
        status="technical_failure", note="down", backend="openrouter",
        model="model-x", attempts=2, failure_type="network_error",
        call_trace=[{"attempt": 1, "outcome": "network_error"}],
    )})
    write_node(claim, store / "claims" / "c_1.json")
    check = build_queue(store, "slugx")["tiers"][0]["items"][0]["extraction_check"]
    assert check["backend"] == "openrouter" and check["model"] == "model-x"
    assert check["attempts"] == 2 and check["failure_type"] == "network_error"
    assert check["call_trace"][0]["outcome"] == "network_error"


def test_groups_by_study_shared_reasons_largest_first(tmp_path):
    store = _store(tmp_path)
    write_node(_study("s_big", "Big Study", "200"), store / "studies" / "s_big.json")
    write_node(_study("s_small", "Small Study", "201"), store / "studies" / "s_small.json")
    # s_big: 2 claims sharing 'finding','outcome'; s_small: 2 claims sharing only 'rwe'
    write_node(_claim("c_a", "s_big", ck="ck_a", reasons=["finding", "outcome", "frame"]),
               store / "claims" / "c_a.json")
    write_node(_claim("c_b", "s_big", ck="ck_b", reasons=["finding", "outcome", "rwe"]),
               store / "claims" / "c_b.json")
    write_node(_claim("c_c", "s_small", ck="ck_c", reasons=["rwe", "frame"]),
               store / "claims" / "c_c.json")
    write_node(_claim("c_d", "s_small", ck="ck_d", reasons=["rwe", "outcome"]),
               store / "claims" / "c_d.json")
    q = build_queue(store, "slugx")
    groups = q["tiers"][1]["groups"]
    assert [g["group_key"] for g in groups][:2] == ["study:s_big", "study:s_small"]
    big = next(g for g in groups if g["group_key"] == "study:s_big")
    assert big["shared_reasons"] == ["finding", "outcome"]
    assert big["study_title"] == "Big Study"


def test_skips_recorded_and_counts(tmp_path):
    store = _store(tmp_path)
    write_node(_study("s_1", "Study One", "111"), store / "studies" / "s_1.json")
    write_node(_claim("c_1", "s_1", ck="ck_done", reasons=["finding"]),
               store / "claims" / "c_1.json")
    write_node(_claim("c_2", "s_1", ck="ck_todo", reasons=["finding"]),
               store / "claims" / "c_2.json")
    write_node(_claim("c_3", "s_1", ck="ck_clean", reasons=[], needs_review=False),
               store / "claims" / "c_3.json")
    (store / "reviews").mkdir()
    (store / "reviews" / "slugx.json").write_text(
        json.dumps({"claims": {"ck_done": {"verdict": "approve"}}}), encoding="utf-8")
    q = build_queue(store, "slugx")
    assert q["counts"] == {"flagged": 2, "recorded": 1, "remaining": 1}
    keys = [i["content_key"] for g in q["tiers"][1]["groups"] for i in g["items"]]
    assert keys == ["ck_todo"]


def test_bundle_carries_evidence(tmp_path):
    store = _store(tmp_path)
    write_node(_study("s_1", "Study One", "111"), store / "studies" / "s_1.json")
    write_node(_claim("c_1", "s_1", ck="ck_1", reasons=["finding", "outcome"], status="mismatch"),
               store / "claims" / "c_1.json")
    q = build_queue(store, "slugx")
    b = q["tiers"][0]["items"][0]
    assert b["study_title"] == "Study One"
    assert b["links"] == [{"label": "PubMed", "url": "https://pubmed.ncbi.nlm.nih.gov/111/"}]
    assert b["extraction_check"] == {"status": "mismatch", "note": "note-mismatch"}
    assert b["review_reasons"] == ["finding", "outcome"]
    assert b["study_id"] == "s_1"


def test_singleton_study_lands_in_misc_last(tmp_path):
    store = _store(tmp_path)
    write_node(_study("s_big", "Big", "300"), store / "studies" / "s_big.json")
    write_node(_study("s_lone", "Lone", "301"), store / "studies" / "s_lone.json")
    write_node(_claim("c_a", "s_big", ck="ck_a", reasons=["finding"]),
               store / "claims" / "c_a.json")
    write_node(_claim("c_b", "s_big", ck="ck_b", reasons=["finding"]),
               store / "claims" / "c_b.json")
    write_node(_claim("c_lone", "s_lone", ck="ck_lone", reasons=["rwe"]),
               store / "claims" / "c_lone.json")
    q = build_queue(store, "slugx")
    groups = q["tiers"][1]["groups"]
    assert groups[-1]["group_key"] == "misc"
    assert [i["content_key"] for i in groups[-1]["items"]] == ["ck_lone"]


def _role_claim(cid, sid, *, ck, is_primary=None, olabel="out", subgroup=None):
    rwe = RWEMethods(subgroup_analyses=list(subgroup or [])) if subgroup else None
    return Claim(claim_id=cid, study_id=sid, frame="PICO",
                 intervention=Facet(label="GLP-1 RA"),
                 outcome=Facet(label=olabel, is_primary=is_primary),
                 population=Facet(label="pop"), content_key=ck,
                 needs_review=True, review_reasons=["finding"], rwe=rwe)


def test_roles_filter_drops_subgroup_from_queue(tmp_path):
    store = _store(tmp_path)
    write_node(_study("s_1", "Study One", "111"), store / "studies" / "s_1.json")
    write_node(_role_claim("c_p", "s_1", ck="ck_p", is_primary=True),
               store / "claims" / "c_p.json")
    write_node(_role_claim("c_s", "s_1", ck="ck_s", is_primary=False),
               store / "claims" / "c_s.json")
    write_node(_role_claim("c_g", "s_1", ck="ck_g", is_primary=False,
                           olabel="cancer in BMI 30-40 kg/m²", subgroup=["BMI 30-40 kg/m²"]),
               store / "claims" / "c_g.json")
    full = build_queue(store, "slugx")
    assert full["counts"]["flagged"] == 3
    focused = build_queue(store, "slugx", roles=parse_roles("main"))
    assert focused["counts"]["flagged"] == 2
    keys = [i["content_key"] for g in focused["tiers"][1]["groups"] for i in g["items"]]
    assert set(keys) == {"ck_p", "ck_s"}


def test_missing_study_file_failsoft(tmp_path):
    store = _store(tmp_path)
    # claim references a study with no studies/ file
    write_node(_claim("c_1", "s_ghost", ck="ck_1", reasons=["finding"], status="mismatch"),
               store / "claims" / "c_1.json")
    q = build_queue(store, "slugx")
    b = q["tiers"][0]["items"][0]
    assert b["study_title"] is None
    assert b["links"] == []
