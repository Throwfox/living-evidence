"""Small projects for the dashboard's tests, grouped by question for real."""
import json

from living_evidence.tools.schema.mdio import read_node, write_node
from living_evidence.tools.schema.models import CountSet, EstimateAttributes, EvidenceSpan
from living_evidence.tools.synthesis.codes import read_codes, write_codes
from living_evidence.tools.synthesis.labels import EstimateLabel, inputs_sha256, label_inputs, write_label
from living_evidence.tools.synthesis.profile import load_profile
from living_evidence.tools.synthesis.synthesize import run_synthesis
from tests.test_synthesis_run import GLP1, SEMA, SOURCE, VOCAB, _Store

BREAST, ADRENAL, MEDULLARY, OBESITY = 306, 304, 303, 321
AUTHORS = ("Zeta", "Beta", "Gamma", "Alpha", "Øster", "Eta", "Theta", "Iota", "Kappa", "Lambda", "Mu", "Nu")


def _finish(s):
    run_synthesis(s.root, load_profile(), VOCAB)
    return s.root


def _named(s, n):
    """Studies s_1 … s_n with an abstract, a year and a first author."""
    for i in range(1, n + 1):
        s.study(f"s_{i}")
        path = s.root / "studies" / f"s_{i}.json"
        write_node(read_node(path).model_copy(update={
            "year": 2020 + i, "study_design": "cohort", "identifiers": {"pmid": str(1000 + i), "doi": f"10.1/x{i}"}}), path)
    (s.root / "first-authors.json").write_text(json.dumps({"source": "PubMed", "authors": {
        str(1001 + i): AUTHORS[i] for i in range(n)}}), encoding="utf-8")


def _change(s, claim_id, **changes):
    path = s.root / "claims" / f"{claim_id}.json"
    write_node(read_node(path).model_copy(update=changes), path)


def questions_store(tmp_path):
    """Thyroid cancer vs DPP-4 inhibitors from four studies: three hazard ratios (one of them
    for semaglutide only, one without an interval) and an odds ratio, with a sensitivity and a
    subgroup analysis; breast cancer from two studies with risk differences only; adrenal
    cancer from two studies with different kinds of ratio; and one study of tirzepatide."""
    s = _Store(tmp_path / "store")
    _named(s, 6)
    s.finding("c_main", "s_1", value=0.80, ci=(0.60, 0.95), label={})
    s.finding("c_sens", "s_1", value=0.70, ci=(0.50, 0.90), label={"analysis_type": "sensitivity"})
    s.finding("c_women", "s_1", value=0.66, ci=(0.40, 1.10))
    s.finding("c_two", "s_2", value=1.20, ci=None, source="Danish registers", label={"analysis_type": "unclear", "adjustment": "unadjusted"})
    s.finding("c_sema", "s_3", intervention=(SEMA, "semaglutide"), value=12.0, ci=(0.05, 30.0), label={})
    s.finding("c_or", "s_4", effect="OR", value=0.50, ci=(0.30, 0.80), source="Clalit", label={})
    for n in (5, 6):
        s.finding(f"c_rd{n}", f"s_{n}", effect="RD", value=-0.4, ci=(-0.6, -0.1), label={}, outcome=(BREAST,), outcome_label="breast cancer")
    s.finding("c_ad1", "s_5", value=0.9, ci=(0.5, 1.5), label={}, outcome=(ADRENAL,), outcome_label="adrenal cancer")
    s.finding("c_ad2", "s_6", effect="OR", value=1.1, ci=(0.8, 1.4), label={}, outcome=(ADRENAL,), outcome_label="adrenal cancer")
    s.finding("c_tir", "s_6", intervention=(203, "tirzepatide"), value=0.75, ci=(0.5, 1.1), label={})
    # The paper's name for an analysis is read by the class made for it, so it comes first.
    _change(s, "c_women", estimate_attributes=EstimateAttributes(analysis_id="Women only", analysis_population="Women"))
    claim = read_node(s.root / "claims" / "c_women.json")
    write_label(s.root, EstimateLabel(
        claim_id="c_women", study_id="s_1", source=SOURCE, inputs_sha256=inputs_sha256(label_inputs(claim)),
        analysis_type="subgroup", adjustment="fully_adjusted", population_scope="subgroup", orientation="as_listed"))
    _change(s, "c_main", review_keys={"estimate": "rkv_c_main"}, evidence=[EvidenceSpan(
        field="finding", section="## Table 2. Hazard ratios", chunk_id="ch_0123456789", document_sha256="d",
        quote="In the whole cohort of adults who started one of the two drugs, thyroid cancer was seen less often with GLP-1 "
              "receptor agonists than with DPP-4 inhibitors (HR 0.80, 95% CI 0.60 to 0.95) after full adjustment for age and sex.")])
    path = s.root / "claims" / "c_main.json"
    claim = read_node(path)
    write_node(claim.model_copy(update={"rwe": claim.rwe.model_copy(update={"counts": CountSet(n_exposed=1200, n_comparator=3400)})}), path)
    study = s.root / "studies" / "s_1.json"
    node = read_node(study)
    node.body = "We compared new users. Risk was lower (HR 0.80 vs. 1, 95% CI 0.60 to 0.95). More work is needed."
    write_node(node, study)
    return _finish(s)


def drugs_store(tmp_path):
    """Two studies of the class, two of semaglutide (one coded with its class as well), one
    each of tirzepatide, "semaglutide or tirzepatide" and the class with metformin; two
    studies in people with obesity whose ratios are of different kinds."""
    s = _Store(tmp_path / "drugs")
    arms = [([GLP1], "GLP-1 RA use"), ([GLP1], "GLP-1 RA users"), ([SEMA], "semaglutide"),
            ([GLP1, SEMA], "Semaglutide (GLP-1 receptor agonist)"), ([203], "tirzepatide"),
            ([SEMA, 203], "semaglutide or tirzepatide"), ([GLP1, 205], "GLP-1 RA with metformin"),
            ([GLP1], "GLP-1 RA, obesity"), ([GLP1], "GLP-1 RA in obesity")]
    _named(s, len(arms))
    for n, (ids, label) in enumerate(arms):
        s.finding(f"c_{n}", f"s_{n + 1}", intervention=(ids[0], label), label={}, effect="OR" if n == 8 else "HR")
        codes = read_codes(s.root, f"c_{n}").model_copy(deep=True)
        codes.intervention.concept_ids = ids
        if n in (2, 3):
            codes.intervention.concept_type = "drug"
        if n > 6:
            codes.population.concept_ids = [OBESITY]
        write_codes(s.root, codes)
    return _finish(s)


def several_store(tmp_path, *, tirzepatide=True):
    """Questions with two studies each: the class; the class with metformin, which the index page
    lists only on request; and tirzepatide alone, which is under its own drug. One more question
    has a single study."""
    s = _Store(tmp_path / "several")
    arms = [([GLP1], "GLP-1 RA use")] * 2 + [([GLP1, 205], "GLP-1 RA with metformin")] * 2 + (
        [([203], "tirzepatide")] * 2 if tirzepatide else [])
    _named(s, len(arms))
    for n, (ids, label) in enumerate(arms):
        s.finding(f"c_{n}", f"s_{n + 1}", intervention=(ids[0], label), label={})
        codes = read_codes(s.root, f"c_{n}").model_copy(deep=True)
        codes.intervention.concept_ids = ids
        write_codes(s.root, codes)
    s.finding("c_one", "s_1", outcome=(ADRENAL,), outcome_label="adrenal cancer", label={})
    return _finish(s)
