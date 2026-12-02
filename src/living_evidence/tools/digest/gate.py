"""Citation gate: pluggable, fail-closed, ingestion-aware verdict mapping."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from living_evidence.tools.schema.models import LifecycleStatus, Study, Verification

_ACCEPT = {"verified", "preprint", "metadata_mismatch", "retracted"}
# Identifier preference order for gating. The first identifier whose canonical
# metadata matches the record wins.
_ID_KINDS = ("pmid", "doi", "nct")
# Two titles are the same paper when their token-overlap coefficient
# (|A∩B| / min(|A|,|B|)) clears this bar. Overlap (not Jaccard) so a truncated
# record title still matches its fuller canonical form.
_TITLE_MATCH_THRESHOLD = 0.6
_MIN_TITLE_TOKENS = 3
_TOKEN_RE = re.compile(r"[a-z0-9]+")


class GateUnreachable(RuntimeError):
    """Raised when the citation gate cannot be reached (fail-closed trigger)."""


class CitationGate(Protocol):
    def verify(self, identifier: str) -> dict[str, Any]:
        """Return a verdict dict with at least {'status': ...}. Raise GateUnreachable if down."""
        ...


class FakeGate:
    """Test gate backed by a fixed {identifier: verdict} map."""

    def __init__(self, verdicts: Mapping[str, dict[str, Any]]):
        self._verdicts = dict(verdicts)

    def verify(self, identifier: str) -> dict[str, Any]:
        return self._verdicts.get(identifier, {"status": "missing"})


class SubprocessGate:
    """Shells out to a configured citation_verify command emitting JSON on stdout."""

    def __init__(self, cmd: list[str], env: Mapping[str, str] | None = None):
        self._cmd = cmd
        self._env = dict(env or {})

    def verify(self, identifier: str) -> dict[str, Any]:
        try:
            proc = subprocess.run(
                [*self._cmd, identifier], capture_output=True, text=True, timeout=60,
                env={**os.environ, **self._env} if self._env else None,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise GateUnreachable(str(exc)) from exc
        if proc.returncode != 0 or not proc.stdout.strip():
            raise GateUnreachable(f"gate exited {proc.returncode}: {proc.stderr[:200]}")
        try:
            return json.loads(proc.stdout)
        except json.JSONDecodeError as exc:
            # Malformed gate output must fail closed, not crash the pipeline.
            raise GateUnreachable(f"gate returned malformed JSON: {exc}") from exc


LAUNCHER_MODULE = "living_evidence.tools.digest.cite_gate_launcher"
# src/living_evidence/tools/digest/gate.py -> parents[4] is the repository root.
_BUNDLED_TOOL = Path(__file__).resolve().parents[4] / "skills" / "citation-verify"
_INSTALL_HINT = ("run ./scripts/install.sh from the repository root "
                 "(it builds skills/citation-verify/.venv), or set cite_verify_home in "
                 "config.json to the directory that holds the citation-verify tool")
_SELF_CHECK = "--self-check"


@dataclass(frozen=True)
class GateSetup:
    """How to run the citation gate: the command plus the environment it needs."""
    cmd: list[str]
    env: dict[str, str] = field(default_factory=dict)
    bundled: bool = False  # True when cmd runs the launcher shipped in this package


def _runs_bundled_launcher(cmd: list[str]) -> bool:
    return len(cmd) >= 3 and cmd[1] == "-m" and cmd[2] == LAUNCHER_MODULE


def resolve_gate(cfg: Mapping[str, Any], config_path: str | Path, *,
                 environ: Mapping[str, str] | None = None) -> GateSetup:
    """Work out how to run the gate so that no machine-specific setting is needed.

    The gate is always on. With no `citation_verify_cmd` the bundled launcher is
    run by the interpreter that is running this process: the only interpreter
    guaranteed to have this package installed. The long-documented value
    ["python3", "-m", <launcher>] is treated the same way, because a bare
    `python3` is usually a different interpreter (the system one on macOS).
    Any other command is a custom gate and is used exactly as given.

    For the bundled launcher the tool's location and its config directory are
    passed through the environment, unless the caller's environment already
    sets them.
    """
    environ = os.environ if environ is None else environ
    raw = cfg.get("citation_verify_cmd")
    cmd = [str(part) for part in raw] if isinstance(raw, list) else ([str(raw)] if raw else [])
    if not cmd:
        cmd = [sys.executable, "-m", LAUNCHER_MODULE]
    elif _runs_bundled_launcher(cmd) and cmd[0] in {"python", "python3"}:
        cmd = [sys.executable, *cmd[1:]]
    if not _runs_bundled_launcher(cmd):
        return GateSetup(cmd=cmd)

    config_path = Path(config_path).expanduser()
    env: dict[str, str] = {}
    if not environ.get("CITE_VERIFY_HOME"):
        configured = cfg.get("cite_verify_home")
        home: Path | None = None
        if configured:
            home = Path(str(configured)).expanduser()
            if not home.is_absolute():
                home = config_path.resolve().parent / home
        elif _BUNDLED_TOOL.is_dir():
            # Only a source checkout has the tool beside the package. An
            # installed copy does not, and must name it with cite_verify_home.
            home = _BUNDLED_TOOL
        if home is not None:
            env["CITE_VERIFY_HOME"] = str(home)
    # The tool reads its keys from <OBSIDIAN_VAULT>/config.json and keeps its
    # cache under the same directory, so point it at the config this run uses,
    # but only where it can write: a read-only config directory would make
    # every lookup fail. Otherwise it falls back to its own home directory.
    if not environ.get("OBSIDIAN_VAULT") and config_path.is_file():
        config_dir = config_path.resolve().parent
        if os.access(config_dir, os.W_OK):
            env["OBSIDIAN_VAULT"] = str(config_dir)
    return GateSetup(cmd=cmd, env=env, bundled=True)


def preflight_gate(setup: GateSetup, *, timeout: float = 60) -> None:
    """Raise GateUnreachable, saying what to do, unless the gate can start.

    Call this before any search or paid screening: a gate that cannot start
    would otherwise queue every study after the money has been spent.
    """
    if shutil.which(setup.cmd[0]) is None:
        raise GateUnreachable(f"gate command not found: {setup.cmd[0]}")
    if not setup.bundled:
        return
    try:
        proc = subprocess.run(
            [*setup.cmd, _SELF_CHECK], capture_output=True, text=True, timeout=timeout,
            env={**os.environ, **setup.env},
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise GateUnreachable(f"{exc}; {_INSTALL_HINT}") from exc
    if proc.returncode != 0:
        try:
            note = str(json.loads(proc.stdout).get("note") or "")
        except (json.JSONDecodeError, AttributeError):
            note = (proc.stderr or proc.stdout).strip()[-300:]
        raise GateUnreachable(f"{note or 'self-check failed'}; {_INSTALL_HINT}")


def probe_gate(gate: "CitationGate", studies) -> str | None:
    """Ask the gate one real question before anything is paid for.

    A gate can start and still be unable to verify anything: its cache
    directory is not writable, a custom command points at a missing script, or
    the network is down. Screening comes before gating, so without this check
    every study would be screened at cost and then queued as unverifiable.
    Looks up the first available identifier and raises GateUnreachable if the
    gate gives no verdict; any verdict, even "missing", means it works.
    Returns the identifier probed, or None when no study has one.
    """
    for study in studies:
        candidates = _candidate_identifiers(study)
        if not candidates:
            continue
        try:
            gate.verify(candidates[0])
        except GateUnreachable as exc:
            raise GateUnreachable(
                f"the citation gate did not answer a test lookup for {candidates[0]}: {exc}"
            ) from exc
        return candidates[0]
    return None


def _candidate_identifiers(study: Study) -> list[str]:
    return [
        f"{kind}:{study.identifiers[kind]}"
        for kind in _ID_KINDS
        if study.identifiers.get(kind)
    ]


def _title_tokens(title: str) -> set[str]:
    return set(_TOKEN_RE.findall(title.lower()))


def _metadata_consistent(study: Study, verdict: Mapping[str, Any]) -> bool | None:
    """Does the canonical metadata in *verdict* describe THIS record?

    Returns True/False when there is enough data to judge (title overlap, else
    year), or None when there is not — in which case the caller must NOT
    override the verdict (preserves behavior for metadata-poor records).
    """
    canonical_title = verdict.get("title")
    if study.title and canonical_title:
        a = _title_tokens(study.title)
        b = _title_tokens(canonical_title)
        smaller = min(len(a), len(b))
        if smaller >= _MIN_TITLE_TOKENS:
            overlap = len(a & b) / smaller
            return overlap >= _TITLE_MATCH_THRESHOLD
    canonical_year = verdict.get("year")
    if study.year is not None and isinstance(canonical_year, int):
        return abs(study.year - canonical_year) <= 1
    return None


def _heal_identifiers(study: Study, verdict: Mapping[str, Any]) -> dict[str, str]:
    """Adopt the matched canonical record's PMID/DOI so a stale/wrong stored
    identifier (the bug this gate guards against) self-corrects for EXTRACT."""
    ids = dict(study.identifiers)
    for kind in ("pmid", "doi"):
        if (val := verdict.get(kind)):
            ids[kind] = str(val)
    return ids


def gate_study(study: Study, gate: CitationGate) -> tuple[Study, bool]:
    """Gate the study's identifiers. Verify each candidate and accept the first
    whose canonical metadata matches the record. Return (updated_study, accept).

    Fail-closed: a real-but-wrong identifier (verifies, but its canonical title
    does not match the record) is rejected to the queue, not accepted.
    """
    candidates = _candidate_identifiers(study)
    if not candidates:
        v = Verification(status="unverified", note="no identifier to gate")
        return study.model_copy(update={"verification": v}), False

    unreachable_note: str | None = None
    mismatch: tuple[str, str] | None = None  # (identifier, canonical_title)
    last_nonaccept: Verification | None = None

    for identifier in candidates:
        try:
            verdict = gate.verify(identifier)
        except GateUnreachable as exc:
            unreachable_note = str(exc)
            continue

        status = verdict.get("status", "missing")
        if status not in _ACCEPT:
            last_nonaccept = Verification(
                status=status, checked_id=identifier, note=verdict.get("note")
            )
            continue

        # Accept-eligible status — confirm the canonical record is actually THIS
        # paper before trusting it (guards against a mis-assigned identifier).
        if _metadata_consistent(study, verdict) is False:
            mismatch = (identifier, str(verdict.get("title") or ""))
            continue

        note = "retracted" if status == "retracted" else verdict.get("note")
        v = Verification(status=status, checked_id=identifier, note=note)
        return study.model_copy(
            update={
                "identifiers": _heal_identifiers(study, verdict),
                "verification": v,
                "lifecycle_status": LifecycleStatus.gated,
            }
        ), True

    # No candidate produced a consistent accept -> fail closed (queue).
    if mismatch is not None:
        ident, ctitle = mismatch
        note = (
            f"identifier-metadata mismatch: {ident} resolves to '{ctitle[:120]}', "
            f"which does not match the record title '{(study.title or '')[:120]}' "
            f"- likely a wrong or stale identifier"
        )
        v = Verification(status="metadata_mismatch", checked_id=ident, note=note)
        return study.model_copy(update={"verification": v}), False
    if last_nonaccept is not None:
        return study.model_copy(update={"verification": last_nonaccept}), False
    v = Verification(
        status="unverified",
        checked_id=candidates[0],
        note=f"gate unreachable: {unreachable_note}",
    )
    return study.model_copy(update={"verification": v}), False
