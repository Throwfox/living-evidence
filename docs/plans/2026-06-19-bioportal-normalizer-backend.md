# BioPortal Full Normalizer Backend Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Ground facet coding in verified BioPortal ontology ids by adding a BioPortal-first, LLM-fallback `FieldNormalizer` that runs before the LLM during `run_normalize`.

**Architecture:** A new composite `BioPortalFirstNormalizer` (agent layer) wraps the existing single/dual LLM normalizer. For each label it looks the term up in BioPortal, matches the returned verified `(ontology, code)` ids against the curated vocab's existing `crosswalk` ids, and on overlap assigns that local code deterministically (confidence 1.0) — otherwise it delegates to the wrapped fallback. It implements the existing `FieldNormalizer` Protocol, so `run_normalize` and `_resolve_code` are unchanged. `_build_normalizer` wraps the base normalizer when `normalize.bioportal_first` is configured.

**Tech Stack:** Python 3, pydantic v2, pytest, stdlib `urllib`. Repo `~/workspace/living-evidence` (`.venv`). Run tests with `.venv/bin/pytest`.

## Global Constraints

- **Never invent identifiers.** Codes assigned by the BioPortal layer come ONLY from verified `(ontology, code)` overlap between BioPortal's API response and the curated vocab. Backfilled ids come ONLY from the API response. No LLM-from-memory ontology id path exists here.
- **Fail-OPEN.** A `CrosswalkUnreachable` from the BioPortal client is caught and treated as a miss (fall through to fallback); it is NEVER propagated. A `NormalizerUnreachable` from the fallback propagates unchanged (existing `_resolve_code` catches it → facet uncoded + flagged).
- **Offline tests only.** Every test uses `FakeCrosswalkClient` and `FakeNormalizer` — no live BioPortal/OpenRouter call in the suite.
- **Two-layer rule.** BioPortal-dependent code lives in `agent/`; `tools/` sees only Protocols. The new normalizer is in `agent/` because it depends on the BioPortal client.
- **No schema change. No new ledger phase. No `FieldNormalizer` Protocol widening** (counts surfaced via duck-typed `getattr`).
- **Backfill never overwrites** an existing non-empty curated crosswalk value with a different one.
- Solo commits directly to `master` (no PR). Author `Bian, Jiang`. Baseline: 411 tests passing.

---

### Task 1: `BioPortalFirstNormalizer` core (match → fallthrough, cache, counter, Protocol)

**Files:**
- Create: `src/living_evidence/agent/bioportal_normalizer.py`
- Test: `tests/test_bioportal_normalizer.py`

**Interfaces:**
- Consumes: `CrosswalkClient`, `CrosswalkUnreachable`, `DEFAULT_ONTOLOGIES` from `living_evidence.tools.normalize.crosswalk`; `FieldNormalizer`, `FakeNormalizer`, `NormalizerUnreachable` from `living_evidence.tools.normalize.normalizer`; `Vocab`, `VocabEntry` from `living_evidence.tools.normalize.vocab`; `FakeCrosswalkClient` from `living_evidence.tools.normalize.crosswalk`.
- Produces: `BioPortalFirstNormalizer(client, fallback, ontologies=DEFAULT_ONTOLOGIES)` with `.normalize(label, dimension, vocab) -> {"code","confidence","proposed_new"}`, a public `self.grounded: int` counter, and `_match_by_crosswalk(ids: dict[str,str], vocab: Vocab) -> VocabEntry | None`. (Backfill + `self.backfilled` are added in Task 2; do NOT call `_backfill` yet.)

**Test helpers (define at top of the test file — both tasks use them):**

