"""Atomic read/write for the store's state.json."""
from __future__ import annotations

import os
import threading
from pathlib import Path

from living_evidence.tools.state.ledger import ProjectState

STATE_FILE = "state.json"
# Held for a whole read, change and write by what may do that from several threads.
state_lock = threading.RLock()


def state_path(store_dir: str | Path) -> Path:
    return Path(store_dir) / STATE_FILE


def save_state(state: ProjectState, store_dir: str | Path) -> None:
    """Write state.json atomically (temp file + os.replace). Cleans up the
    temp file if the write fails partway."""
    path = state_path(store_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with state_lock:
        try:
            tmp.write_text(state.model_dump_json(indent=2), encoding="utf-8")
            os.replace(tmp, path)  # atomic on POSIX
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise


def load_state(store_dir: str | Path) -> ProjectState:
    """Load + validate state.json. Raises FileNotFoundError if absent,
    ValueError (pydantic ValidationError / JSON error) if corrupt."""
    path = state_path(store_dir)
    return ProjectState.model_validate_json(path.read_text(encoding="utf-8"))
