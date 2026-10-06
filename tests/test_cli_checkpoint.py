"""End-to-end tests for auto-versioned checkpointing wired through the CLI:
each stage command snapshots the store, `checkpoints` lists the manifest,
and `checkpoint-restore` rolls the live store back to a prior version."""
import json
from pathlib import Path

from living_evidence.tools.schema import cli
from living_evidence.tools.schema.mdio import write_node
from living_evidence.tools.schema.models import (
    CanonicalQuestion, QuestionKey, StudySystem, Claim, Facet, Finding, Study, VenueType,
)
from living_evidence.tools.state.ledger import new_state, set_protocol, Protocol, Picos
from living_evidence.tools.state.io import save_state
from living_evidence.tools.state.checkpoint import checkpoint_dir

NOW = "2026-07-15T00:00:00+00:00"


def _seed(store: Path):
    for d in ("studies", "claims", "canonical_question"):
        (store / d).mkdir(parents=True)
    write_node(Study(study_id="s_1", venue_type=VenueType.peer_reviewed_journal,
                     study_type="primary", title="S1"), store / "studies" / "s_1.json")
    write_node(Claim(claim_id="c_1", study_id="s_1", frame="PICO",
                     intervention=Facet(label="i"), outcome=Facet(label="o"),
                     population=Facet(label="p"),
                     finding=Finding(direction="increase")),
               store / "claims" / "c_1.json")
    for qid in ("q_a", "q_b"):
        write_node(CanonicalQuestion(question_id=qid,
            key=QuestionKey(population=None, intervention=None, comparator=None,
                            outcome=None, study_system=StudySystem("human")),
            label=qid, status="provisional", answered_by=["c_1"]),
            store / "canonical_question" / f"{qid}.json")
    save_state(new_state(str(store), now=NOW), store)


def test_mismatch_cli_creates_checkpoint_v1(tmp_path):
    store = tmp_path / "store"
    _seed(store)

    rc = cli.main(["mismatch", "--store", str(store), "--threshold", "0.25"])
    assert rc == 0

    assert checkpoint_dir(store, "mismatch", 1).is_dir()
    state = json.loads((store / "state.json").read_text(encoding="utf-8"))
    assert len(state["checkpoints"]) == 1
    cp = state["checkpoints"][0]
    assert cp["phase"] == "mismatch" and cp["version"] == 1
    assert cp["config"]["threshold"] == 0.25


def test_rerunning_same_phase_with_different_settings_increments_version(tmp_path):
    store = tmp_path / "store"
    _seed(store)

    cli.main(["mismatch", "--store", str(store), "--threshold", "0.25"])
    cli.main(["mismatch", "--store", str(store), "--threshold", "0.5"])

    state = json.loads((store / "state.json").read_text(encoding="utf-8"))
    versions = {c["version"]: c["config"]["threshold"] for c in state["checkpoints"]}
    assert versions == {1: 0.25, 2: 0.5}
    assert checkpoint_dir(store, "mismatch", 1).is_dir()
    assert checkpoint_dir(store, "mismatch", 2).is_dir()


def test_checkpoints_command_filters_by_phase(tmp_path, capsys):
    store = tmp_path / "store"
    _seed(store)
    cli.main(["mismatch", "--store", str(store), "--threshold", "0.25"])
    cli.main(["canonicalize", "--store", str(store), "--allow-incomplete",
              "--override-reason", "unit test fixture"])
    capsys.readouterr()

    rc = cli.main(["checkpoints", "--store", str(store), "--phase", "mismatch"])
    assert rc == 0
    out = json.loads(capsys.readouterr().out.strip())
    assert len(out) == 1 and out[0]["phase"] == "mismatch"

    rc = cli.main(["checkpoints", "--store", str(store), "--phase", "mismatch", "--format", "text"])
    assert rc == 0
    text = capsys.readouterr().out
    assert "mismatch v1" in text
    assert "canonicalize" not in text


def test_canonicalize_cli_blocks_without_normalization_completion(tmp_path, capsys):
    store = tmp_path / "store"
    _seed(store)
    rc = cli.main(["canonicalize", "--store", str(store)])
    assert rc == 2
    result = json.loads(capsys.readouterr().out.strip())
    assert result["stage"] == "normalization_completion_gate"
    assert "rerun Normalize" in result["error"]


def test_checkpoint_restore_rolls_back_store_and_creates_safety_net(tmp_path, capsys):
    store = tmp_path / "store"
    _seed(store)
    cli.main(["mismatch", "--store", str(store), "--threshold", "0.25"])
    cli.main(["mismatch", "--store", str(store), "--threshold", "0.5"])
    capsys.readouterr()

    rc = cli.main(["checkpoint-restore", "--store", str(store), "--phase", "mismatch", "--version", "1"])
    assert rc == 0
    result = json.loads(capsys.readouterr().out.strip())
    assert result["restored"] == {"phase": "mismatch", "version": 1}
    assert result["safety_checkpoint"]["version"] == 3

    live_map = json.loads((store / "mismatch" / "map.json").read_text(encoding="utf-8"))
    assert live_map["threshold"] == 0.25
    assert checkpoint_dir(store, "mismatch", 3).is_dir()


def test_checkpoint_restore_missing_version_errors(tmp_path, capsys):
    store = tmp_path / "store"
    _seed(store)
    cli.main(["mismatch", "--store", str(store), "--threshold", "0.25"])
    capsys.readouterr()

    rc = cli.main(["checkpoint-restore", "--store", str(store), "--phase", "mismatch", "--version", "9"])
    assert rc == 1
    out = json.loads(capsys.readouterr().out.strip())
    assert "error" in out


def test_checkpoint_restore_warns_on_stale_protocol(tmp_path, capsys):
    store = tmp_path / "store"
    _seed(store)
    state = new_state(str(store), now=NOW)
    protocol = Protocol(research_question="rq", picos=Picos(intervention="GLP-1 RA"),
                        scope_string="scope v1")
    set_protocol(state, protocol, now=NOW)
    save_state(state, store)

    cli.main(["mismatch", "--store", str(store), "--threshold", "0.25"])  # checkpoint v1, protocol v1

    from living_evidence.tools.state.io import load_state
    st = load_state(store)
    set_protocol(st, Protocol(research_question="rq2", picos=Picos(intervention="GLP-1 RA"),
                              scope_string="scope v2"), now=NOW)
    save_state(st, store)
    capsys.readouterr()

    rc = cli.main(["checkpoint-restore", "--store", str(store), "--phase", "mismatch", "--version", "1"])
    assert rc == 0
    result = json.loads(capsys.readouterr().out.strip())
    assert "warning" in result and "protocol" in result["warning"]