```python
from living_evidence.tools.normalize.crosswalk import FakeCrosswalkClient, CrosswalkUnreachable
from living_evidence.tools.normalize.normalizer import FieldNormalizer, FakeNormalizer
from living_evidence.tools.normalize.vocab import Vocab, VocabEntry
from living_evidence.agent.bioportal_normalizer import BioPortalFirstNormalizer, _match_by_crosswalk


class CountingClient:
    """Wraps FakeCrosswalkClient and counts lookup calls (cache test)."""
    def __init__(self, by_term=None, raise_on=None):
        self._inner = FakeCrosswalkClient(by_term=by_term, raise_on=raise_on)
        self.calls = 0
    def lookup(self, term, ontologies):
        self.calls += 1
        return self._inner.lookup(term, ontologies)


class SpyNormalizer:
    """Fallback that records whether it was called and returns a fixed verdict."""
    def __init__(self, verdict=None):
        self.called = 0
        self._verdict = verdict or {"code": "llm-code", "confidence": 0.7, "proposed_new": None}
    def normalize(self, label, dimension, vocab):
        self.called += 1
        return dict(self._verdict)


def _vocab_with(entries):
    """Build an in-memory Vocab (no disk path needed for match tests)."""
    return Vocab("interventions", path=None, entries={e.code: e for e in entries})
```

- [ ] **Step 1: Write the failing tests**

```python
def test_hit_returns_matched_entry_code_without_calling_fallback():
    entry = VocabEntry(code="sema", label="Semaglutide injection",
                       crosswalk={"RXNORM": "1991302"}, status="validated")
    vocab = _vocab_with([entry])
    client = FakeCrosswalkClient(by_term={"semaglutide": {"RXNORM": "1991302"}})
    fb = SpyNormalizer()
    nz = BioPortalFirstNormalizer(client, fb)
    out = nz.normalize("semaglutide", "interventions", vocab)
    assert out == {"code": "sema", "confidence": 1.0, "proposed_new": None}
    assert fb.called == 0
    assert nz.grounded == 1


def test_miss_falls_through_to_fallback():
    vocab = _vocab_with([VocabEntry(code="sema", label="Semaglutide",
                                    crosswalk={"RXNORM": "1991302"})])
    client = FakeCrosswalkClient(by_term={})          # no ids for this label
    fb = SpyNormalizer({"code": "x", "confidence": 0.5, "proposed_new": None})
    nz = BioPortalFirstNormalizer(client, fb)
    out = nz.normalize("liraglutide", "interventions", vocab)
    assert out == {"code": "x", "confidence": 0.5, "proposed_new": None}
    assert fb.called == 1
    assert nz.grounded == 0


def test_ids_with_no_overlapping_entry_fall_through():
    vocab = _vocab_with([VocabEntry(code="sema", label="Semaglutide",
                                    crosswalk={"RXNORM": "1991302"})])
    client = FakeCrosswalkClient(by_term={"tirzepatide": {"RXNORM": "2601723"}})
    fb = SpyNormalizer()
    nz = BioPortalFirstNormalizer(client, fb)
    nz.normalize("tirzepatide", "interventions", vocab)
    assert fb.called == 1
    assert nz.grounded == 0


def test_crosswalk_unreachable_is_caught_and_falls_through():
    vocab = _vocab_with([VocabEntry(code="sema", label="Semaglutide",
                                    crosswalk={"RXNORM": "1991302"})])
    client = FakeCrosswalkClient(raise_on={"semaglutide"})
    fb = SpyNormalizer()
    nz = BioPortalFirstNormalizer(client, fb)
    out = nz.normalize("semaglutide", "interventions", vocab)
    assert fb.called == 1                              # not propagated
    assert out["code"] == "llm-code"


def test_lookup_is_cached_per_label():
    vocab = _vocab_with([VocabEntry(code="sema", label="Semaglutide",
                                    crosswalk={"RXNORM": "1991302"})])
    client = CountingClient(by_term={"semaglutide": {"RXNORM": "1991302"}})
    nz = BioPortalFirstNormalizer(client, SpyNormalizer())
    nz.normalize("semaglutide", "interventions", vocab)
    nz.normalize("semaglutide", "interventions", vocab)
    assert client.calls == 1                           # second call served from cache


def test_empty_id_values_are_dropped_before_matching():
    # an entry whose crosswalk value is empty must NOT match an empty looked-up value
    vocab = _vocab_with([VocabEntry(code="sema", label="Semaglutide",
                                    crosswalk={"RXNORM": ""})])
    client = FakeCrosswalkClient(by_term={"semaglutide": {"RXNORM": ""}})
    fb = SpyNormalizer()
    nz = BioPortalFirstNormalizer(client, fb)
    nz.normalize("semaglutide", "interventions", vocab)
    assert fb.called == 1                              # empty ids never ground
    assert nz.grounded == 0


def test_implements_field_normalizer_protocol():
    nz = BioPortalFirstNormalizer(FakeCrosswalkClient(), FakeNormalizer())
    assert isinstance(nz, FieldNormalizer)


def test_match_by_crosswalk_returns_none_on_empty_ids():
    vocab = _vocab_with([VocabEntry(code="sema", label="S", crosswalk={"RXNORM": "1"})])
    assert _match_by_crosswalk({}, vocab) is None
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv/bin/pytest tests/test_bioportal_normalizer.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'living_evidence.agent.bioportal_normalizer'`.

