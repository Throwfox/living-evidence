"""A person's changes to screening decisions, and the screening counts they typed in.

Both are kept with the other review decisions in reviews/<slug>.json, by the study's PMID
or DOI, so a new search does not undo them. Excluding a study moves it to `_rejected/`
and its findings, unchanged, to `_excluded/<study>/`, where no later step reads them;
undoing brings them back. Including a record still needs its citation to verify."""
from __future__ import annotations

import json
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from living_evidence.tools.digest.gate import GateUnreachable, gate_study, probe_gate
from living_evidence.tools.file_memory import remembered
from living_evidence.tools.review.abstract import _read, review_key
from living_evidence.tools.review.reviews_io import reviews_path
from living_evidence.tools.schema.mdio import read_node, write_node
from living_evidence.tools.schema.models import Relevance

SECTION = "screening"
COUNTS = "hand_counts"
EXCLUDED_DIR = "_excluded"
FOLDERS = {"studies": "included", "_queue": "citation not verified", "_rejected": "excluded"}
_FINDINGS = ("claims", "curated_claims", "repeats")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _load(store_dir, section: str) -> dict:
    try:
        found = _read(Path(store_dir)).get(section)
    except (OSError, ValueError):
        return {}
    return dict(found) if isinstance(found, dict) else {}


def _save(store: Path, section: str, value: dict) -> None:
    data = _read(store)
    data[section] = value
    target = reviews_path(store, store.name)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix(".tmp")
    temporary.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    temporary.replace(target)


def load_screening(store_dir) -> dict[str, dict]:
    """The decisions changed by hand: {study key: {decision, note, at, ...}}."""
    return _load(store_dir, SECTION)


def _find(store: Path, study_id: str):
    if study_id.startswith("s_") and study_id.replace("_", "").isalnum():
        for folder in FOLDERS:
            path = store / folder / f"{study_id}.json"
            if path.is_file():
                return folder, read_node(path)
    raise ValueError(f"no such record in this project: {study_id}")


def _move(store: Path, study, source: str, target: str) -> None:
    (store / target).mkdir(exist_ok=True)
    write_node(study, store / target / f"{study.study_id}.json")
    if source != target:
        (store / source / f"{study.study_id}.json").unlink()
        if source == "_rejected" and not any((store / source).iterdir()):
            (store / source).rmdir()


def _own_repeats(record: dict, ids: set[str], study_id: str) -> tuple[dict, dict]:
    """The record of repeats split into this study's part and the rest."""
    def part(mine: bool) -> dict:
        return {"kept": {k: v for k, v in record["kept"].items() if (k in ids) == mine},
                "separate": [c for c in record["separate"] if (c in ids) == mine],
                "possible": [p for p in record["possible"] if (p["study_id"] == study_id) == mine],
                "decided": {k: v for k, v in record["decided"].items() if bool(set(k.split("|")) & ids) == mine}}
    return part(True), part(False)


def _study_of(path: Path) -> str | None:
    return json.loads(path.read_text(encoding="utf-8")).get("study_id")


def set_findings_aside(store_dir, study_id: str) -> int:
    """Move one study's findings, and what is known of its repeats, out of the way."""
    from living_evidence.tools.claims.repeats_store import REPEATS_DIR, _write_record, read_record
    from living_evidence.tools.pipeline.extract_run import _sync_claim_hierarchy
    store = Path(store_dir)
    aside, ids, used = store / EXCLUDED_DIR / study_id, set(), set()
    moves = []
    for folder in _FINDINGS:
        for path in sorted((store / folder).glob("c_*.json")):
            if remembered(path, _study_of, "study of a finding") == study_id:
                moves.append((path, aside / folder / path.name))
                ids.add(path.stem)
    if not moves:
        return 0
    if (store / REPEATS_DIR / "record.json").is_file():
        mine, rest = _own_repeats(read_record(store), ids, study_id)
        aside.mkdir(parents=True, exist_ok=True)
        (aside / "repeats-record.json").write_text(json.dumps(mine, ensure_ascii=False), encoding="utf-8")
        _write_record(store, rest)
    for source, target in moves:
        target.parent.mkdir(parents=True, exist_ok=True)
        source.replace(target)
        used.add(target.name)
    _sync_claim_hierarchy(store)
    return len(used)


