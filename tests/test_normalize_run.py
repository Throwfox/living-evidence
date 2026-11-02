import json
from pathlib import Path
from living_evidence.tools.pipeline.normalize_run import run_normalize
from living_evidence.tools.normalize.normalizer import FakeNormalizer
from living_evidence.tools.schema.mdio import read_node, write_node
from living_evidence.tools.schema.models import Claim, ClaimRelevance, Facet, Finding


def _store(tmp_path):
    (tmp_path / "claims").mkdir()
    vroot = tmp_path / "vocab"; vroot.mkdir()
    (vroot / "outcomes.json").write_text(
        '[{"code":"MACE","label":"MACE","synonyms":["major adverse cardiac events (MACE)"]}]',
        encoding="utf-8")
    for d in ("interventions", "populations", "comparators"):
        (vroot / f"{d}.json").write_text("[]", encoding="utf-8")
    return tmp_path, vroot


def _claim(cid, outcome, intervention="GLP-1 RA", population="T2D"):
    return Claim(claim_id=cid, study_id="s_1", frame="PICO",
                 intervention=Facet(label=intervention), outcome=Facet(label=outcome),
                 population=Facet(label=population), content_key="ck_"+cid,
                 finding=Finding(effect="HR", value=1.0, quote="HR 1.0"),
                 relevance=ClaimRelevance(disposition="protocol_specific", reason="in scope"))


def test_prefilter_sets_code_without_llm(tmp_path):
    store, vroot = _store(tmp_path)
    write_node(_claim("c_1", "major adverse cardiac events (MACE)"), store / "claims" / "c_1.json")
    # FakeNormalizer would return None; the synonym pre-filter must win first.
    res = run_normalize(store, FakeNormalizer(), vocab_root=vroot)
    c = read_node(store / "claims" / "c_1.json")
    assert c.outcome.code == "MACE"
    assert res["fields_coded"] >= 1


def test_llm_proposal_is_pooled_without_mutating_vocab(tmp_path):
    store, vroot = _store(tmp_path)
    write_node(_claim("c_2", "incident colorectal cancer"), store / "claims" / "c_2.json")
    fn = FakeNormalizer(by_label={"incident colorectal cancer": {
        "code": None, "confidence": 0.4,
        "proposed_new": {"code": "crc-incidence", "label": "Colorectal cancer incidence",
                         "synonyms": ["incident colorectal cancer"]}}})
    before = (vroot / "outcomes.json").read_bytes()
    result = run_normalize(store, fn, vocab_root=vroot)
    outcomes = json.loads((vroot / "outcomes.json").read_text(encoding="utf-8"))
    assert not any(e["code"] == "crc-incidence" for e in outcomes)
    assert (vroot / "outcomes.json").read_bytes() == before
    claim = read_node(store / "claims" / "c_2.json")
    assert claim.outcome.code == "crc-incidence"
    assert claim.proposal_refs["outcome"].startswith("p_")
    assert result["proposal_integrity"]["passed"] is True


def test_unreachable_leaves_uncoded_and_flags(tmp_path):
    store, vroot = _store(tmp_path)
    write_node(_claim("c_3", "weird outcome"), store / "claims" / "c_3.json")
    res = run_normalize(store, FakeNormalizer(raise_on={"weird outcome"}), vocab_root=vroot)
    c = read_node(store / "claims" / "c_3.json")
    assert c.outcome.code is None
    assert c.needs_review is True
    assert res["needs_review"] >= 1
    assert res["normalizer_unreachable"] == 1
    assert res["fields_attempted"] == 3
    assert res["by_dimension"]["outcomes"]["unreachable"] == 1
    assert res["by_dimension"]["comparators"]["missing"] == 1
    assert res["by_dimension"]["outcomes"]["denominator"] == 1
    terminal = ("vocab_matched", "normalizer_matched", "proposed",
                "explicit_unmapped", "unreachable", "invalid")
    assert res["fields_attempted"] == sum(
        sum(metrics[k] for k in terminal)
        for metrics in res["by_dimension"].values())


def test_placeholder_required_facet_is_reported_missing_not_attempted(tmp_path):
    store, vroot = _store(tmp_path)
    write_node(_claim("c_missing", "(unspecified)"),
               store / "claims" / "c_missing.json")
    res = run_normalize(store, FakeNormalizer(), vocab_root=vroot)
    assert res["by_dimension"]["outcomes"]["missing"] == 1
    assert res["by_dimension"]["outcomes"]["attempted"] == 0
    assert res["by_dimension"]["outcomes"]["source_denominator"] == 1
    assert res["by_dimension"]["data_sources"]["not_applicable"] == 1
    assert res["by_dimension"]["data_sources"]["missing"] == 0


def test_malformed_proposal_is_reported_invalid_instead_of_crashing(tmp_path):
    store, vroot = _store(tmp_path)
    write_node(_claim("c_invalid", "new outcome"),
               store / "claims" / "c_invalid.json")
    fn = FakeNormalizer(by_label={"new outcome": {
        "code": None, "proposed_new": {"code": "broken-without-label"}}})
    res = run_normalize(store, fn, vocab_root=vroot)
    assert res["by_dimension"]["outcomes"]["invalid"] == 1
    assert res["invalid"] >= 1


