from living_evidence.tools.schema.models import Trial, TrialRef, Study, VenueType, NODE_MODELS
from living_evidence.tools.schema.mdio import write_md, read_md
from living_evidence.tools.schema.validator import validate_file


def test_trial_round_trips(tmp_path):
    trials = tmp_path / "trials"
    trials.mkdir()
    t = Trial(trial_id="t_NCT04000001", nct="NCT04000001",
              title="Semaglutide in cancer patients", status="COMPLETED",
              start_year=2021, studies=["s_abc1234567"], result_pmids=["40000099"])
    path = trials / "t_NCT04000001.json"
    write_md(t, path)
    back = read_md(path)
    assert isinstance(back, Trial)
    assert back.nct == "NCT04000001"
    assert back.studies == ["s_abc1234567"]
    assert back.result_pmids == ["40000099"]
    assert validate_file(path) == []


def test_trial_node_registered():
    assert NODE_MODELS["trial"] is Trial


def test_study_carries_trial_refs():
    s = Study(study_id="s_x", venue_type=VenueType.preprint,
              trials=[TrialRef(nct="NCT04000001", relation="declared_by_pub")])
    assert s.trials[0].nct == "NCT04000001"
    assert s.trials[0].relation == "declared_by_pub"


def test_trial_wrong_id_prefix_flagged(tmp_path):
    trials = tmp_path / "trials"
    trials.mkdir()
    t = Trial(trial_id="x_NCT1", nct="NCT1")
    path = trials / "x_NCT1.json"
    write_md(t, path)
    assert any("id prefix" in e for e in validate_file(path))