- [ ] **Step 3: Write the minimal implementation**

Create `src/living_evidence/agent/bioportal_normalizer.py`:

```python
"""BioPortal-first field normalizer (agent/ layer).

Grounds a facet label in verified BioPortal ontology ids before any LLM call:
look the label up in BioPortal, match the returned (ontology, code) ids against
the curated vocab's existing crosswalk ids, and on overlap assign that local code
deterministically (confidence 1.0). No overlap / empty / CrosswalkUnreachable
falls through to a wrapped fallback FieldNormalizer (single or dual LLM), which
owns match-by-meaning and open-world proposal. Implements the FieldNormalizer
Protocol, so run_normalize is unchanged. Never invents identifiers.
"""
from __future__ import annotations

from typing import Any

from living_evidence.tools.normalize.crosswalk import (
    CrosswalkUnreachable, DEFAULT_ONTOLOGIES)
from living_evidence.tools.normalize.normalizer import FieldNormalizer
from living_evidence.tools.normalize.vocab import Vocab, VocabEntry


def _match_by_crosswalk(ids: dict[str, str], vocab: Vocab) -> VocabEntry | None:
    """First vocab entry sharing at least one non-empty (ontology, code) pair
    with the looked-up ids. None if ids is empty or nothing overlaps."""
    want = {(k, v) for k, v in (ids or {}).items() if v}
    if not want:
        return None
    for entry in vocab.entries.values():
        have = {(k, v) for k, v in entry.crosswalk.items() if v}
        if want & have:
            return entry
    return None


class BioPortalFirstNormalizer:
    def __init__(self, client, fallback: FieldNormalizer, ontologies=DEFAULT_ONTOLOGIES):
        self._client = client
        self._fallback = fallback
        self._ontologies = tuple(ontologies)
        self._cache: dict[str, dict[str, str]] = {}
        self.grounded = 0

    def _lookup_cached(self, label: str) -> dict[str, str]:
        if label in self._cache:
            return self._cache[label]
        try:
            raw = self._client.lookup(label, self._ontologies) or {}
            ids = {k: v for k, v in raw.items() if v}      # drop empty values
        except CrosswalkUnreachable:
            ids = {}                                       # fail-open: treat as miss
        self._cache[label] = ids
        return ids

    def normalize(self, label: str, dimension: str, vocab: Vocab) -> dict[str, Any]:
        ids = self._lookup_cached(label)
        entry = _match_by_crosswalk(ids, vocab)
        if entry is not None:
            self.grounded += 1
            return {"code": entry.code, "confidence": 1.0, "proposed_new": None}
        return self._fallback.normalize(label, dimension, vocab)
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv/bin/pytest tests/test_bioportal_normalizer.py -v`
Expected: PASS (8 tests).

- [ ] **Step 5: Commit**

```bash
cd ~/workspace/living-evidence
git add src/living_evidence/agent/bioportal_normalizer.py tests/test_bioportal_normalizer.py
git commit -m "$(cat <<'EOF'
feat: BioPortalFirstNormalizer core (crosswalk-match → LLM fallback)

Grounds a facet label via verified BioPortal (ontology, code) overlap
against the curated vocab; miss/empty/CrosswalkUnreachable falls through to
the wrapped fallback. Per-run lookup cache, grounded counter, FieldNormalizer
Protocol. Fail-open, never invents ids. Backfill follows in next commit.

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_014XgmvTkQ6UjnQ3ypwFuBtE
EOF
)"
```

---

### Task 2: Opportunistic crosswalk backfill-on-match

**Files:**
- Modify: `src/living_evidence/agent/bioportal_normalizer.py`
- Test: `tests/test_bioportal_normalizer.py`

