import json
from living_evidence.tools.schema.cli import main
from living_evidence.tools.schema.models import Study, Claim, Facet, Finding, VenueType
from living_evidence.tools.schema.mdio import write_node
from living_evidence.tools.state.ledger import new_state
from living_evidence.tools.state.io import save_state, load_state


def _seed(store):
    (store / "studies").mkdir(parents=True)
    (store / "claims").mkdir(parents=True)
    write_node(Study(study_id="s_1", venue_type=VenueType.peer_reviewed_journal, title="T",
                     body="A", study_type="primary"), store / "studies" / "s_1.json")
    write_node(Claim(claim_id="c_1", study_id="s_1", frame="PICO",
                     intervention=Facet(label="glp1"), outcome=Facet(label="cancer"),
                     population=Facet(label="adults"),
                     finding=Finding(effect="HR", value=0.8, ci=[0.7, 0.95])),
               store / "claims" / "c_1.json")
    save_state(new_state(str(store), now="2026-06-18T00:00:00Z"), str(store))


def test_fidelity_cli_no_key_runs_judge_off(tmp_path, capsys):
    store = tmp_path / "s"
    _seed(store)
    (tmp_path / "config.json").write_text("{}")
    rc = main(["fidelity", "--store", str(store), "--config", str(tmp_path / "config.json")])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["judge"] == "off"
    assert out["studies"] == 1
    assert (store / "fidelity" / "map.json").exists()
    st = load_state(str(store))
    assert st.phases["fidelity"].status.value == "done"
