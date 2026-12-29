"""`status` reports a step's results only when the store holds them."""
import json

from living_evidence.tools.schema.cli import main
from living_evidence.tools.schema.mdio import write_node
from living_evidence.tools.schema.models import Claim, Facet, Finding, Study, VenueType
from living_evidence.tools.state.io import load_state, save_state
from living_evidence.tools.state.ledger import PhaseState, PhaseStatus

OLD = {"fidelity": {"studies": 109, "supported": 7},
       "normalize": {"claims_coded": 27},
       "aggregate": {"questions": 1262, "provisional": 1257},
       "mismatch": {"pairs": 10}}


def _imported(tmp_path, capsys):
    """An extract-stage import: findings on disk, and a ledger that still lists
    later steps from a run on earlier findings (as glp-1-hao-dec26 does)."""
    store = tmp_path / "store"
    main(["init", str(store), "--query", "q"])
    for folder in ("studies", "claims"):
        (store / folder).mkdir()
    write_node(Study(study_id="s_1", venue_type=VenueType.peer_reviewed_journal,
                     study_type="primary", title="S1"), store / "studies" / "s_1.json")
    write_node(Claim(claim_id="c_1", study_id="s_1", frame="PICO", intervention=Facet(label="i"),
                     outcome=Facet(label="o"), population=Facet(label="p"),
                     finding=Finding(direction="increase")), store / "claims" / "c_1.json")
    state = load_state(store)
    state.phases["extract"] = PhaseState(status=PhaseStatus.done, counts={"claims": 1},
                                         last_run="2026-12-20")
    for name, counts in OLD.items():
        state.phases[name] = PhaseState(status=PhaseStatus.done, counts=counts,
                                        last_run="2026-10-27")
    state.phases["normalize"].status = PhaseStatus.blocked
    save_state(state, store)
    capsys.readouterr()
    return store


def _json(store, capsys):
    main(["status", "--store", str(store)])
    return json.loads(capsys.readouterr().out)


def _put(store, name, text="{}"):
    path = store / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def test_results_the_store_does_not_hold_are_not_reported(tmp_path, capsys):
    store = _imported(tmp_path, capsys)
    before = (store / "state.json").read_text()
    doc = _json(store, capsys)
    for name in OLD:
        assert doc["phases"][name] == {"status": "pending", "counts": {}, "last_run": None}
    assert doc["phases"]["extract"]["counts"] == {"claims": 1}
    assert doc["phases_without_results"] == list(OLD)
    assert (store / "state.json").read_text() == before       # reporting changes nothing


def test_the_text_status_says_what_it_left_out(tmp_path, capsys):
    store = _imported(tmp_path, capsys)
    main(["status", "--store", str(store), "--format", "text"])
    text = capsys.readouterr().out
    assert "  completeness-check (fidelity): pending\n" in text and "supported=7" not in text and "1262" not in text
    note = next(line for line in text.splitlines() if line.startswith("note:"))
    assert all(name in note for name in OLD) and "earlier run" in note


def test_results_on_disk_are_reported_with_their_counts(tmp_path, capsys):
    store = _imported(tmp_path, capsys)
    _put(store, "fidelity/map.json")
    _put(store, "mismatch/map.json")
    _put(store, "normalization-completion.json")
    _put(store, "canonical_question/q_1.json")
    doc = _json(store, capsys)
    for name, counts in OLD.items():
        assert doc["phases"][name]["counts"] == counts
    assert doc["phases"]["normalize"]["status"] == "blocked"
    assert doc["phases_without_results"] == []


def test_codes_on_disk_do_not_vouch_for_the_older_normalize_counts(tmp_path, capsys):
    store = _imported(tmp_path, capsys)
    _put(store, "standard_codes/c_1.json")
    _put(store, "synthesis/synthesis.json", json.dumps({"counts": {"questions": 3}}))
    phases = _json(store, capsys)["phases"]
    assert phases["normalize"]["status"] == "done"
    assert phases["normalize"]["counts"] == {"claims": 1}
    assert phases["aggregate"]["counts"] == {"questions": 3}


def test_a_code_run_is_not_reported_once_its_codes_are_gone(tmp_path, capsys):
    store = _imported(tmp_path, capsys)
    state = load_state(store)
    state.phases["normalize"] = PhaseState(
        status=PhaseStatus.done, last_run="x", counts={"claims": 1, "distinct_labels": 4})
    save_state(state, store)
    _put(store, "normalization-completion.json")       # an older normalize result only
    phase = _json(store, capsys)["phases"]["normalize"]
    assert "distinct_labels" not in phase["counts"]


def test_accepted_studies_on_disk_count_as_found(tmp_path, capsys):
    phases = _json(_imported(tmp_path, capsys), capsys)["phases"]
    assert phases["find"]["status"] == "done" and phases["find"]["counts"] == {"studies": 1}
    assert phases["gate"]["counts"] == {"accepted": 1}
    assert phases["judge"] == {"status": "done", "counts": {}, "last_run": None}


def test_after_a_protocol_change_the_reset_ledger_is_reported_as_it_is(tmp_path, capsys):
    store = _imported(tmp_path, capsys)
    state = load_state(store)
    state.protocol_changed_at = "2026-12-21"
    state.phases["fidelity"].status = PhaseStatus.pending
    save_state(state, store)
    _put(store, "fidelity/map.json")
    phases = _json(store, capsys)["phases"]
    assert phases["find"]["status"] == "pending" and phases["fidelity"]["status"] == "pending"


def test_a_step_that_never_ran_is_not_listed_as_left_out(tmp_path, capsys):
    store = tmp_path / "store"
    main(["init", str(store), "--query", "q"])
    capsys.readouterr()
    assert _json(store, capsys)["phases_without_results"] == []
