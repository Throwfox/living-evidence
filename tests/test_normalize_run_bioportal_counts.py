import json
from pathlib import Path
from living_evidence.tools.schema.models import Claim, Facet
from living_evidence.tools.schema.mdio import write_node
from living_evidence.tools.normalize.vocab import Vocab, VocabEntry
from living_evidence.tools.normalize.normalizer import FakeNormalizer
from living_evidence.tools.normalize.crosswalk import FakeCrosswalkClient
from living_evidence.agent.bioportal_normalizer import BioPortalFirstNormalizer
from living_evidence.tools.pipeline.normalize_run import run_normalize


def _seed_store(tmp_path):
    """A store with one claim (intervention only) + a vocab_root whose
    interventions entry carries an RXNORM crosswalk but a NON-matching label
    (so the synonym pre-filter misses and the BioPortal layer is exercised)."""
    store = tmp_path / "store"
    (store / "claims").mkdir(parents=True)
    write_node(Claim(claim_id="c_1", study_id="s_1", frame="PICO",
                     intervention=Facet(label="semaglutide"),
                     outcome=Facet(label="HbA1c"),
                     population=Facet(label="T2D")),
               store / "claims" / "c_1.json")
    vroot = tmp_path / "vocab"
    vroot.mkdir()
    v = Vocab("interventions", path=vroot / "interventions.json",
              entries={"sema": VocabEntry(code="sema", label="Semaglutide injection",
                                          crosswalk={"RXNORM": "1991302"}, status="validated")})
    v.save()
    return store, vroot


def test_run_normalize_surfaces_bioportal_counts(tmp_path):
    store, vroot = _seed_store(tmp_path)
    client = FakeCrosswalkClient(by_term={"semaglutide":
                                          {"RXNORM": "1991302", "ATC": "A10BJ06"}})
    nz = BioPortalFirstNormalizer(client, FakeNormalizer())
    result = run_normalize(store, nz, vocab_root=vroot)
    assert result["bioportal_grounded"] == 1
    assert result["crosswalk_backfilled"] == 1            # ATC filled onto the entry
    coded = json.loads((store / "claims" / "c_1.json").read_text(encoding="utf-8"))
    assert coded["intervention"]["code"] == "sema"


def test_llm_only_normalizer_omits_bioportal_counts(tmp_path):
    store, vroot = _seed_store(tmp_path)
    result = run_normalize(store, FakeNormalizer(), vocab_root=vroot)
    assert "bioportal_grounded" not in result
    assert "crosswalk_backfilled" not in result
