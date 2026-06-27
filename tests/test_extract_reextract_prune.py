"""Re-extraction must prune a study's superseded claim files.

claim_id is a content hash of the study's facet labels; when a re-run phrases a
label differently the hash drifts, a new claim file is written, and the old one
is orphaned. run_extract must delete the prior claim files for a study it
re-extracts, keeping only the current set (the study.claims list is the source
of truth). Otherwise claims accumulate across re-runs and the review UI / rollups
double-count.
"""
from pathlib import Path

from living_evidence.tools.pipeline.extract_run import run_extract
from living_evidence.tools.schema.mdio import read_node, write_node
from living_evidence.tools.schema.models import Study, VenueType


class _DriftExtractor:
    """Emits one claim whose outcome label differs from the pre-seeded stale
    claim, so the rebuilt claim_id will not match the old one."""

    def extract(self, text, scope, title, study_type=None):
        return [{
            "outcome": {"label": "colorectal cancer incidence", "quote": "CRC", "confidence": 0.9},
            "population": {"label": "T2D", "quote": "type 2 diabetes", "confidence": 0.9},
            "intervention": {"label": "GLP-1 RA", "quote": "GLP-1", "confidence": 0.9},
        }]


def test_reextract_prunes_orphaned_claims(tmp_path: Path):
    store = tmp_path
    (store / "studies").mkdir()
    (store / "claims").mkdir()
    (store / "fulltext").mkdir()

    s = Study(study_id="s_1", venue_type=VenueType.peer_reviewed_journal,
              study_type="primary", title="A study", body="text")
    write_node(s, store / "studies" / "s_1.json")
    (store / "fulltext" / "s_1.txt").write_text("colorectal cancer incidence in T2D.",
                                                encoding="utf-8")

    # Pre-seed two STALE claim files for s_1 from a prior run + a claim that
    # belongs to a DIFFERENT study (must NOT be pruned).
    stale = [store / "claims" / "c_oldaaa0001.json",
             store / "claims" / "c_oldaaa0002.json"]
    for cf in stale:
        cf.write_text('{"node_type":"claim","claim_id":"%s","study_id":"s_1",'
                      '"frame":"PICO","intervention":{"label":"x"},'
                      '"outcome":{"label":"y"},"population":{"label":"z"}}'
                      % cf.stem, encoding="utf-8")
    other = store / "claims" / "c_other999.json"
    other.write_text('{"node_type":"claim","claim_id":"c_other999","study_id":"s_2",'
                     '"frame":"PICO","intervention":{"label":"x"},'
                     '"outcome":{"label":"y"},"population":{"label":"z"}}',
                     encoding="utf-8")
    # Link the stale claims onto the study, as a prior extract would have.
    s2 = read_node(store / "studies" / "s_1.json")
    s2 = s2.model_copy(update={"claims": ["c_oldaaa0001", "c_oldaaa0002"]})
    write_node(s2, store / "studies" / "s_1.json")

    run_extract(store, _DriftExtractor())

    remaining = {p.stem for p in (store / "claims").glob("c_*.json")}
    # Stale s_1 claims pruned; the other study's claim untouched.
    assert "c_oldaaa0001" not in remaining
    assert "c_oldaaa0002" not in remaining
    assert "c_other999" in remaining
    # Exactly one fresh s_1 claim remains, and it is the one the study links to.
    out = read_node(store / "studies" / "s_1.json")
    assert len(out.claims) == 1
    assert out.claims[0] in remaining
    # No s_1 orphans: every on-disk s_1 claim is referenced by the study.
    s1_on_disk = {p.stem for p in (store / "claims").glob("c_*.json")
                  if read_node(p).study_id == "s_1"}
    assert s1_on_disk == set(out.claims)