def test_nonobject_normalizer_output_is_reported_invalid(tmp_path):
    store, vroot = _store(tmp_path)
    write_node(_claim("c_nonobject", "new outcome"),
               store / "claims" / "c_nonobject.json")
    class BadNormalizer:
        def normalize(self, label, dimension, vocab):
            return ["not", "an", "object"]
    res = run_normalize(store, BadNormalizer(), vocab_root=vroot)
    assert res["by_dimension"]["outcomes"]["invalid"] == 1


def _seed_io_vocab(vroot):
    # Make GLP-1 RA + T2D resolve via the synonym pre-filter so the new tests
    # isolate the stale-reason behavior to the outcome facet.
    (vroot / "interventions.json").write_text(
        '[{"code":"glp1-ra","label":"GLP-1 RA","synonyms":["GLP-1 RA"]}]', encoding="utf-8")
    (vroot / "populations.json").write_text(
        '[{"code":"t2d","label":"T2D","synonyms":["T2D"]}]', encoding="utf-8")


def test_rerun_clears_stale_normalize_reason(tmp_path):
    # A claim flagged on a prior offline run (normalizer unreachable) that now
    # codes cleanly must drop the stale normalize reason and un-flag.
    store, vroot = _store(tmp_path)
    _seed_io_vocab(vroot)
    claim = _claim("c_4", "major adverse cardiac events (MACE)").model_copy(update={
        "needs_review": True,
        "review_reasons": ["normalize: outcome uncoded (normalizer unreachable)"]})
    write_node(claim, store / "claims" / "c_4.json")
    run_normalize(store, FakeNormalizer(), vocab_root=vroot)
    c = read_node(store / "claims" / "c_4.json")
    assert c.outcome.code == "MACE"
    assert c.needs_review is False
    assert c.review_reasons == []


def test_unreachable_keeps_prior_code_without_flag(tmp_path):
    # Fail-open: if the normalizer errors on a facet that a prior run already
    # coded, keep the code and do NOT flag it "uncoded".
    store, vroot = _store(tmp_path)
    _seed_io_vocab(vroot)
    (vroot / "outcomes.json").write_text(
        '[{"code":"prior-out","label":"Prior outcome","synonyms":[],"status":"validated"}]',
        encoding="utf-8")
    claim = _claim("c_6", "weird label not in vocab").model_copy(update={
        "outcome": Facet(label="weird label not in vocab", code="prior-out")})
    write_node(claim, store / "claims" / "c_6.json")
    # raise_on the outcome label -> normalizer unreachable for that facet.
    run_normalize(store, FakeNormalizer(raise_on={"weird label not in vocab"}),
                  vocab_root=vroot)
    c = read_node(store / "claims" / "c_6.json")
    assert c.outcome.code == "prior-out"
    assert not any("unreachable" in r for r in c.review_reasons)


def test_rerun_preserves_extract_reasons(tmp_path):
    # Normalize owns only its own reasons; extract/verify reasons survive a re-run.
    store, vroot = _store(tmp_path)
    _seed_io_vocab(vroot)
    claim = _claim("c_5", "major adverse cardiac events (MACE)").model_copy(update={
        "needs_review": True,
        "review_reasons": ["finding.ci", "normalize: outcome uncoded (normalizer unreachable)"]})
    write_node(claim, store / "claims" / "c_5.json")
    run_normalize(store, FakeNormalizer(), vocab_root=vroot)
    c = read_node(store / "claims" / "c_5.json")
    assert c.outcome.code == "MACE"
    assert c.needs_review is True
    assert c.review_reasons == ["finding.ci"]


def test_saved_human_mapping_reused_only_for_same_claim_and_expression(tmp_path):
    store,vroot=_store(tmp_path)
    path=store/'claims/c_human.json'
    write_node(_claim('c_human','study-specific outcome wording'),path)
    audit=store/'_audit';audit.mkdir(exist_ok=True)
    (audit/'terminology.json').write_text(json.dumps({'decisions':{'c_human:outcome':{
        'status':'changed','content_key':'ck_c_human','expression':'study-specific outcome wording',
        'code':'MACE','dimension':'outcomes'}}}))
    run_normalize(store,FakeNormalizer(raise_on={'study-specific outcome wording'}),vocab_root=vroot)
    assert read_node(path).outcome.code=='MACE'
    claim=read_node(path)
    write_node(claim.model_copy(update={'outcome':Facet(label='different meaning')}),path)
    run_normalize(store,FakeNormalizer(),vocab_root=vroot)
    assert read_node(path).outcome.code is None


def test_uncertain_human_mapping_remains_readiness_task(tmp_path):
    store,vroot=_store(tmp_path);path=store/'claims/c_unsure.json'
    write_node(_claim('c_unsure','MACE'),path)
    audit=store/'_audit';audit.mkdir(exist_ok=True)
    (audit/'terminology.json').write_text(json.dumps({'decisions':{'c_unsure:outcome':{
        'status':'uncertain','content_key':'ck_c_unsure','expression':'MACE','code':'MACE'}}}))
    run_normalize(store,FakeNormalizer(),vocab_root=vroot)
    report=json.loads((store/'normalization-completion.json').read_text())
    assert 'outcome' in report['synthesis_readiness']['failures'][0]['semantic_review_required_fields']