**Interfaces:**
- Consumes: `BioPortalFirstNormalizer` from Task 1; `Vocab.save()` + `VocabEntry.crosswalk` (a `dict[str, str|None]`).
- Produces: `BioPortalFirstNormalizer._backfill(entry, ids, vocab) -> None` and a public `self.backfilled: int` counter; `normalize` now calls `_backfill` on a match before returning.

**Disk note:** `Vocab.save()` writes `self.path`; the match tests build a vocab with `path=None`. Backfill tests that exercise `save()` MUST give the vocab a real `tmp_path` file so `save()` can write. Use the `_disk_vocab` helper below.

- [ ] **Step 1: Write the failing tests**

```python
import json


def _disk_vocab(tmp_path, entries):
    """A saveable Vocab backed by a real interventions.json under tmp_path."""
    path = tmp_path / "interventions.json"
    v = Vocab("interventions", path=path, entries={e.code: e for e in entries})
    v.save()
    return v


def test_backfill_fills_missing_id_and_saves(tmp_path):
    entry = VocabEntry(code="sema", label="Semaglutide injection",
                       crosswalk={"RXNORM": "1991302"}, status="validated")
    vocab = _disk_vocab(tmp_path, [entry])
    # BioPortal returns the matching RXNORM id PLUS a new ATC id not yet on the entry
    client = FakeCrosswalkClient(by_term={"semaglutide":
                                          {"RXNORM": "1991302", "ATC": "A10BJ06"}})
    nz = BioPortalFirstNormalizer(client, SpyNormalizer())
    out = nz.normalize("semaglutide", "interventions", vocab)
    assert out["code"] == "sema"
    assert nz.backfilled == 1
    assert vocab.entries["sema"].crosswalk["ATC"] == "A10BJ06"   # filled
    saved = json.loads((tmp_path / "interventions.json").read_text())
    assert saved[0]["crosswalk"]["ATC"] == "A10BJ06"             # persisted to disk


def test_backfill_does_not_overwrite_curated_conflict(tmp_path):
    entry = VocabEntry(code="sema", label="Semaglutide",
                       crosswalk={"RXNORM": "1991302", "ATC": "CURATED-VAL"})
    vocab = _disk_vocab(tmp_path, [entry])
    client = FakeCrosswalkClient(by_term={"semaglutide":
                                          {"RXNORM": "1991302", "ATC": "DIFFERENT"}})
    nz = BioPortalFirstNormalizer(client, SpyNormalizer())
    nz.normalize("semaglutide", "interventions", vocab)
    assert vocab.entries["sema"].crosswalk["ATC"] == "CURATED-VAL"   # kept, not overwritten
    assert nz.backfilled == 0                                        # nothing changed


def test_match_with_nothing_to_backfill_does_not_save(tmp_path):
    entry = VocabEntry(code="sema", label="Semaglutide", crosswalk={"RXNORM": "1991302"})
    vocab = _disk_vocab(tmp_path, [entry])
    client = FakeCrosswalkClient(by_term={"semaglutide": {"RXNORM": "1991302"}})
    nz = BioPortalFirstNormalizer(client, SpyNormalizer())
    nz.normalize("semaglutide", "interventions", vocab)
    assert nz.backfilled == 0          # the only id already present
    assert nz.grounded == 1
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv/bin/pytest tests/test_bioportal_normalizer.py -k backfill -v`
Expected: FAIL — `AttributeError: 'BioPortalFirstNormalizer' object has no attribute 'backfilled'`.

- [ ] **Step 3: Add the backfill implementation**

In `src/living_evidence/agent/bioportal_normalizer.py`, add `self.backfilled = 0` to `__init__` (right after `self.grounded = 0`), call `_backfill` inside the match branch of `normalize`, and add the method.

Change the `__init__` tail:

```python
        self.grounded = 0
        self.backfilled = 0
```

Change the match branch in `normalize`:

```python
        if entry is not None:
            self._backfill(entry, ids, vocab)
            self.grounded += 1
            return {"code": entry.code, "confidence": 1.0, "proposed_new": None}
```

Add the method (after `normalize`):

