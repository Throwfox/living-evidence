import json
import pytest

from living_evidence.tools.state.ledger import new_state, set_protocol, Protocol, Picos
from living_evidence.tools.state.io import save_state, load_state, state_path, STATE_FILE

NOW = "2026-06-14T00:00:00+00:00"


def test_state_path_is_store_root():
    assert state_path("/tmp/store").name == STATE_FILE
    assert state_path("/tmp/store").parent.name == "store"


def test_save_then_load_round_trips(tmp_path):
    s = new_state(str(tmp_path), now=NOW, query="glp-1 cancer")
    set_protocol(s, Protocol(research_question="rq", picos=Picos(intervention="GLP-1 RA"),
                             scope_string="scope"), now=NOW)
    save_state(s, tmp_path)
    back = load_state(tmp_path)
    assert back.query == "glp-1 cancer"
    assert back.protocol.scope_string == "scope"
    assert back.phases["extract"].status.value == "blocked"


def test_save_creates_store_dir_if_missing(tmp_path):
    target = tmp_path / "newstore"
    s = new_state(str(target), now=NOW)
    save_state(s, target)
    assert (target / STATE_FILE).exists()


def test_save_is_atomic_no_tmp_left_behind(tmp_path):
    s = new_state(str(tmp_path), now=NOW)
    save_state(s, tmp_path)
    leftovers = list(tmp_path.glob("*.tmp"))
    assert leftovers == []


def test_load_missing_raises_filenotfound(tmp_path):
    with pytest.raises(FileNotFoundError):
        load_state(tmp_path)


def test_load_corrupt_raises(tmp_path):
    (tmp_path / STATE_FILE).write_text("{ not valid json")
    with pytest.raises(ValueError):
        load_state(tmp_path)


def test_load_schema_invalid_raises(tmp_path):
    (tmp_path / STATE_FILE).write_text("{}")   # valid JSON, missing required fields
    with pytest.raises(ValueError):
        load_state(tmp_path)