def _bring_findings_back(store: Path, study_id: str) -> None:
    from living_evidence.tools.claims.repeats_store import _relink, _write_record, read_record
    aside = store / EXCLUDED_DIR / study_id
    if not aside.is_dir():                    # the project was shared without them
        _relink(store, {study_id})
        return
    for folder in _FINDINGS:
        for path in sorted((aside / folder).glob("c_*.json")):
            (store / folder).mkdir(exist_ok=True)
            path.replace(store / folder / path.name)
    saved = aside / "repeats-record.json"
    if saved.is_file():
        mine, record = json.loads(saved.read_text(encoding="utf-8")), read_record(store)
        _write_record(store, {
            "kept": {**record["kept"], **mine["kept"]},
            "separate": sorted({*record["separate"], *mine["separate"]}),
            "possible": sorted(record["possible"] + mine["possible"], key=lambda p: p["study_id"]),
            "decided": {**record["decided"], **mine["decided"]}})
    shutil.rmtree(aside)
    if not any((store / EXCLUDED_DIR).iterdir()):
        (store / EXCLUDED_DIR).rmdir()
    _relink(store, {study_id})


def findings_aside(store_dir, study_id: str) -> int:
    return len({p.name for p in (Path(store_dir) / EXCLUDED_DIR / study_id).glob("*/c_*.json")})


def manual_relevance(entry: dict) -> Relevance:
    include = entry["decision"] == "include"
    note = entry.get("note")
    return Relevance(relevant=include, screening_method="manual", screened_at=entry.get("at"),
                     reason=f"{'included' if include else 'excluded'} by hand" + (f": {note}" if note else ""))


def change_decision(store_dir, study_id: str, decision: str, *, note: str | None = None,
                    gate=None, now: str | None = None) -> dict[str, Any]:
    """Exclude a record that was kept, or include one that was screened out."""
    store = Path(store_dir)
    folder, study = _find(store, study_id)
    if decision not in ("include", "exclude") or (decision == "exclude") == (folder == "_rejected"):
        raise ValueError(f"{study_id} is {FOLDERS[folder]}; it cannot be changed to {decision!r}")
    key, decisions = review_key(study), load_screening(store)
    earlier = decisions.get(key)
    if decision == "include" and earlier and earlier["decision"] == "exclude":
        return undo_decision(store, study_id)             # it had been kept before
    entry = {"decision": decision, "note": (note or "").strip(), "at": now or _now(), "study_id": study_id,
             "title": study.title, "from": folder, "earlier": earlier,
             "claims": study.claims,                       # in their order, for undo
             "was": study.relevance.model_dump(mode="json") if study.relevance else None}
    study = study.model_copy(update={"relevance": manual_relevance(entry)})
    moved = 0
    if decision == "include":
        if gate is None:
            raise ValueError("the citation check is not set up, and a study is included only once it verifies")
        try:
            probe_gate(gate, [study])
        except GateUnreachable as exc:
            raise ValueError(f"the citation check could not run, so nothing was changed: {exc}") from exc
        study, verified = gate_study(study, gate)
        target = "studies" if verified else "_queue"
    else:
        target = "_rejected"
    _save(store, SECTION, {**decisions, key: entry})
    if decision == "exclude":
        moved = set_findings_aside(store, study_id)
        study = study.model_copy(update={"claims": []})
    _move(store, study, folder, target)
    if decision == "include":
        _bring_findings_back(store, study_id)
    return {"study_id": study_id, "decision": FOLDERS[target], "findings": moved}


def undo_decision(store_dir, study_id: str) -> dict[str, Any]:
    """Take a change back: the record returns to where it was, with its findings."""
    store = Path(store_dir)
    folder, study = _find(store, study_id)
    key, decisions = review_key(study), load_screening(store)
    entry = decisions.pop(key, None)
    if entry is None:
        raise ValueError(f"no decision was changed by hand for {study_id}")
    if entry.get("earlier"):
        decisions[key] = entry["earlier"]
    target = entry["from"]
    back = {"relevance": Relevance.model_validate(entry["was"]) if entry.get("was") else None,
            "claims": entry.get("claims") or []}
    moved = set_findings_aside(store, study_id) if target == "_rejected" else findings_aside(store, study_id)
    _move(store, study.model_copy(update=back), folder, target)
    if target != "_rejected":
        _bring_findings_back(store, study_id)
    _save(store, SECTION, decisions)
    return {"study_id": study_id, "decision": FOLDERS[target], "findings": moved}


def record_hand_counts(store_dir, *, screened: int = 0, included: int = 0, excluded: int = 0,
                       search_date: str | None = None, sources: str | None = None, clear: bool = False,
                       now: str | None = None) -> dict:
    """Screening counts of a search this project has no record of, as a person gives them."""
    if clear:
        _save(Path(store_dir), COUNTS, {})
        return {}
    if min(screened, included, excluded) < 0 or included + excluded != screened:
        raise ValueError(f"included ({included}) and excluded ({excluded}) must add up to screened ({screened})")
    counts = {"screened": screened, "included": included, "excluded": excluded,
              "search_date": (search_date or "").strip() or None, "sources": (sources or "").strip() or None,
              "entered_by_hand": True, "at": now or _now()}
    _save(Path(store_dir), COUNTS, counts)
    return counts


def load_hand_counts(store_dir) -> dict:
    return _load(store_dir, COUNTS)