```python
    def _backfill(self, entry: VocabEntry, ids: dict[str, str], vocab: Vocab) -> None:
        """Fill any verified id missing from the matched entry's crosswalk. Never
        overwrites an existing non-empty curated value with a different one."""
        changed = False
        for ont, code in ids.items():
            cur = entry.crosswalk.get(ont)
            if cur:                       # present (and possibly conflicting) -> keep curated
                continue
            entry.crosswalk[ont] = code
            changed = True
        if changed:
            self.backfilled += 1
            vocab.save()
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv/bin/pytest tests/test_bioportal_normalizer.py -v`
Expected: PASS (11 tests — 8 from Task 1 + 3 new).

- [ ] **Step 5: Commit**

```bash
cd ~/workspace/living-evidence
git add src/living_evidence/agent/bioportal_normalizer.py tests/test_bioportal_normalizer.py
git commit -m "$(cat <<'EOF'
feat: opportunistic crosswalk backfill on BioPortal match

A successful crosswalk match fills any verified id missing from the matched
vocab entry (saving the vocab); never overwrites a curated non-empty value
with a different one. Adds backfilled counter.

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_014XgmvTkQ6UjnQ3ypwFuBtE
EOF
)"
```

---

### Task 3: Wire `_build_normalizer` + `normalize.bioportal_first` config + `--bioportal` flag

**Files:**
- Modify: `src/living_evidence/tools/schema/cli.py` (`_build_normalizer` at lines 23-36; `p_normalize` subparser at lines 81-83; the `if args.command == "normalize"` block at lines 392-408)
- Test: `tests/test_build_normalizer_bioportal.py`

**Interfaces:**
- Consumes: `BioPortalFirstNormalizer` (Task 1/2); `BioPortalCrosswalkClient` from `living_evidence.agent.bioportal`; `DEFAULT_ONTOLOGIES` from `living_evidence.tools.normalize.crosswalk`; existing `_build_normalizer(cfg, api_key)` and `OpenRouterFieldNormalizer`/`DualFieldNormalizer`.
- Produces: `_build_normalizer(cfg, api_key)` returns a `BioPortalFirstNormalizer` wrapping the base when `cfg["normalize"]["bioportal_first"]` is truthy AND `cfg["bioportal_api_key"]` is set; otherwise returns the base unchanged (printing a one-line JSON warning when the flag is set but the key is missing). The `normalize` subcommand accepts `--bioportal`, which sets `cfg["normalize"]["bioportal_first"] = True` before the call.

**Note on imports:** `cli.py` imports `BioPortalCrosswalkClient` and `BioPortalFirstNormalizer` lazily *inside* `_build_normalizer` (matching the existing lazy-import style for `DualFieldNormalizer`/`OpenRouterFieldNormalizer`), so an LLM-only run never imports the BioPortal modules.

- [ ] **Step 1: Write the failing tests**

```python
import json
from living_evidence.tools.schema.cli import _build_normalizer
from living_evidence.agent.bioportal_normalizer import BioPortalFirstNormalizer
from living_evidence.agent.openrouter_normalizer import OpenRouterFieldNormalizer
from living_evidence.agent.dual_normalizer import DualFieldNormalizer


def test_no_bioportal_flag_returns_plain_base():
    nz = _build_normalizer({}, "or-key")
    assert isinstance(nz, OpenRouterFieldNormalizer)


def test_bioportal_first_with_key_wraps_base():
    cfg = {"bioportal_api_key": "bp-key", "normalize": {"bioportal_first": True}}
    nz = _build_normalizer(cfg, "or-key")
    assert isinstance(nz, BioPortalFirstNormalizer)
    assert isinstance(nz._fallback, OpenRouterFieldNormalizer)


def test_bioportal_first_wraps_dual_fallback():
    cfg = {"bioportal_api_key": "bp-key",
           "normalize": {"bioportal_first": True, "dual": True}}
    nz = _build_normalizer(cfg, "or-key")
    assert isinstance(nz, BioPortalFirstNormalizer)
    assert isinstance(nz._fallback, DualFieldNormalizer)


def test_bioportal_first_without_key_degrades_to_base(capsys):
    cfg = {"normalize": {"bioportal_first": True}}        # no bioportal_api_key
    nz = _build_normalizer(cfg, "or-key")
    assert isinstance(nz, OpenRouterFieldNormalizer)      # unwrapped
    warn = json.loads(capsys.readouterr().out.strip())
    assert "bioportal_api_key" in warn["warning"]


def test_custom_ontologies_passed_through():
    cfg = {"bioportal_api_key": "bp-key",
           "normalize": {"bioportal_first": True, "bioportal_ontologies": ["RXNORM"]}}
    nz = _build_normalizer(cfg, "or-key")
    assert nz._ontologies == ("RXNORM",)
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv/bin/pytest tests/test_build_normalizer_bioportal.py -v`
Expected: FAIL — `test_bioportal_first_with_key_wraps_base` returns `OpenRouterFieldNormalizer`, not `BioPortalFirstNormalizer` (wrap not implemented yet).

