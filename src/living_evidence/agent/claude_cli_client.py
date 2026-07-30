"""Claude Code CLI-backed field normalizer -- shells out to the installed
`claude` CLI (same subprocess pattern as digest/gate.py's SubprocessGate)
instead of calling Anthropic's API directly, so normalization can run
against an existing Claude.ai subscription login (Pro/Max/Team) with no
separate metered API key. One of the swappable multi-LLM-backend options
(config `llm_backend: "claude-cli"`), alongside OpenRouter (the default),
OpenAI, and Anthropic's direct API.

Invocation confirmed live against the installed CLI (`claude --help`, plus
real test calls): `-p/--print` runs one-shot and exits; `--output-format
json` wraps the reply in a metadata envelope; `--tools ""` disables all tool
access -- this is a pure text-classification call, not an agentic session,
so nothing should read/write files or run Bash.

`--json-schema` is load-bearing, not optional: without it, a real call
returned the right JSON *followed by* unsolicited prose ("**Rationale:**
...") despite the prompt saying "respond with ONLY a JSON object" --
Claude Code's default behavior adds commentary that a raw completions API
wouldn't. `--json-schema` forces genuinely structured output and the
envelope's `structured_output` field is already a parsed object matching
it, so this parses that field directly instead of fence-stripping/parsing
free text out of `result`.
"""
from __future__ import annotations

import json
import subprocess
from collections.abc import Callable
from typing import Any

from living_evidence.agent.openrouter_judge import _strip_fences
from living_evidence.tools.normalize.normalizer import NormalizerUnreachable
from living_evidence.tools.normalize.vocab import Vocab

_SYSTEM = (
    "You map a verbatim study field label to a canonical code from a controlled "
    "vocabulary for a living evidence synthesis on GLP-1 receptor agonists and "
    "cancer. Choose the SINGLE best existing code whose concept matches the label. "
    "Distinct concepts get distinct codes — never merge a narrower concept into a "
    "broader one (e.g. MACE is NOT the same as a general grade>=2 cardiac-events "
    "category). If NO existing code fits, set code=null and propose a new entry "
    "{code (kebab-case), label, synonyms[]} as proposed_new; otherwise proposed_new "
    "is null."
)

_JSON_SCHEMA = json.dumps({
    "type": "object",
    "properties": {
        "code": {"type": ["string", "null"]},
        "confidence": {"type": "number"},
        "proposed_new": {"type": ["object", "null"]},
    },
    "required": ["code", "confidence", "proposed_new"],
})


def _vocab_brief(vocab: Vocab) -> str:
    lines = []
    for e in vocab.entries.values():
        syn = "; ".join(e.synonyms)
        lines.append(f"- {e.code}: {e.label}" + (f" (syn: {syn})" if syn else "")
                     + (f" [def: {e.definition}]" if e.definition else ""))
    return "\n".join(lines) or "(empty vocabulary)"


def _default_run(argv: list[str], timeout: int) -> subprocess.CompletedProcess:
    return subprocess.run(argv, capture_output=True, text=True, timeout=timeout)


class ClaudeCliFieldNormalizer:
    def __init__(self, model: str | None = None, cmd: str = "claude", timeout: int = 120,
                 run: Callable[[list[str], int], subprocess.CompletedProcess] = _default_run):
        self._model = model
        self._cmd = cmd
        self._timeout = timeout
        self._run = run

    def normalize(self, label: str, dimension: str, vocab: Vocab) -> dict[str, Any]:
        user = (f"Dimension: {dimension}\n\nControlled vocabulary:\n{_vocab_brief(vocab)}\n\n"
                f"Label to map: {label!r}\n\nReturn the JSON object.")
        argv = [self._cmd, "-p", user, "--output-format", "json", "--tools", "",
                "--system-prompt", _SYSTEM, "--json-schema", _JSON_SCHEMA]
        if self._model:
            argv += ["--model", self._model]
        try:
            proc = self._run(argv, self._timeout)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise NormalizerUnreachable(f"claude CLI unreachable: {exc}") from exc
        if proc.returncode != 0 or not proc.stdout.strip():
            raise NormalizerUnreachable(f"claude CLI exited {proc.returncode}: {proc.stderr[:200]}")
        try:
            wrapper = json.loads(proc.stdout)
            if wrapper.get("is_error"):
                raise NormalizerUnreachable(f"claude CLI reported an error: {wrapper.get('result')}")
            # structured_output is already-parsed, schema-conformant JSON --
            # preferred over `result`, which can carry unsolicited prose
            # alongside the JSON despite the prompt saying "ONLY a JSON object"
            # (confirmed with a real call). Fall back to fence-stripped `result`
            # for an older CLI without structured-output support.
            out = wrapper.get("structured_output")
            if out is None:
                out = json.loads(_strip_fences(wrapper["result"]))
        except (json.JSONDecodeError, KeyError, TypeError) as exc:
            raise NormalizerUnreachable(f"unparseable claude CLI response: {exc}") from exc
        if not isinstance(out, dict):
            raise NormalizerUnreachable("claude CLI did not return a JSON object")
        return {"code": out.get("code"), "confidence": out.get("confidence"),
                "proposed_new": out.get("proposed_new")}
