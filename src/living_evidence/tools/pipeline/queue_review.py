"""Human triage for citation-unverifiable studies sitting in `_queue/`.

`find` writes a study to `_queue/` when its citation fails gate verification
(digest/gate.py); nothing else in the pipeline promotes it back out --
`rescreen_store` only ever moves queue -> rejected, on design-tier
reclassification. These two functions are the missing "human overrides the
citation gate" step, mirroring find_digest.py's `_place()` file-move hygiene.
"""
from __future__ import annotations

from pathlib import Path

from living_evidence.tools.schema.mdio import read_node, write_node
from living_evidence.tools.schema.models import LifecycleStatus, Study


def _load_queued(store_dir: str | Path, study_id: str) -> tuple[Path, Study]:
    path = Path(store_dir) / "_queue" / f"{study_id}.json"
    if not path.is_file():
        raise FileNotFoundError(f"no queued study {study_id!r} in {store_dir}")
    study = read_node(path)
    if not isinstance(study, Study):
        raise ValueError(f"{path} is not a study node")
    return path, study


def _annotate(study: Study, now: str, verdict: str, note: str) -> Study:
    if study.verification is not None:
        extra = f"manually {verdict} by reviewer at {now}" + (f": {note}" if note else "")
        study.verification.note = f"{study.verification.note} | {extra}" if study.verification.note else extra
    return study


def accept_queued_study(store_dir: str | Path, study_id: str, now: str, note: str = "") -> Study:
    """Human override: trust the citation despite the gate's fail-closed
    verdict, and promote the study into studies/ so extract can use it."""
    path, study = _load_queued(store_dir, study_id)
    study.lifecycle_status = LifecycleStatus.gated
    study = _annotate(study, now, "accepted", note)
    write_node(study, Path(store_dir) / "studies" / f"{study_id}.json")
    path.unlink()
    return study


def reject_queued_study(store_dir: str | Path, study_id: str, now: str, note: str = "") -> Study:
    """Human override: the citation is not trustworthy -- move to _rejected/."""
    path, study = _load_queued(store_dir, study_id)
    study = _annotate(study, now, "rejected", note)
    write_node(study, Path(store_dir) / "_rejected" / f"{study_id}.json")
    path.unlink()
    return study
