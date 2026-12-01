#!/usr/bin/env python3
"""Repo-local citation-gate launcher.

Defers to the canonical ``citation_verify`` skill (the single source of truth
for citation verification) but pins the skill's own venv interpreter so its
compiled dependencies (e.g. ``pydantic_core``) load regardless of which Python
invokes this launcher. Without that pin, calling the skill's ``cite-verify``
wrapper from another venv crashes on a C-extension ABI mismatch.

The skill location is resolved (not hardcoded, so the repo stays portable):
  1. ``$CITE_VERIFY_HOME`` environment variable, else
  2. ``cite_verify_home`` in ``./config.json``, else
  3. the copy shipped in this repository, ``skills/citation-verify``.

``--self-check`` in place of an identifier checks that the tool can start
(its interpreter exists and its command line imports) without any lookup.

Usage (as the gate's ``citation_verify_cmd``):
    ["python3", "-m", "living_evidence.tools.digest.cite_gate_launcher"]

Emits the verifier's JSON verdict on stdout unchanged. On any resolution
failure it emits a JSON object and exits non-zero, so the SubprocessGate
fails closed (queues the study) rather than crashing the pipeline.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[4]


def _config_candidates() -> list[Path]:
    # An explicit override names the sole config source (no fallback) - used to
    # pin resolution deterministically (e.g. in tests).
    if override := os.environ.get("LIVING_EVIDENCE_CONFIG"):
        return [Path(override).expanduser()]
    # Otherwise resolve config.json cwd-independently: prefer the current working
    # dir (caller's repo), fall back to the repo root inferred from this file's
    # location (src/living_evidence/tools/digest/ -> parents[4] == repo root).
    # The gate subprocess may be launched from any cwd (e.g. the vault), so cwd
    # alone is not reliable.
    return [Path("config.json"), _REPO_ROOT / "config.json"]


def _skill_home() -> Path | None:
    if home := os.environ.get("CITE_VERIFY_HOME"):
        return Path(home).expanduser()
    for cfg in _config_candidates():
        if not cfg.exists():
            continue
        try:
            val = json.loads(cfg.read_text(encoding="utf-8")).get("cite_verify_home")
        except json.JSONDecodeError:
            continue
        if val:
            p = Path(val).expanduser()
            # A relative cite_verify_home is anchored to the config file's dir,
            # not the process cwd — the gate subprocess runs from arbitrary cwds
            # (e.g. the vault), so a cwd-relative value would not resolve.
            if not p.is_absolute():
                p = cfg.resolve().parent / p
            return p
    # Default to the copy shipped in this repository. A pinned config names the
    # sole source of settings, so it gets no default.
    if not os.environ.get("LIVING_EVIDENCE_CONFIG"):
        bundled = _REPO_ROOT / "skills" / "citation-verify"
        if bundled.is_dir():
            return bundled
    return None


def _fail(note: str) -> int:
    print(json.dumps({"status": "unverified", "note": note}))
    return 1


def main(argv: list[str]) -> int:
    if not argv:
        return _fail("no identifier provided")

    home = _skill_home()
    if home is None:
        return _fail("cite_verify_home not set (env CITE_VERIFY_HOME or config.json)")

    # Venv interpreter layout differs by OS: Scripts/python.exe on Windows,
    # bin/python elsewhere. The wrapper is a python script run via that
    # interpreter (below), so its shebang is irrelevant cross-platform.
    if os.name == "nt":
        py = home / ".venv" / "Scripts" / "python.exe"
    else:
        py = home / ".venv" / "bin" / "python"
    wrapper = home / "scripts" / "cite-verify"
    if not py.exists() or not wrapper.exists():
        return _fail(f"cite-verify not found under {home}")

    if argv[0] == "--self-check":
        try:
            check = subprocess.run(
                [str(py), str(wrapper), "--help"], capture_output=True, text=True, timeout=45,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            return _fail(f"cite-verify under {home} cannot start: {exc}")
        if check.returncode != 0:
            lines = (check.stderr or check.stdout).strip().splitlines()
            detail = lines[-1] if lines else f"exit {check.returncode}"
            return _fail(f"cite-verify under {home} cannot start: {detail}")
        print(json.dumps({"status": "ok", "home": str(home)}))
        return 0

    proc = subprocess.run(
        [str(py), str(wrapper), argv[0]], capture_output=True, text=True,
    )
    # Pass the canonical verifier's stdout/return code straight through so the
    # gate sees the real verdict (or a non-zero crash -> fail closed).
    sys.stdout.write(proc.stdout)
    if proc.returncode != 0 and not proc.stdout.strip():
        sys.stderr.write(proc.stderr)
    return proc.returncode


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
