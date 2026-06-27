from living_evidence.tools.extract.claims import build_claims, build_transparency


def test_build_claims_maps_rct_and_is_primary():
    drafts = [{
        "frame": "PICO",
        "outcome": {"label": "hba1c", "is_primary": True},
        "population": {"label": "t2d"},
        "intervention": {"label": "tirzepatide"},
        "rct": {"registration_id": "NCT01", "randomization_method": "computer",
                "blinding": ["participants"], "analysis_set": "ITT",
                "arms": [{"label": "tirzepatide", "n_randomized": 100, "n_analyzed": 95}],
                "harms": ["nausea"]},
    }]
    claims = build_claims("s_1", drafts, study_type="rct")
    c = claims[0]
    assert c.rct.registration_id == "NCT01"
    assert c.rct.arms[0].n_analyzed == 95
    assert c.outcome.is_primary is True


def test_rct_absent_is_none():
    drafts = [{"outcome": {"label": "o"}, "population": {"label": "p"},
               "intervention": {"label": "i"}}]
    assert build_claims("s_1", drafts)[0].rct is None


def test_build_transparency_from_first_carrier():
    drafts = [{"outcome": {"label": "o"}},
              {"transparency": {"funding": "NIH", "conflicts": "none"}}]
    t = build_transparency(drafts)
    assert t.funding == "NIH"
    assert build_transparency([{"outcome": {"label": "o"}}]) is None


def test_extract_run_writes_transparency(tmp_path):
    from living_evidence.tools.schema.models import Study, VenueType
    from living_evidence.tools.schema.mdio import write_node, read_node
    from living_evidence.tools.extract.extractor import FakeExtractor
    from living_evidence.tools.pipeline.extract_run import run_extract
    (tmp_path / "studies").mkdir()
    (tmp_path / "fulltext").mkdir()
    s = Study(study_id="s_1", venue_type=VenueType.peer_reviewed_journal, title="T",
              study_type="rct", identifiers={"pmid": "1"})
    write_node(s, tmp_path / "studies" / "s_1.json")
    (tmp_path / "fulltext" / "s_1.txt").write_text("paper text", encoding="utf-8")
    drafts = [{"outcome": {"label": "o"}, "population": {"label": "p"},
               "intervention": {"label": "i"},
               "transparency": {"funding": "NIH"}}]
    run_extract(tmp_path, FakeExtractor(drafts), verifier=None, sleep=lambda *a: None)
    again = read_node(tmp_path / "studies" / "s_1.json")
    assert again.transparency.funding == "NIH"
