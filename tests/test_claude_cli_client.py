import json
import subprocess
import pytest

from living_evidence.tools.normalize.vocab import Vocab
from living_evidence.tools.normalize.normalizer import NormalizerUnreachable
from living_evidence.agent.claude_cli_client import ClaudeCliFieldNormalizer


def _vocab(tmp_path):
    (tmp_path / "outcomes.json").write_text(
        '[{"code":"MACE","label":"Major adverse cardiovascular events","synonyms":["MACE"]}]',
        encoding="utf-8")
    return Vocab.load("outcomes", root=tmp_path)


def _cli_wrapper(structured_output=None, result_text=None, is_error=False, returncode=0):
    """Same envelope shape confirmed live from `claude -p ... --output-format
    json --json-schema ...`: structured_output is already-parsed JSON;
    result is the raw text (which, confirmed with a real call, can carry
    unsolicited prose alongside the JSON even when structured_output is
    present)."""
    body = {"is_error": is_error}
    if structured_output is not None:
        body["structured_output"] = structured_output
    if result_text is not None:
        body["result"] = result_text
    def run(argv, timeout):
        return subprocess.CompletedProcess(argv, returncode=returncode, stdout=json.dumps(body), stderr="")
    return run


def test_builds_expected_argv_with_tools_disabled_and_json_schema(tmp_path):
    v = _vocab(tmp_path)
    seen = {}
    def run(argv, timeout):
        seen["argv"] = argv
        seen["timeout"] = timeout
        return subprocess.CompletedProcess(argv, 0,
            stdout=json.dumps({"is_error": False,
                              "structured_output": {"code": None, "confidence": 0, "proposed_new": None}}),
            stderr="")
    n = ClaudeCliFieldNormalizer(model="haiku", cmd="claude", timeout=30, run=run)
    n.normalize("x", "outcomes", v)
    assert seen["argv"][0] == "claude"
    assert "-p" in seen["argv"]
    assert "--tools" in seen["argv"]
    tools_idx = seen["argv"].index("--tools")
    assert seen["argv"][tools_idx + 1] == ""          # no tool access for a classification call
    assert "--model" in seen["argv"] and "haiku" in seen["argv"]
    assert "--json-schema" in seen["argv"]
    assert seen["timeout"] == 30


def test_parses_structured_output_directly(tmp_path):
    v = _vocab(tmp_path)
    n = ClaudeCliFieldNormalizer(run=_cli_wrapper(
        structured_output={"code": "MACE", "confidence": 0.9, "proposed_new": None}))
    out = n.normalize("major adverse cardiac events", "outcomes", v)
    assert out["code"] == "MACE" and out["confidence"] == 0.9


def test_structured_output_wins_even_when_result_has_extra_prose(tmp_path):
    """Regression for a bug found via a real live call: `result` can be the
    right JSON followed by unsolicited "**Rationale:** ..." text even with
    --json-schema present. structured_output must be used instead of ever
    trying to parse `result` in that case."""
    v = _vocab(tmp_path)
    n = ClaudeCliFieldNormalizer(run=_cli_wrapper(
        structured_output={"code": "MACE", "confidence": 0.95, "proposed_new": None},
        result_text='```json\n{"code": "MACE", "confidence": 0.95, "proposed_new": null}\n```\n\n'
                   '**Rationale:** these terms are used synonymously in clinical literature.'))
    out = n.normalize("major adverse cardiac events", "outcomes", v)
    assert out["code"] == "MACE" and out["confidence"] == 0.95


def test_falls_back_to_result_when_structured_output_absent(tmp_path):
    """Older claude CLI without --json-schema support -- structured_output
    key simply isn't in the envelope, so fall back to fence-stripped result."""
    v = _vocab(tmp_path)
    n = ClaudeCliFieldNormalizer(run=_cli_wrapper(
        result_text='```json\n{"code":"MACE","confidence":0.9,"proposed_new":null}\n```'))
    out = n.normalize("major adverse cardiac events", "outcomes", v)
    assert out["code"] == "MACE" and out["confidence"] == 0.9


def test_parses_proposed_new(tmp_path):
    v = _vocab(tmp_path)
    n = ClaudeCliFieldNormalizer(run=_cli_wrapper(structured_output={
        "code": None, "confidence": 0.4,
        "proposed_new": {"code": "crc-incidence", "label": "CRC", "synonyms": []}}))
    out = n.normalize("incident colorectal cancer", "outcomes", v)
    assert out["code"] is None and out["proposed_new"]["code"] == "crc-incidence"


def test_is_error_flag_raises_unreachable(tmp_path):
    v = _vocab(tmp_path)
    n = ClaudeCliFieldNormalizer(run=_cli_wrapper(result_text="something went wrong", is_error=True))
    with pytest.raises(NormalizerUnreachable):
        n.normalize("x", "outcomes", v)


def test_nonzero_exit_raises_unreachable(tmp_path):
    v = _vocab(tmp_path)
    def run(argv, timeout):
        return subprocess.CompletedProcess(argv, returncode=1, stdout="", stderr="not logged in")
    n = ClaudeCliFieldNormalizer(run=run)
    with pytest.raises(NormalizerUnreachable):
        n.normalize("x", "outcomes", v)


def test_missing_binary_raises_unreachable(tmp_path):
    v = _vocab(tmp_path)
    def run(argv, timeout):
        raise OSError("no such file or directory: claude")
    n = ClaudeCliFieldNormalizer(run=run)
    with pytest.raises(NormalizerUnreachable):
        n.normalize("x", "outcomes", v)


def test_timeout_raises_unreachable(tmp_path):
    v = _vocab(tmp_path)
    def run(argv, timeout):
        raise subprocess.TimeoutExpired(argv, timeout)
    n = ClaudeCliFieldNormalizer(run=run)
    with pytest.raises(NormalizerUnreachable):
        n.normalize("x", "outcomes", v)


def test_unparseable_result_raises_unreachable_when_no_structured_output(tmp_path):
    v = _vocab(tmp_path)
    n = ClaudeCliFieldNormalizer(run=_cli_wrapper(result_text="not json"))
    with pytest.raises(NormalizerUnreachable):
        n.normalize("x", "outcomes", v)


def test_malformed_outer_envelope_raises_unreachable(tmp_path):
    v = _vocab(tmp_path)
    def run(argv, timeout):
        return subprocess.CompletedProcess(argv, 0, stdout="not even json", stderr="")
    n = ClaudeCliFieldNormalizer(run=run)
    with pytest.raises(NormalizerUnreachable):
        n.normalize("x", "outcomes", v)
