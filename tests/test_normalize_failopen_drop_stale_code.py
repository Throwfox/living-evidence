import json
from living_evidence.tools.pipeline.normalize_run import run_normalize
from living_evidence.tools.normalize.normalizer import FakeNormalizer
from living_evidence.tools.schema.mdio import read_node, write_node
from living_evidence.tools.schema.models import Claim, Facet


def test_unreachable_drops_code_absent_from_vocab(tmp_path):
    (tmp_path / "claims").mkdir()
    vroot = tmp_path / "vocab"; vroot.mkdir()
    # vocab does NOT contain 'gone-code'
    (vroot / "outcomes.json").write_text("[]", encoding="utf-8")
    for d in ("interventions", "populations", "comparators"):
        (vroot / f"{d}.json").write_text("[]", encoding="utf-8")
    claim = Claim(claim_id="c_1", study_id="s_1", frame="PICO",
                  intervention=Facet(label="i"), population=Facet(label="p"),
                  outcome=Facet(label="weird label", code="gone-code"), content_key="ck_1")
    write_node(claim, tmp_path / "claims" / "c_1.json")
    # normalizer unreachable on every label -> fail-open path
    run_normalize(tmp_path, FakeNormalizer(raise_on={"weird label", "i", "p"}), vocab_root=vroot)
    c = read_node(tmp_path / "claims" / "c_1.json")
    assert c.outcome.code is None                               # stale code dropped
    assert c.needs_review is True
    assert any("uncoded" in r for r in c.review_reasons)
