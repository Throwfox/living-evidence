"""Remove ontology identifiers that were checked and found to name something else.

The input is a check file: one row per identifier in the vocabulary, with the
name the source vocabulary gives that identifier and a verdict. Rows whose
verdict is ``clear`` are removed; nothing is replaced.

Releases are immutable, so a correction is published as a new release. The
manifest that activates it lists every identifier removed and the release it
replaced. The older copies beside the manifest, which are read only when there
is no manifest, lose the same identifiers, so no copy still carries them.
"""
from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path
from typing import Any

from living_evidence.tools.audit import utc_now
from living_evidence.tools.normalize.governance import (
    DIMENSIONS, _atomic_json, vocabulary_identity,
)
from living_evidence.tools.normalize.vocab import MANIFEST_FILE, VOCAB_ROOT, Vocab

_ROW_KEYS = ("dimension", "code", "system", "id", "id_names")


def _removals(package: dict[str, Any]) -> list[dict[str, str]]:
    rows = package.get("rows")
    if not isinstance(rows, list):
        raise ValueError("the check file has no rows")
    removals = [{key: str(row.get(key) or "") for key in _ROW_KEYS}
                for row in rows if isinstance(row, dict) and row.get("verdict") == "clear"]
    return sorted(removals, key=lambda row: (row["dimension"], row["code"], row["system"]))


def _read_older_copy(path: Path) -> list[dict[str, Any]] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, list) else None


def _clear_older_copies(root: Path, removals: list[dict[str, str]], *, write: bool) -> int:
    """Take the same identifiers out of the dimension files beside the manifest."""
    cleared = 0
    for dimension in DIMENSIONS:
        wanted = [row for row in removals if row["dimension"] == dimension]
        path = root / f"{dimension}.json"
        data = _read_older_copy(path) if wanted else None
        if not data:
            continue
        by_code = {entry.get("code"): entry for entry in data if isinstance(entry, dict)}
        changed = 0
        for row in wanted:
            crosswalk = (by_code.get(row["code"]) or {}).get("crosswalk")
            if isinstance(crosswalk, dict) and str(crosswalk.get(row["system"]) or "") == row["id"]:
                del crosswalk[row["system"]]
                changed += 1
        if changed and write:
            _atomic_json(path, data)
        cleared += changed
    return cleared


def apply_crosswalk_corrections(
    package: dict[str, Any], vocab_root: Path | None = None, *, apply: bool = False,
    now: str | None = None,
) -> dict[str, Any]:
    """Preview, or with ``apply`` publish, a release without the identifiers marked ``clear``.

    The check must have been made against the vocabulary that is active now, and
    every row to clear must match it exactly; otherwise nothing is written.
    """
    if not isinstance(package, dict):
        raise ValueError("the check file must be a JSON object")
    root = Path(vocab_root) if vocab_root is not None else VOCAB_ROOT
    removals = _removals(package)
    current = vocabulary_identity(root, DIMENSIONS)
    checked = (package.get("base_vocabulary") or {}).get("fingerprint")
    if checked != current["fingerprint"]:
        raise ValueError(
            "the identifiers were checked against a different vocabulary than the active one "
            f"({current['version']}); run the check again")

    entries = {dim: dict(Vocab.load(dim, root=root).entries) for dim in DIMENSIONS}
    unmatched = []
    for row in removals:
        entry = entries.get(row["dimension"], {}).get(row["code"])
        if entry is None or str(entry.crosswalk.get(row["system"]) or "") != row["id"]:
            unmatched.append(f"{row['dimension']}/{row['code']} {row['system']} {row['id']}")
    if unmatched:
        raise ValueError("these rows do not match the active vocabulary: " + "; ".join(unmatched))

    preview = {
        "correction_id": package.get("correction_id"),
        "base_vocabulary": current,
        "cleared": len(removals),
        "entries_changed": len({(row["dimension"], row["code"]) for row in removals}),
        "by_dimension": dict(Counter(row["dimension"] for row in removals)),
        "older_copies_cleared": _clear_older_copies(root, removals, write=False),
        "applied": False,
    }
    if not apply or not removals:
        return preview

    for row in removals:
        del entries[row["dimension"]][row["code"]].crosswalk[row["system"]]
    stamp = re.sub(r"[^A-Za-z0-9_.-]", "-", now or utc_now())
    stage = root / ".releases" / f".staging-{stamp}-idcheck"
    stage.mkdir(parents=True, exist_ok=False)
    for dim in DIMENSIONS:
        _atomic_json(stage / f"{dim}.json", [
            entry.model_dump() for entry in sorted(entries[dim].values(), key=lambda e: e.code)])
    staged = vocabulary_identity(stage, DIMENSIONS)
    version = f"vocab-{stamp[:10]}-idcheck-{staged['fingerprint'][:12]}"
    final_dir = root / ".releases" / version
    stage.replace(final_dir)

    manifest_path = root / MANIFEST_FILE
    if manifest_path.exists():
        backup = root / ".backups" / f"manifest-{stamp}.json"
        backup.parent.mkdir(parents=True, exist_ok=True)
        backup.write_bytes(manifest_path.read_bytes())
    _atomic_json(manifest_path, {
        "schema_version": 1, "version": version, "fingerprint": staged["fingerprint"],
        "release_dir": f".releases/{version}", "dimensions": list(DIMENSIONS),
        "parent_version": current["version"], "parent_fingerprint": current["fingerprint"],
        "delta_id": package.get("correction_id"), "activated_at": utc_now(),
        "review_outcomes": [], "crosswalk_corrections": removals,
    })
    older = _clear_older_copies(root, removals, write=True)
    return {**preview, "applied": True, "older_copies_cleared": older, "version": version,
            "fingerprint": staged["fingerprint"], "manifest": str(manifest_path),
            "release_dir": str(final_dir)}
