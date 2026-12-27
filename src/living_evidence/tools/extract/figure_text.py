"""Where the readings of a paper's figure and table images are kept, and the text
they add to the paper.

The readings belong to one stored full-text file: they are used only while that
file's bytes are the ones the images were read for.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

HEADING = "## Figures and tables read from images"


def figures_dir(fulltext_path: Path) -> Path:
    """fulltext/figures/<study id>/ for a file under fulltext/versions/<study id>/
    (or for a study-named file directly under fulltext/)."""
    if fulltext_path.parent.parent.name == "versions":
        return fulltext_path.parent.parent.parent / "figures" / fulltext_path.parent.name
    return fulltext_path.parent / "figures" / fulltext_path.stem


def readings_path(fulltext_path: Path) -> Path:
    return figures_dir(fulltext_path) / f"{fulltext_path.name}.readings.json"


def load_readings(fulltext_path: Path, raw: bytes) -> dict | None:
    """The saved readings made from exactly these bytes, or None."""
    try:
        data = json.loads(readings_path(fulltext_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("source_sha256") != hashlib.sha256(raw).hexdigest():
        return None
    return data


def transcription_text(fulltext_path: Path, raw: bytes) -> str:
    """The text to add after the rendered paper, or "" when there is none."""
    data = load_readings(fulltext_path, raw)
    text = data.get("text") if data else None
    return text.strip() if isinstance(text, str) else ""
