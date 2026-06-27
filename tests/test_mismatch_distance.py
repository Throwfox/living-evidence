from living_evidence.tools.mismatch.compute import (
    _adjacency, _hops, facet_distance, khoury_tier, khoury_distance, _KHOURY,
)
from living_evidence.tools.normalize.vocab import Vocab


def _vocab(tmp_path):
    (tmp_path / "interventions.json").write_text(
        '[{"code":"glp1-ra","label":"GLP-1 RA","narrower":["tirzepatide","semaglutide"]},'
        '{"code":"tirzepatide","label":"Tirzepatide","broader":["glp1-ra"]},'
        '{"code":"semaglutide","label":"Semaglutide","broader":["glp1-ra"]},'
        '{"code":"metformin","label":"Metformin"}]', encoding="utf-8")
    return Vocab.load("interventions", root=tmp_path)


def test_hops_and_distance(tmp_path):
    adj = _adjacency(_vocab(tmp_path))
    assert _hops("glp1-ra", "glp1-ra", adj) == 0
    assert _hops("tirzepatide", "glp1-ra", adj) == 1          # child->parent
    assert _hops("tirzepatide", "semaglutide", adj) == 2      # siblings via glp1-ra
    assert _hops("tirzepatide", "metformin", adj) is None     # unrelated
    assert facet_distance("glp1-ra", "glp1-ra", adj) == (0.0, None)
    assert facet_distance("tirzepatide", "glp1-ra", adj) == (0.25, None)
    assert facet_distance("tirzepatide", "semaglutide", adj) == (0.5, None)
    assert facet_distance("tirzepatide", "metformin", adj) == (1.0, None)
    d, flag = facet_distance(None, "glp1-ra", adj)
    assert d is None and flag == "unknown"


def test_khoury(tmp_path):
    assert khoury_tier("interventional") == 2
    assert khoury_tier("observational") == 3
    assert khoury_tier(None) == 3
    assert khoury_distance(2, 3) == 0.25
    assert khoury_distance(3, 3) == 0.0