- [ ] **Step 3: Implement the wrap**

In `src/living_evidence/tools/schema/cli.py`, replace the body of `_build_normalizer` (lines 23-36) so the existing single/dual selection becomes a `base` local, then wrap it:

```python
def _build_normalizer(cfg: dict, api_key: str):
    """Single or dual-normalizer+judge by config. `normalize.dual: true` composes
    two reviewers + a tiebreaker (the relevance-judge trio defaults); else one LLM.
    When `normalize.bioportal_first` is set (and a bioportal_api_key exists), the
    chosen normalizer is wrapped in a BioPortal-first grounding layer."""
    nz = cfg.get("normalize", {})
    if nz.get("dual"):
        from living_evidence.agent.dual_normalizer import DualFieldNormalizer
        base = DualFieldNormalizer(
            api_key,
            a_model=nz.get("a_model", "anthropic/claude-haiku-4.5"),
            b_model=nz.get("b_model", "google/gemini-3-flash-preview"),
            tiebreaker_model=nz.get("tiebreaker_model", "anthropic/claude-sonnet-4.6"),
            tiebreaker_enabled=nz.get("tiebreaker_enabled", True))
    else:
        from living_evidence.agent.openrouter_normalizer import OpenRouterFieldNormalizer
        base = OpenRouterFieldNormalizer(api_key, nz.get("model", "anthropic/claude-sonnet-4.6"))
    if nz.get("bioportal_first"):
        bp_key = cfg.get("bioportal_api_key")
        if not bp_key:
            print(json.dumps({"warning": "normalize.bioportal_first set but "
                              "bioportal_api_key missing — running LLM-only"}))
            return base
        from living_evidence.agent.bioportal import BioPortalCrosswalkClient
        from living_evidence.agent.bioportal_normalizer import BioPortalFirstNormalizer
        from living_evidence.tools.normalize.crosswalk import DEFAULT_ONTOLOGIES
        onts = nz.get("bioportal_ontologies") or DEFAULT_ONTOLOGIES
        return BioPortalFirstNormalizer(BioPortalCrosswalkClient(bp_key), base, ontologies=onts)
    return base
```

Confirm `import json` is already at the top of `cli.py` (it is — used throughout). No new top-level import is needed.

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv/bin/pytest tests/test_build_normalizer_bioportal.py -v`
Expected: PASS (5 tests).

- [ ] **Step 5: Add the `--bioportal` flag to the `normalize` subcommand**

In `src/living_evidence/tools/schema/cli.py`, after line 83 (`p_normalize.add_argument("--config", default="config.json")`), add:

```python
    p_normalize.add_argument("--bioportal", action="store_true",
                             help="force BioPortal-first grounding for this run "
                                  "(overrides config normalize.bioportal_first)")
```

Then in the `if args.command == "normalize":` block, after `cfg = json.loads(...)` (line 396) and before `api_key = cfg.get(...)`, add:

```python
        if getattr(args, "bioportal", False):
            cfg.setdefault("normalize", {})["bioportal_first"] = True
```

- [ ] **Step 6: Write + run the flag test**

Add to `tests/test_build_normalizer_bioportal.py`:

```python
from living_evidence.tools.schema.cli import main


def test_normalize_flag_forces_bioportal(tmp_path, monkeypatch):
    # config with the key but bioportal_first false; --bioportal must force the wrap
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({"openrouter_api_key": "or", "bioportal_api_key": "bp",
                               "normalize": {"bioportal_first": False}}))
    captured = {}
    def fake_build(c, k):
        captured["bioportal_first"] = c.get("normalize", {}).get("bioportal_first")
        raise SystemExit(0)            # stop before the real run_normalize/network
    monkeypatch.setattr("living_evidence.tools.schema.cli._build_normalizer", fake_build)
    try:
        main(["normalize", "--store", str(tmp_path), "--config", str(cfg), "--bioportal"])
    except SystemExit:
        pass
    assert captured["bioportal_first"] is True
