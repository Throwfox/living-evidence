from living_evidence.tools.extract.claims import build_synthesis


def test_build_synthesis_pulls_first_nonempty_synthesis_dict():
    drafts = [
        {"outcome": {"label": "o"}},  # no synthesis key
        {"outcome": {"label": "o2"},
         "synthesis": {"n_studies": 12, "n_participants": 340000,
                       "databases": ["MEDLINE", "Embase"], "model": "random_effects",
                       "heterogeneity_i2": 43.0, "registration_id": "CRD42024000001"}},
    ]
    syn = build_synthesis(drafts)
    assert syn.n_studies == 12
    assert syn.databases == ["MEDLINE", "Embase"]
    assert syn.heterogeneity_i2 == 43.0


def test_build_synthesis_none_when_absent():
    assert build_synthesis([{"outcome": {"label": "o"}}]) is None
    assert build_synthesis([]) is None


from pathlib import Path

from living_evidence.tools.pipeline.extract_run import run_extract
from living_evidence.tools.schema.mdio import read_node, write_node
from living_evidence.tools.schema.models import Study, VenueType


class _SynthExtractor:
    def extract(self, text, scope, title, study_type=None):
        return [{
            "outcome": {"label": "CRC", "quote": "colorectal cancer", "confidence": 0.9},
            "population": {"label": "T2D", "quote": "type 2 diabetes", "confidence": 0.9},
            "intervention": {"label": "GLP-1 RA", "quote": "GLP-1", "confidence": 0.9},
            "synthesis": {"n_studies": 9, "databases": ["MEDLINE"], "model": "random_effects"},
        }]


def test_run_extract_attaches_study_synthesis(tmp_path: Path):
    store = tmp_path
    (store / "studies").mkdir()
    (store / "fulltext").mkdir()
    s = Study(study_id="s_1", venue_type=VenueType.peer_reviewed_journal,
              study_type="synthesis", title="A meta-analysis", body="full text body")
    write_node(s, store / "studies" / "s_1.json")
    (store / "fulltext" / "s_1.txt").write_text("Pooled HR ... MEDLINE ... 9 studies.",
                                                encoding="utf-8")
    run_extract(store, _SynthExtractor())
    out = read_node(store / "studies" / "s_1.json")
    assert out.synthesis is not None
    assert out.synthesis.n_studies == 9
    assert out.synthesis.databases == ["MEDLINE"]
