from living_evidence.tools.schema.models import Claim, Facet, Finding, RWEMethods
from living_evidence.tools.schema.mdio import write_node, read_node
from living_evidence.tools.normalize.normalizer import FakeNormalizer
from living_evidence.tools.normalize.vocab import Vocab, VocabEntry
from living_evidence.tools.pipeline.normalize_run import run_normalize


def _vocab_root(tmp_path):
    """Minimal vocab root: facet dims empty, data_sources/confounders seeded."""
    root = tmp_path / "vocab"
    root.mkdir()
    for dim in ("populations", "interventions", "comparators", "outcomes"):
        (root / f"{dim}.json").write_text("[]", encoding="utf-8")
    ds = Vocab("data_sources", root / "data_sources.json",
               {"trinetx": VocabEntry(code="trinetx", label="TriNetX",
                                      synonyms=["trinetx network"], status="validated")})
    ds.save()
    cf = Vocab("confounders", root / "confounders.json",
               {"age": VocabEntry(code="age", label="age", status="validated")})
    cf.save()
    return root


def _claim(tmp_path, **rwe_kw):
    (tmp_path / "claims").mkdir(exist_ok=True)
    c = Claim(claim_id="c_1", study_id="s_1", frame="PICO",
              intervention=Facet(label="glp1"), outcome=Facet(label="cancer"),
              population=Facet(label="adults"),
              finding=Finding(effect="HR"),
              rwe=RWEMethods(**rwe_kw) if rwe_kw else None)
    write_node(c, tmp_path / "claims" / "c_1.json")
    return c


def test_list_coding_maps_data_source_and_confounders(tmp_path):
    root = _vocab_root(tmp_path)
    _claim(tmp_path, data_source_name="trinetx network", confounders=["age", "novel-confounder"])
    # facets: empty vocab -> normalizer proposes provisional; data_source 'trinetx
    # network' matches synonym; 'age' matches; 'novel-confounder' proposed.
    nz = FakeNormalizer(default={"code": None, "confidence": 0.0,
                                 "proposed_new": {"code": "x", "label": "x"}})
    res = run_normalize(tmp_path, nz, vocab_root=root)
    c = read_node(tmp_path / "claims" / "c_1.json")
    assert c.codes["rwe.data_source_name"] == "trinetx"          # synonym match
    assert c.codes["rwe.confounders/age"] == "age"               # exact match
    assert "rwe.confounders/novel-confounder" in c.codes         # proposed provisional
    assert res["codes_assigned"] >= 3


def test_proposed_facet_code_is_provisional(tmp_path):
    # a freshly-proposed (provisional) facet code must NOT mark the claim validated
    root = _vocab_root(tmp_path)
    (tmp_path / "claims").mkdir(exist_ok=True)
    c = Claim(claim_id="c_3", study_id="s_1", frame="PICO",
              intervention=Facet(label="some-new-drug"), outcome=Facet(label="o"),
              population=Facet(label="p"))
    write_node(c, tmp_path / "claims" / "c_3.json")
    nz = FakeNormalizer(default={"code": None, "confidence": 0.0,
                                 "proposed_new": {"code": "some-new-drug", "label": "x"}})
    run_normalize(tmp_path, nz, vocab_root=root)
    out = read_node(tmp_path / "claims" / "c_3.json")
    assert out.intervention.code == "some-new-drug"
    assert out.code_status == "provisional"


def test_validate_only_flags_bad_effect(tmp_path):
    root = _vocab_root(tmp_path)
    (tmp_path / "claims").mkdir(exist_ok=True)
    c = Claim(claim_id="c_2", study_id="s_1", frame="PICO",
              intervention=Facet(label="i"), outcome=Facet(label="o"),
              population=Facet(label="p"), finding=Finding(effect="bogus-measure"))
    write_node(c, tmp_path / "claims" / "c_2.json")
    nz = FakeNormalizer(default={"code": None, "confidence": 0.0, "proposed_new": None})
    res = run_normalize(tmp_path, nz, vocab_root=root)
    out = read_node(tmp_path / "claims" / "c_2.json")
    assert out.needs_review is True
    assert any("Finding.effect" in r for r in out.review_reasons)
    assert res["controlled_flagged"] == 1