```

Run: `.venv/bin/pytest tests/test_build_normalizer_bioportal.py -v`
Expected: PASS (6 tests).

- [ ] **Step 7: Commit**

```bash
cd ~/workspace/living-evidence
git add src/living_evidence/tools/schema/cli.py tests/test_build_normalizer_bioportal.py
git commit -m "$(cat <<'EOF'
feat: wire BioPortal-first normalizer into _build_normalizer + normalize CLI

normalize.bioportal_first (+ optional bioportal_ontologies) wraps the chosen
single/dual normalizer in BioPortalFirstNormalizer; degrades to LLM-only with
a warning when bioportal_api_key is absent. New `normalize --bioportal` flag
forces the layer on per-run. refresh picks it up from config automatically.

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_014XgmvTkQ6UjnQ3ypwFuBtE
EOF
)"
```

---

### Task 4: Surface `bioportal_grounded` / `crosswalk_backfilled` in `run_normalize`

**Files:**
- Modify: `src/living_evidence/tools/pipeline/normalize_run.py` (the `return {...}` at lines 140-143)
- Test: `tests/test_normalize_run_bioportal_counts.py`

**Interfaces:**
- Consumes: `run_normalize(store_dir, normalizer, vocab_root=None)`; the `BioPortalFirstNormalizer.grounded` / `.backfilled` counters (Task 1/2); `Claim`, `Facet` from `living_evidence.tools.schema.models`; `write_node` from `living_evidence.tools.schema.mdio`; `Vocab`, `VocabEntry`.
- Produces: `run_normalize` result dict gains `"bioportal_grounded"` and `"crosswalk_backfilled"` keys IFF the passed normalizer exposes `.grounded` / `.backfilled` attributes (duck-typed). Absent on an LLM-only normalizer.

- [ ] **Step 1: Write the failing test**

```python
import json
from pathlib import Path
from living_evidence.tools.schema.models import Claim, Facet
from living_evidence.tools.schema.mdio import write_node
from living_evidence.tools.normalize.vocab import Vocab, VocabEntry
from living_evidence.tools.normalize.normalizer import FakeNormalizer
from living_evidence.tools.normalize.crosswalk import FakeCrosswalkClient
from living_evidence.agent.bioportal_normalizer import BioPortalFirstNormalizer
from living_evidence.tools.pipeline.normalize_run import run_normalize


def _seed_store(tmp_path):
    """A store with one claim (intervention only) + a vocab_root whose
    interventions entry carries an RXNORM crosswalk but a NON-matching label
    (so the synonym pre-filter misses and the BioPortal layer is exercised)."""
    store = tmp_path / "store"
    (store / "claims").mkdir(parents=True)
    write_node(Claim(claim_id="c_1", study_id="s_1", frame="PICO",
                     intervention=Facet(label="semaglutide")),
               store / "claims" / "c_1.json")
    vroot = tmp_path / "vocab"
    vroot.mkdir()
    v = Vocab("interventions", path=vroot / "interventions.json",
              entries={"sema": VocabEntry(code="sema", label="Semaglutide injection",
                                          crosswalk={"RXNORM": "1991302"}, status="validated")})
    v.save()
    return store, vroot


def test_run_normalize_surfaces_bioportal_counts(tmp_path):
    store, vroot = _seed_store(tmp_path)
    client = FakeCrosswalkClient(by_term={"semaglutide":
                                          {"RXNORM": "1991302", "ATC": "A10BJ06"}})
    nz = BioPortalFirstNormalizer(client, FakeNormalizer())
    result = run_normalize(store, nz, vocab_root=vroot)
    assert result["bioportal_grounded"] == 1
    assert result["crosswalk_backfilled"] == 1            # ATC filled onto the entry
    coded = json.loads((store / "claims" / "c_1.json").read_text())
    assert coded["intervention"]["code"] == "sema"


def test_llm_only_normalizer_omits_bioportal_counts(tmp_path):
    store, vroot = _seed_store(tmp_path)
    result = run_normalize(store, FakeNormalizer(), vocab_root=vroot)
    assert "bioportal_grounded" not in result
    assert "crosswalk_backfilled" not in result
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv/bin/pytest tests/test_normalize_run_bioportal_counts.py -v`
Expected: FAIL — `KeyError: 'bioportal_grounded'` (the keys are not added yet).

- [ ] **Step 3: Surface the counts**

In `src/living_evidence/tools/pipeline/normalize_run.py`, replace the final `return {...}` (lines 140-143):

```python
    result = {"claims_coded": claims_coded, "fields_coded": fields_coded,
              "proposed_new": proposed_new, "unmapped": unmapped,
              "codes_assigned": codes_assigned, "controlled_flagged": controlled_flagged,
              "needs_review": needs_review}
    # Duck-typed: a BioPortal-first normalizer exposes grounding counters; surface
    # them without widening the FieldNormalizer Protocol. Omitted for LLM-only runs.
    grounded = getattr(normalizer, "grounded", None)
    if grounded is not None:
        result["bioportal_grounded"] = grounded
    backfilled = getattr(normalizer, "backfilled", None)
    if backfilled is not None:
        result["crosswalk_backfilled"] = backfilled
    return result
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv/bin/pytest tests/test_normalize_run_bioportal_counts.py -v`
Expected: PASS (2 tests).

- [ ] **Step 5: Run the full suite to confirm no regression**

Run: `.venv/bin/pytest -q`
Expected: PASS — 411 prior + 19 new (8 + 3 + 6 + 2) = 430 tests.

- [ ] **Step 6: Commit**

```bash
cd ~/workspace/living-evidence
git add src/living_evidence/tools/pipeline/normalize_run.py tests/test_normalize_run_bioportal_counts.py
git commit -m "$(cat <<'EOF'
feat: surface bioportal_grounded / crosswalk_backfilled in run_normalize

Duck-typed read of the normalizer's grounding counters; keys appear only when
a BioPortal-first normalizer is in use, no FieldNormalizer Protocol change.

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_014XgmvTkQ6UjnQ3ypwFuBtE
EOF
)"
```

---

## Self-Review

**1. Spec coverage:**
- Spec §1 `BioPortalFirstNormalizer` (match, fallthrough, cache, confidence 1.0, counters) → Task 1 + Task 2 (backfill). ✓
- Spec §1 `_match_by_crosswalk` any-pair overlap, uppercase acronyms → Task 1 (`FakeCrosswalkClient` keys are already uppercase; live client's `_acronym` uppercases). ✓
- Spec §1 backfill no-overwrite + save → Task 2. ✓
- Spec §2 `_build_normalizer` wrap + config keys + degrade + `--bioportal` + refresh-via-config → Task 3. ✓
- Spec §3 duck-typed counts in `run_normalize` → Task 4. ✓
- Spec §5 tests 1-10 → mapped across Tasks 1-4 (test 3 backfill-conflict = Task 2; test 9 dual-composition = Task 3 `test_bioportal_first_wraps_dual_fallback`). ✓
- Spec §4 out-of-scope (BioPortal proposing, per-dimension ontologies, crosswalk-CLI replacement, live tests) → not built, correct. ✓

**2. Placeholder scan:** No TBD/TODO/"handle edge cases"/"similar to". Every code step shows full code. ✓

**3. Type consistency:** `BioPortalFirstNormalizer(client, fallback, ontologies=...)`, `.grounded`, `.backfilled`, `_match_by_crosswalk(ids, vocab)`, `_backfill(entry, ids, vocab)`, `_lookup_cached(label)`, `_fallback`, `_ontologies` — names identical across Tasks 1-4. Result keys `bioportal_grounded`/`crosswalk_backfilled` consistent between Task 4 impl and tests. `Vocab(dimension, path, entries)` matches the real signature (positional `path`). ✓

One spec/plan note resolved inline: spec §5 test 8 says `--bioportal` "override forces wrap" — Task 3 implements this as the command setting `cfg["normalize"]["bioportal_first"]=True` (not a `_build_normalizer` signature change), verified by `test_normalize_flag_forces_bioportal`. Consistent with spec §2.
