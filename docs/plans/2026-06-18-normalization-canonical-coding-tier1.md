# Normalization / Canonical-Coding Layer — Tier 1 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Map free-text claim facet labels to canonical codes so claims aggregate across studies, via a curated hybrid vocabulary + a fail-OPEN single-LLM normalizer, with a `CanonicalQuestion` rollup — without disturbing the verbatim labels or the label-based claim grain.

**Architecture:** A new `vocab/` store (curated JSON per dimension, with synonyms, crosswalk, composite, and broader/narrower hierarchy) loaded by `tools/normalize/vocab.py`. A `normalize` phase iterates accepted claims, resolves each of the 4 PICO facets to a code (cheap synonym pre-filter, else LLM), writing `Facet.code`; unmatched labels propose `provisional` vocab entries. A `canonicalize` phase rolls claims up into `CanonicalQuestion` nodes keyed on codes. Code confirmations persist through the existing content-keyed review overlay (a `field_corrections` entry at path `"<facet>.code"`). All backends follow the repo's Protocol + Fake + OpenRouter, fail-OPEN pattern.

**Tech Stack:** Python 3, pydantic v2, pytest. Repo `~/workspace/living-evidence`, venv `.venv`, tests `.venv/bin/python -m pytest`. Baseline 279 tests, tip `3ff9b41`. Spec: `docs/specs/2026-06-18-normalization-canonical-coding-layer.md`. Workflow: solo commits to master.

## Global Constraints

- All new schema fields optional/defaulted → legacy JSON nodes load unchanged (hard requirement; prove with a back-compat test).
- Claim grain is NOT changed: `claim_id` / `content_key` stay label-based. Codes are additive (`Facet.code`, `Claim.codes`). No re-keying.
- Normalizer is fail-OPEN: a `NormalizerUnreachable` (or no LLM key) leaves `Facet.code=None` + `needs_review=True`, never drops a claim. Mirror `tools/extract/verifier.py` (`VerifierUnreachable`) and `agent/openrouter_extractor.py`.
- Tier 1 codes the **4 PICO facets only** (population, intervention, comparator, outcome). Validate-only enum coding, confounder/data-source coding, crosswalk backfill, and dual-normalizer are **Tier 2 — out of scope**.
- Code confirmations are emitted by the UI as **structured** `field_corrections["<facet>.code"] = {"value": "<code>", "note": "..."}` (NOT `{"raw": ...}`, which `parse_correction` would mangle since a code is non-numeric). They flow through the existing `overlay._set_path` to `Facet.code` — no change to `overlay.py` / `reviews_io.py`.
- Vocab hierarchy (`broader`/`narrower`) is human-curated and acyclic; the normalizer may *suggest* but never auto-commit a hierarchy link. MACE and `ctcae-cardiac-ge2` are DISTINCT codes (`MACE.broader=["ctcae-cardiac-ge2"]`), never merged.
- Reuse existing interfaces: `Facet.code` (exists), `CanonicalQuestion`/`QuestionKey`/`NODE_MODELS` (exist), `read_node`/`write_node` (JSON), `claim_content_key`/`study_content_key` (`tools/review/identity.py`), `_default_post`/`_strip_fences` (`agent/openrouter_judge.py`), ledger `PHASES`/`PhaseState`/`record_*` (`tools/state/ledger.py`), CLI subparser+dispatch (`tools/schema/cli.py`).

---

### Task 1: Schema deltas — Claim.codes / code_status / outcome_components

**Files:**
- Modify: `src/living_evidence/tools/schema/models.py`
- Test: `tests/test_schema_codes.py` (create)

**Interfaces:**
- Produces: `Claim.codes: dict[str, str]`, `Claim.code_status: str | None`, `Claim.outcome_components: list[str]` (all optional). `Facet.code` already exists (unchanged).

- [ ] **Step 1: Write the failing test**

```python
from living_evidence.tools.schema.models import Claim, Facet


def test_claim_codes_fields():
    c = Claim(claim_id="c_x", study_id="s_x", frame="PICO",
              intervention=Facet(label="GLP-1 RA", code="glp1-ra"),
              outcome=Facet(label="MACE", code="MACE"),
              population=Facet(label="T2D"),
              codes={"rwe.data_source_name": "optum"},
              code_status="provisional",
              outcome_components=["cv-death", "nonfatal-mi"])
    assert c.intervention.code == "glp1-ra"
    assert c.codes["rwe.data_source_name"] == "optum"
    assert c.code_status == "provisional"
    assert c.outcome_components == ["cv-death", "nonfatal-mi"]


def test_claim_codes_default_empty():
    c = Claim(claim_id="c_x", study_id="s_x", frame="PICO",
              intervention=Facet(label="i"), outcome=Facet(label="o"),
              population=Facet(label="p"))
    assert c.codes == {}
    assert c.code_status is None
    assert c.outcome_components == []
    assert c.outcome.code is None
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/python -m pytest tests/test_schema_codes.py -v`
Expected: FAIL (validation error on `codes`).

- [ ] **Step 3: Add the fields**

In `src/living_evidence/tools/schema/models.py`, in the `Claim` class, add below the existing `extraction_check` line:

```python
    codes: dict[str, str] = Field(default_factory=dict)   # non-facet field-path -> canonical code (Tier 2 mostly)
    code_status: str | None = None                        # "provisional" | "validated" (derived; rollup gating)
    outcome_components: list[str] = Field(default_factory=list)  # study-stated component codes of a composite outcome
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/python -m pytest tests/test_schema_codes.py -v`
Expected: PASS (2 passed).

- [ ] **Step 5: Commit**

```bash
git add src/living_evidence/tools/schema/models.py tests/test_schema_codes.py
git commit -m "feat(schema): Claim.codes + code_status + outcome_components (canonical-coding)"
```

---

### Task 2: Vocabulary store + loader

**Files:**
- Create: `src/living_evidence/tools/normalize/__init__.py` (empty)
- Create: `src/living_evidence/tools/normalize/vocab.py`
- Create: `vocab/outcomes.json`, `vocab/interventions.json`, `vocab/populations.json`, `vocab/comparators.json`
- Test: `tests/test_normalize_vocab.py` (create)

**Interfaces:**
- Produces:
  - `VocabEntry` (pydantic): `code: str`, `label: str`, `definition: str|None`, `synonyms: list[str]`, `crosswalk: dict[str,str|None]`, `composite: list[str]`, `broader: list[str]`, `narrower: list[str]`, `status: str` (default `"provisional"`).
  - `Vocab` class: `Vocab.load(dimension: str, root: Path) -> Vocab`; `.entries -> dict[str, VocabEntry]`; `.match(label: str) -> VocabEntry | None` (case-insensitive exact-label or synonym hit); `.codes() -> set[str]`; `.add_provisional(entry: VocabEntry) -> None`; `.save() -> None`.
  - `VOCAB_ROOT = Path` resolving to the repo's `vocab/` dir (cwd-independent: `Path(__file__).resolve().parents[4] / "vocab"`, same pattern as `cite_gate_launcher._REPO_ROOT`).

- [ ] **Step 1: Write the failing test**

```python
from pathlib import Path
from living_evidence.tools.normalize.vocab import Vocab, VocabEntry


def _seed(tmp_path: Path):
    (tmp_path / "outcomes.json").write_text(
        '[{"code":"MACE","label":"Major adverse cardiovascular events",'
        '"synonyms":["major adverse cardiac events","MACE"],'
        '"broader":["ctcae-cardiac-ge2"],"status":"validated"},'
        '{"code":"ctcae-cardiac-ge2","label":"Grade \\u22652 cardiac events (CTCAE)",'
        '"synonyms":["grade 2 or greater cardiac event"],"status":"validated"}]',
        encoding="utf-8")


def test_match_by_label_and_synonym(tmp_path):
    _seed(tmp_path)
    v = Vocab.load("outcomes", root=tmp_path)
    assert v.match("MACE").code == "MACE"
    assert v.match("Major Adverse Cardiac Events").code == "MACE"   # synonym, case-insensitive
    assert v.match("grade 2 or greater cardiac event").code == "ctcae-cardiac-ge2"
    assert v.match("pancreatic cancer incidence") is None
    assert v.codes() == {"MACE", "ctcae-cardiac-ge2"}
    assert v.entries["MACE"].broader == ["ctcae-cardiac-ge2"]


def test_add_provisional_and_save(tmp_path):
    _seed(tmp_path)
    v = Vocab.load("outcomes", root=tmp_path)
    v.add_provisional(VocabEntry(code="crc-incidence", label="Colorectal cancer incidence"))
    v.save()
    reloaded = Vocab.load("outcomes", root=tmp_path)
    assert "crc-incidence" in reloaded.codes()
    assert reloaded.entries["crc-incidence"].status == "provisional"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/python -m pytest tests/test_normalize_vocab.py -v`
Expected: FAIL (`ModuleNotFoundError: living_evidence.tools.normalize.vocab`).

- [ ] **Step 3: Implement vocab.py + the package init + seed files**

Create `src/living_evidence/tools/normalize/__init__.py` empty.

Create `src/living_evidence/tools/normalize/vocab.py`:

```python
"""Curated hybrid vocabulary store for canonical coding.

One JSON file per dimension under the repo's vocab/ dir, each a list of
VocabEntry objects. The loader gives cheap exact/synonym matching (the pre-filter
before any LLM call), open-world provisional additions, and save-back.
"""
from __future__ import annotations

import json
from pathlib import Path

from pydantic import BaseModel, Field

VOCAB_ROOT = Path(__file__).resolve().parents[4] / "vocab"


class VocabEntry(BaseModel):
    code: str
    label: str
    definition: str | None = None
    synonyms: list[str] = Field(default_factory=list)
    crosswalk: dict[str, str | None] = Field(default_factory=dict)
    composite: list[str] = Field(default_factory=list)
    broader: list[str] = Field(default_factory=list)
    narrower: list[str] = Field(default_factory=list)
    status: str = "provisional"


class Vocab:
    def __init__(self, dimension: str, path: Path, entries: dict[str, VocabEntry]):
        self.dimension = dimension
        self.path = path
        self.entries = entries

    @classmethod
    def load(cls, dimension: str, root: Path | None = None) -> "Vocab":
        root = Path(root) if root is not None else VOCAB_ROOT
        path = root / f"{dimension}.json"
        entries: dict[str, VocabEntry] = {}
        if path.exists():
            for raw in json.loads(path.read_text(encoding="utf-8")):
                e = VocabEntry(**raw)
                entries[e.code] = e
        return cls(dimension, path, entries)

    def codes(self) -> set[str]:
        return set(self.entries)

    def match(self, label: str) -> VocabEntry | None:
        if not label:
            return None
        norm = label.strip().lower()
        for e in self.entries.values():
            if e.label.strip().lower() == norm:
                return e
            if any(s.strip().lower() == norm for s in e.synonyms):
                return e
        return None

    def add_provisional(self, entry: VocabEntry) -> None:
        entry.status = entry.status or "provisional"
        self.entries[entry.code] = entry

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        data = [e.model_dump() for e in self.entries.values()]
        self.path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n",
                             encoding="utf-8")
```

Create the four seed vocab files at the repo root `vocab/`. `vocab/outcomes.json`:

```json
[
  {"code": "MACE", "label": "Major adverse cardiovascular events",
   "definition": "Composite CV endpoint, typically CV death + nonfatal MI + nonfatal stroke (study-defined).",
   "synonyms": ["major adverse cardiac events", "MACE", "major adverse cardiovascular events"],
   "composite": ["cv-death", "nonfatal-mi", "nonfatal-stroke"],
   "broader": ["ctcae-cardiac-ge2"], "status": "validated"},
  {"code": "ctcae-cardiac-ge2", "label": "Grade ≥2 cardiac events (CTCAE)",
   "definition": "Any CTCAE grade 2 or greater cardiac adverse event (arrhythmia, thromboembolic, etc.).",
   "synonyms": ["grade 2 or greater cardiac event", "grade ≥2 cardiac events", "any grade 2 or greater cardiac CTCAE"],
   "status": "validated"}
]
```

`vocab/interventions.json`:

```json
[
  {"code": "glp1-ra", "label": "GLP-1 receptor agonist",
   "definition": "Any glucagon-like peptide-1 receptor agonist (drug class).",
   "synonyms": ["GLP-1 RA", "GLP-1 receptor agonist", "glucagon-like peptide-1 receptor agonist", "GLP-1 agonist", "GLP-1"],
   "crosswalk": {"atc": "A10BJ"}, "status": "validated"},
  {"code": "tirzepatide", "label": "Tirzepatide",
   "synonyms": ["tirzepatide"], "broader": ["glp1-ra"], "crosswalk": {"rxnorm": "2601723"}, "status": "validated"},
  {"code": "semaglutide", "label": "Semaglutide",
   "synonyms": ["semaglutide"], "broader": ["glp1-ra"], "crosswalk": {"rxnorm": "1991302"}, "status": "validated"}
]
```

`vocab/populations.json`:

```json
[
  {"code": "t2d", "label": "Type 2 diabetes", "synonyms": ["T2D", "type 2 diabetes", "type 2 diabetes mellitus", "T2DM"], "status": "validated"},
  {"code": "prostate-cancer", "label": "Prostate cancer", "synonyms": ["prostate cancer", "men with prostate cancer"], "crosswalk": {"icd_o": "C61"}, "status": "validated"},
  {"code": "obesity-nondiabetic", "label": "Obese nondiabetic adults", "synonyms": ["obese nondiabetic adults", "obesity without diabetes"], "status": "validated"}
]
```

`vocab/comparators.json`:

```json
[
  {"code": "non-user", "label": "Non-user", "synonyms": ["non-user", "non-users", "no GLP-1 RA use", "untreated"], "status": "validated"},
  {"code": "active-comparator", "label": "Active comparator", "synonyms": ["active comparator", "other antidiabetic", "SGLT2 inhibitor", "DPP-4 inhibitor"], "status": "validated"}
]
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/python -m pytest tests/test_normalize_vocab.py -v`
Expected: PASS (2 passed).

- [ ] **Step 5: Commit**

```bash
git add src/living_evidence/tools/normalize/__init__.py src/living_evidence/tools/normalize/vocab.py vocab/ tests/test_normalize_vocab.py
git commit -m "feat(normalize): vocab store + loader (synonyms, crosswalk, hierarchy, provisional)"
```

---

### Task 3: Normalizer Protocol + Fake

**Files:**
- Create: `src/living_evidence/tools/normalize/normalizer.py`
- Test: `tests/test_normalize_normalizer.py` (create)

**Interfaces:**
- Produces:
  - `NormalizerUnreachable(RuntimeError)`.
  - `FieldNormalizer` Protocol: `normalize(self, label: str, dimension: str, vocab: Vocab) -> dict` returning `{"code": str|None, "confidence": float|None, "proposed_new": dict|None}`; raises `NormalizerUnreachable` on backend failure.
  - `FakeNormalizer(by_label: dict[str, dict] | None, default: dict | None)`.

- [ ] **Step 1: Write the failing test**

```python
from pathlib import Path
from living_evidence.tools.normalize.normalizer import FakeNormalizer, FieldNormalizer, NormalizerUnreachable
from living_evidence.tools.normalize.vocab import Vocab


def test_fake_returns_keyed_verdict(tmp_path):
    (tmp_path / "outcomes.json").write_text('[]', encoding="utf-8")
    v = Vocab.load("outcomes", root=tmp_path)
    fn = FakeNormalizer(by_label={"MACE": {"code": "MACE", "confidence": 0.95, "proposed_new": None}},
                        default={"code": None, "confidence": 0.0, "proposed_new": None})
    assert fn.normalize("MACE", "outcomes", v)["code"] == "MACE"
    assert fn.normalize("something else", "outcomes", v)["code"] is None
    assert isinstance(fn, FieldNormalizer)   # runtime_checkable Protocol


def test_fake_can_raise_unreachable(tmp_path):
    (tmp_path / "outcomes.json").write_text('[]', encoding="utf-8")
    v = Vocab.load("outcomes", root=tmp_path)
    fn = FakeNormalizer(raise_on={"boom"})
    import pytest
    with pytest.raises(NormalizerUnreachable):
        fn.normalize("boom", "outcomes", v)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/python -m pytest tests/test_normalize_normalizer.py -v`
Expected: FAIL (module not found).

- [ ] **Step 3: Implement normalizer.py**

```python
"""Field normalizer: map a verbatim facet label to a canonical vocab code.

Pluggable + fail-OPEN, mirroring tools/extract/verifier.py. The real LLM backend
lives in agent/; tools/ sees only this Protocol. A NormalizerUnreachable leaves
the field uncoded rather than dropping the claim.
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Protocol, runtime_checkable

from living_evidence.tools.normalize.vocab import Vocab


class NormalizerUnreachable(RuntimeError):
    """Raised when the normalization backend cannot be reached (fail-open)."""


@runtime_checkable
class FieldNormalizer(Protocol):
    def normalize(self, label: str, dimension: str, vocab: Vocab) -> dict[str, Any]:
        """Return {"code": str|None, "confidence": float|None, "proposed_new": dict|None}.
        Raise NormalizerUnreachable if the backend is down."""
        ...


class FakeNormalizer:
    """Test normalizer: fixed verdict keyed by label, optional raise set."""

    def __init__(self, by_label: Mapping[str, dict] | None = None,
                 default: dict | None = None, raise_on: set[str] | None = None):
        self._by_label = dict(by_label or {})
        self._default = default or {"code": None, "confidence": 0.0, "proposed_new": None}
        self._raise_on = set(raise_on or ())

    def normalize(self, label: str, dimension: str, vocab: Vocab) -> dict[str, Any]:
        if label in self._raise_on:
            raise NormalizerUnreachable(f"fake raise on {label!r}")
        return dict(self._by_label.get(label, self._default))
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/python -m pytest tests/test_normalize_normalizer.py -v`
Expected: PASS (2 passed).

- [ ] **Step 5: Commit**

```bash
git add src/living_evidence/tools/normalize/normalizer.py tests/test_normalize_normalizer.py
git commit -m "feat(normalize): FieldNormalizer Protocol + FakeNormalizer (fail-open)"
```

---

### Task 4: OpenRouter normalizer backend

**Files:**
- Create: `src/living_evidence/agent/openrouter_normalizer.py`
- Test: `tests/test_openrouter_normalizer.py` (create)

**Interfaces:**
- Consumes: `Vocab` (Task 2), `NormalizerUnreachable` (Task 3), `_default_post`/`_strip_fences` (`agent/openrouter_judge.py`).
- Produces: `OpenRouterFieldNormalizer(api_key, model, post=_default_post)` implementing `FieldNormalizer`.

- [ ] **Step 1: Write the failing test**

```python
import json
from pathlib import Path
from living_evidence.tools.normalize.vocab import Vocab
from living_evidence.tools.normalize.normalizer import NormalizerUnreachable
from living_evidence.agent.openrouter_normalizer import OpenRouterFieldNormalizer


def _vocab(tmp_path):
    (tmp_path / "outcomes.json").write_text(
        '[{"code":"MACE","label":"Major adverse cardiovascular events","synonyms":["MACE"]}]',
        encoding="utf-8")
    return Vocab.load("outcomes", root=tmp_path)


def _post_returning(content):
    def post(url, headers, payload):
        return json.dumps({"choices": [{"message": {"content": content}}]}).encode()
    return post


def test_parses_code_verdict(tmp_path):
    v = _vocab(tmp_path)
    n = OpenRouterFieldNormalizer("k", "m",
        post=_post_returning('{"code":"MACE","confidence":0.9,"proposed_new":null}'))
    out = n.normalize("major adverse cardiac events", "outcomes", v)
    assert out["code"] == "MACE" and out["confidence"] == 0.9 and out["proposed_new"] is None


def test_parses_proposed_new(tmp_path):
    v = _vocab(tmp_path)
    content = '{"code":null,"confidence":0.4,"proposed_new":{"code":"crc-incidence","label":"Colorectal cancer incidence","synonyms":["CRC incidence"]}}'
    n = OpenRouterFieldNormalizer("k", "m", post=_post_returning(content))
    out = n.normalize("incident colorectal cancer", "outcomes", v)
    assert out["code"] is None and out["proposed_new"]["code"] == "crc-incidence"


def test_network_error_raises_unreachable(tmp_path):
    v = _vocab(tmp_path)
    def boom(url, headers, payload):
        raise OSError("down")
    n = OpenRouterFieldNormalizer("k", "m", post=boom)
    import pytest
    with pytest.raises(NormalizerUnreachable):
        n.normalize("x", "outcomes", v)


def test_unparseable_raises_unreachable(tmp_path):
    v = _vocab(tmp_path)
    n = OpenRouterFieldNormalizer("k", "m", post=_post_returning("not json"))
    import pytest
    with pytest.raises(NormalizerUnreachable):
        n.normalize("x", "outcomes", v)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/python -m pytest tests/test_openrouter_normalizer.py -v`
Expected: FAIL (module not found).

- [ ] **Step 3: Implement openrouter_normalizer.py**

```python
"""OpenRouter-backed field normalizer (agent/ layer).

One bounded LLM call: a verbatim facet label + the dimension's vocab -> the best
canonical code, a confidence, and (when nothing fits) a proposed new provisional
entry. Network via an injected `post` (testable offline). Any failure raises
NormalizerUnreachable so the pipeline fails OPEN (leaves the field uncoded).
"""
from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from living_evidence.agent.openrouter_judge import _default_post, _strip_fences
from living_evidence.tools.normalize.normalizer import NormalizerUnreachable
from living_evidence.tools.normalize.vocab import Vocab

_ENDPOINT = "https://openrouter.ai/api/v1/chat/completions"

_SYSTEM = (
    "You map a verbatim study field label to a canonical code from a controlled "
    "vocabulary for a living evidence synthesis on GLP-1 receptor agonists and "
    "cancer. Choose the SINGLE best existing code whose concept matches the label. "
    "Distinct concepts get distinct codes — never merge a narrower concept into a "
    "broader one (e.g. MACE is NOT the same as a general grade>=2 cardiac-events "
    "category). If NO existing code fits, set code=null and propose a new entry "
    "{code (kebab-case), label, synonyms[]} as proposed_new; otherwise proposed_new "
    "is null. Respond with ONLY a JSON object: "
    '{"code": <code|null>, "confidence": 0..1, "proposed_new": <obj|null>}.'
)


def _vocab_brief(vocab: Vocab) -> str:
    lines = []
    for e in vocab.entries.values():
        syn = "; ".join(e.synonyms)
        lines.append(f"- {e.code}: {e.label}" + (f" (syn: {syn})" if syn else "")
                     + (f" [def: {e.definition}]" if e.definition else ""))
    return "\n".join(lines) or "(empty vocabulary)"


class OpenRouterFieldNormalizer:
    def __init__(self, api_key: str, model: str,
                 post: Callable[[str, dict, bytes], bytes] = _default_post):
        self._api_key = api_key
        self._model = model
        self._post = post

    def normalize(self, label: str, dimension: str, vocab: Vocab) -> dict[str, Any]:
        user = (f"Dimension: {dimension}\n\nControlled vocabulary:\n{_vocab_brief(vocab)}\n\n"
                f"Label to map: {label!r}\n\nReturn the JSON object.")
        payload = json.dumps({
            "model": self._model,
            "messages": [{"role": "system", "content": _SYSTEM},
                         {"role": "user", "content": user}],
            "temperature": 0,
        }).encode()
        headers = {"Authorization": f"Bearer {self._api_key}", "Content-Type": "application/json"}
        try:
            raw = self._post(_ENDPOINT, headers, payload)
        except (OSError, ValueError) as exc:
            raise NormalizerUnreachable(f"network error: {exc}") from exc
        try:
            data = json.loads(raw)
            content = data["choices"][0]["message"]["content"]
            out = json.loads(_strip_fences(content))
        except (json.JSONDecodeError, KeyError, IndexError, TypeError) as exc:
            raise NormalizerUnreachable(f"unparseable normalizer response: {exc}") from exc
        if not isinstance(out, dict):
            raise NormalizerUnreachable("normalizer did not return a JSON object")
        return {"code": out.get("code"), "confidence": out.get("confidence"),
                "proposed_new": out.get("proposed_new")}
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/python -m pytest tests/test_openrouter_normalizer.py -v`
Expected: PASS (4 passed).

- [ ] **Step 5: Commit**

```bash
git add src/living_evidence/agent/openrouter_normalizer.py tests/test_openrouter_normalizer.py
git commit -m "feat(agent): OpenRouter field normalizer (single-call, fail-open)"
```

---

### Task 5: normalize_run pipeline

**Files:**
- Create: `src/living_evidence/tools/pipeline/normalize_run.py`
- Test: `tests/test_normalize_run.py` (create)

**Interfaces:**
- Consumes: `FieldNormalizer`/`NormalizerUnreachable` (Task 3), `Vocab` (Task 2), `read_node`/`write_node`, `Claim`/`Facet`.
- Produces: `run_normalize(store_dir, normalizer, vocab_root=None) -> dict` with counts `{claims_coded, fields_coded, proposed_new, unmapped, needs_review}`. Maps the 4 PICO facets. Pre-filter via `Vocab.match` before the LLM; on `NormalizerUnreachable`, leave the facet uncoded + flag the claim. New provisional entries are appended to the dimension vocab and saved.

- [ ] **Step 1: Write the failing test**

```python
import json
from pathlib import Path
from living_evidence.tools.pipeline.normalize_run import run_normalize
from living_evidence.tools.normalize.normalizer import FakeNormalizer
from living_evidence.tools.schema.mdio import read_node, write_node
from living_evidence.tools.schema.models import Claim, Facet


def _store(tmp_path):
    (tmp_path / "claims").mkdir()
    vroot = tmp_path / "vocab"; vroot.mkdir()
    (vroot / "outcomes.json").write_text(
        '[{"code":"MACE","label":"MACE","synonyms":["major adverse cardiac events (MACE)"]}]',
        encoding="utf-8")
    for d in ("interventions", "populations", "comparators"):
        (vroot / f"{d}.json").write_text("[]", encoding="utf-8")
    return tmp_path, vroot


def _claim(cid, outcome, intervention="GLP-1 RA", population="T2D"):
    return Claim(claim_id=cid, study_id="s_1", frame="PICO",
                 intervention=Facet(label=intervention), outcome=Facet(label=outcome),
                 population=Facet(label=population), content_key="ck_"+cid)


def test_prefilter_sets_code_without_llm(tmp_path):
    store, vroot = _store(tmp_path)
    write_node(_claim("c_1", "major adverse cardiac events (MACE)"), store / "claims" / "c_1.json")
    # FakeNormalizer would return None; the synonym pre-filter must win first.
    res = run_normalize(store, FakeNormalizer(), vocab_root=vroot)
    c = read_node(store / "claims" / "c_1.json")
    assert c.outcome.code == "MACE"
    assert res["fields_coded"] >= 1


def test_llm_proposes_new_entry_appended_to_vocab(tmp_path):
    store, vroot = _store(tmp_path)
    write_node(_claim("c_2", "incident colorectal cancer"), store / "claims" / "c_2.json")
    fn = FakeNormalizer(by_label={"incident colorectal cancer": {
        "code": None, "confidence": 0.4,
        "proposed_new": {"code": "crc-incidence", "label": "Colorectal cancer incidence",
                         "synonyms": ["incident colorectal cancer"]}}})
    run_normalize(store, fn, vocab_root=vroot)
    outcomes = json.loads((vroot / "outcomes.json").read_text())
    assert any(e["code"] == "crc-incidence" and e["status"] == "provisional" for e in outcomes)


def test_unreachable_leaves_uncoded_and_flags(tmp_path):
    store, vroot = _store(tmp_path)
    write_node(_claim("c_3", "weird outcome"), store / "claims" / "c_3.json")
    res = run_normalize(store, FakeNormalizer(raise_on={"weird outcome"}), vocab_root=vroot)
    c = read_node(store / "claims" / "c_3.json")
    assert c.outcome.code is None
    assert c.needs_review is True
    assert res["needs_review"] >= 1
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/python -m pytest tests/test_normalize_run.py -v`
Expected: FAIL (module not found).

- [ ] **Step 3: Implement normalize_run.py**

```python
"""NORMALIZE runner: assign canonical codes to the 4 PICO facets of each claim.

For each claim facet (population/intervention/comparator/outcome): a cheap
synonym pre-filter (Vocab.match) resolves obvious hits without an LLM call;
otherwise the normalizer proposes a code (and may propose a new provisional vocab
entry, appended + saved). Fail-OPEN: a NormalizerUnreachable leaves the facet
uncoded and flags the claim. Codes write to Facet.code; the claim grain is
unchanged. code_status is 'validated' iff every coded facet's vocab entry is
validated, else 'provisional'.
"""
from __future__ import annotations

from pathlib import Path

from living_evidence.tools.normalize.normalizer import FieldNormalizer, NormalizerUnreachable
from living_evidence.tools.normalize.vocab import Vocab, VocabEntry
from living_evidence.tools.schema.mdio import read_node, write_node

_FACET_DIMENSION = {"population": "populations", "intervention": "interventions",
                    "comparator": "comparators", "outcome": "outcomes"}


def run_normalize(store_dir, normalizer: FieldNormalizer, vocab_root: Path | None = None) -> dict:
    store = Path(store_dir)
    claims_dir = store / "claims"
    vocabs = {dim: Vocab.load(dim, root=vocab_root) for dim in _FACET_DIMENSION.values()}

    claims_coded = fields_coded = proposed_new = unmapped = needs_review = 0

    for cf in sorted(claims_dir.glob("c_*.json")):
        claim = read_node(cf)
        coded_any = False
        flagged = False
        all_validated = True
        reasons = list(claim.review_reasons)
        update_facets = {}

        for facet_name, dim in _FACET_DIMENSION.items():
            facet = getattr(claim, facet_name)
            if facet is None or not facet.label:
                continue
            vocab = vocabs[dim]
            hit = vocab.match(facet.label)               # cheap synonym pre-filter
            code = hit.code if hit else None
            if code is None:
                try:
                    verdict = normalizer.normalize(facet.label, dim, vocab)
                except NormalizerUnreachable:
                    flagged = True
                    reasons.append(f"normalize: {facet_name} uncoded (normalizer unreachable)")
                    continue
                code = verdict.get("code")
                pn = verdict.get("proposed_new")
                if code is None and isinstance(pn, dict) and pn.get("code"):
                    entry = VocabEntry(**{**pn, "status": "provisional"})
                    vocab.add_provisional(entry); vocab.save()
                    proposed_new += 1
                    code = entry.code
                if code is None:
                    flagged = True; unmapped += 1
                    reasons.append(f"normalize: {facet_name} label unmapped — {facet.label!r}")
                    continue
            # resolve validated-ness of the chosen code
            chosen = vocab.entries.get(code)
            if chosen is None or chosen.status != "validated":
                all_validated = False
            new_facet = facet.model_copy(update={"code": code})
            update_facets[facet_name] = new_facet
            coded_any = True
            fields_coded += 1

        if coded_any:
            claims_coded += 1
        upd = dict(update_facets)
        upd["code_status"] = "validated" if (coded_any and all_validated) else "provisional"
        if flagged:
            upd["needs_review"] = True
            upd["review_reasons"] = sorted(set(reasons))
            needs_review += 1
        claim = claim.model_copy(update=upd)
        write_node(claim, cf)

    return {"claims_coded": claims_coded, "fields_coded": fields_coded,
            "proposed_new": proposed_new, "unmapped": unmapped, "needs_review": needs_review}
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/python -m pytest tests/test_normalize_run.py -v`
Expected: PASS (3 passed).

- [ ] **Step 5: Commit**

```bash
git add src/living_evidence/tools/pipeline/normalize_run.py tests/test_normalize_run.py
git commit -m "feat(normalize): run_normalize pipeline (pre-filter, propose-new, fail-open)"
```

---

### Task 6: Ledger `normalize` phase + `normalize` CLI command

**Files:**
- Modify: `src/living_evidence/tools/state/ledger.py`
- Modify: `src/living_evidence/tools/schema/cli.py`
- Test: `tests/test_ledger_normalize.py` (create)

**Interfaces:**
- Consumes: `run_normalize` (Task 5), `OpenRouterFieldNormalizer` (Task 4).
- Produces: `record_normalize(state, result, now)`; `"normalize"` in `PHASES`; CLI `normalize --store --config`.

- [ ] **Step 1: Write the failing test**

```python
from living_evidence.tools.state.ledger import (
    new_state, set_protocol, record_run, record_extract, record_normalize, next_action, PHASES,
)
from tests.test_state_ledger import _protocol   # reuse the helper

NOW = "2026-06-18T00:00:00+00:00"


def test_normalize_in_phases_and_recorded():
    assert "normalize" in PHASES
    s = new_state("store", now=NOW)
    set_protocol(s, _protocol(), now=NOW)
    record_run(s, {"accepted": 2, "queued": 0, "rejected": 0, "total": 2, "trials": 0}, now=NOW)
    record_extract(s, {"studies_extracted": 2, "claims": 5, "flagged_claims": 0,
                       "needs_fulltext": [], "pmc_errors": []}, now=NOW)
    record_normalize(s, {"claims_coded": 5, "fields_coded": 18, "proposed_new": 2,
                         "unmapped": 1, "needs_review": 1}, now=NOW)
    assert s.phases["normalize"].counts["fields_coded"] == 18
    assert any(e.kind == "normalize" for e in s.lineage)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/python -m pytest tests/test_ledger_normalize.py -v`
Expected: FAIL (`record_normalize` import error / `"normalize"` not in PHASES).

- [ ] **Step 3: Implement the ledger phase + CLI command**

In `src/living_evidence/tools/state/ledger.py`:

Change the `PHASES` tuple (currently `("find", "digest", "gate", "judge", "extract")`) to:

```python
PHASES = ("find", "digest", "gate", "judge", "extract", "normalize", "aggregate")
```

Add after `record_extract`:

```python
def record_normalize(state: ProjectState, result: dict, now: str) -> None:
    """Map a run_normalize result onto the normalize phase."""
    state.phases["normalize"] = PhaseState(
        status=PhaseStatus.done,
        counts={k: result.get(k, 0) for k in
                ("claims_coded", "fields_coded", "proposed_new", "unmapped", "needs_review")},
        last_run=now)
    state.lineage.append(LineageEvent(date=now, kind="normalize", detail=json.dumps(result)))
    state.updated = now
```

In `src/living_evidence/tools/schema/cli.py`, add a subparser after the `extract` one (after line 61):

```python
    p_normalize = sub.add_parser("normalize", help="assign canonical codes to claim facets")
    p_normalize.add_argument("--store", required=True)
    p_normalize.add_argument("--config", default="config.json")
```

And a dispatch block, modeled on the `extract` dispatch (insert after the extract dispatch block, before `review-ui`):

```python
    if args.command == "normalize":
        from living_evidence.tools.pipeline.normalize_run import run_normalize
        from living_evidence.tools.state.io import load_state, save_state
        from living_evidence.tools.state.ledger import record_normalize
        cfg = json.loads(Path(args.config).read_text(encoding="utf-8")) if Path(args.config).exists() else {}
        api_key = cfg.get("openrouter_api_key")
        if not api_key:
            print(json.dumps({"error": "openrouter_api_key not set; normalization needs an LLM backend"}))
            return 1
        from living_evidence.agent.openrouter_normalizer import OpenRouterFieldNormalizer
        nz = cfg.get("normalize", {})
        normalizer = OpenRouterFieldNormalizer(
            api_key, nz.get("model", "anthropic/claude-sonnet-4.6"))
        result = run_normalize(args.store, normalizer)
        state_path = Path(args.store) / "state.json"
        if state_path.exists():
            state = load_state(args.store)
            record_normalize(state, result, now=_now())
            save_state(state, args.store)
        print(json.dumps(result))
        return 0
```

> Note: confirm the exact import names for `load_state`/`save_state` against the `extract` dispatch block already in this file (lines ~269-324) and mirror them verbatim — use whatever that block uses.

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/python -m pytest tests/test_ledger_normalize.py -v`
Expected: PASS (1 passed). Also run `.venv/bin/python -m living_evidence.tools.schema.cli normalize --help` and confirm it prints usage (no crash).

- [ ] **Step 5: Commit**

```bash
git add src/living_evidence/tools/state/ledger.py src/living_evidence/tools/schema/cli.py tests/test_ledger_normalize.py
git commit -m "feat(normalize): ledger normalize phase + `normalize` CLI command"
```

---

### Task 7: Overlay carries facet-code confirmations (test-only proof)

**Files:**
- Test: `tests/test_overlay_code_confirmation.py` (create)

**Interfaces:**
- Consumes: `apply_to_claim`/`Overlay` (`tools/review/overlay.py`), `Claim`/`Facet`.
- Produces: nothing new — proves the existing `field_corrections` mechanism applies a `"<facet>.code"` correction to `Facet.code` via `_set_path`. If the test fails, the overlay needs a fix; if it passes, the mechanism is confirmed for Tier 1.

- [ ] **Step 1: Write the test (expected GREEN against existing code)**

```python
from living_evidence.tools.review.overlay import Overlay, apply_to_claim
from living_evidence.tools.schema.models import Claim, Facet


def _claim():
    return Claim(claim_id="c_1", study_id="s_1", frame="PICO",
                 intervention=Facet(label="GLP-1 RA"), outcome=Facet(label="MACE-ish"),
                 population=Facet(label="T2D"), content_key="ck_1")


def test_code_correction_sets_facet_code():
    ov = Overlay.from_dict({"claims": {"ck_1": {
        "field_corrections": {"outcome.code": {"value": "MACE", "note": "confirmed per Table"}}}}})
    out, _ = apply_to_claim(_claim(), ov)
    assert out.outcome.code == "MACE"
    assert any("outcome.code" in r for r in out.review_reasons)


def test_code_correction_with_approve_verdict():
    ov = Overlay.from_dict({"claims": {"ck_1": {
        "verdict": "approve",
        "field_corrections": {"intervention.code": {"value": "glp1-ra"}}}}})
    out, verdict = apply_to_claim(_claim(), ov)
    assert out.intervention.code == "glp1-ra"
    assert verdict == "approve"
    assert out.needs_review is False
```

- [ ] **Step 2: Run the test**

Run: `.venv/bin/python -m pytest tests/test_overlay_code_confirmation.py -v`
Expected: PASS (2 passed) — `_set_path("outcome.code", "MACE")` does `setattr(claim.outcome, "code", "MACE")`.
If it FAILS, STOP: report that the overlay needs a code-correction path (the controller will add a task); do not paper over it.

- [ ] **Step 3: Commit**

```bash
git add tests/test_overlay_code_confirmation.py
git commit -m "test(review): overlay applies facet-code confirmations via field_corrections"
```

---

### Task 8: Review UI surfaces codes + emits code confirmations

**Files:**
- Modify: `src/living_evidence/tools/review/generate.py`
- Modify: `src/living_evidence/tools/review/template.html`
- Test: `tests/test_review_generate_codes.py` (create)

**Interfaces:**
- Consumes: `_facet`/`_claim_payload`/`generate_review_html` (`generate.py`).
- Produces: each facet payload carries `code`; the claim payload carries `code_status`. Template renders the code + a confirm/override control that adds `field_corrections["<facet>.code"] = {"value": <code>}` to the exported review (structured, not `raw`).

- [ ] **Step 1: Write the failing test**

```python
from pathlib import Path
from living_evidence.tools.review.generate import generate_review_html
from living_evidence.tools.schema.mdio import write_node
from living_evidence.tools.schema.models import Claim, Facet, Study, VenueType


def test_payload_carries_facet_code_and_code_status(tmp_path):
    (tmp_path / "studies").mkdir(); (tmp_path / "claims").mkdir(); (tmp_path / "fulltext").mkdir()
    write_node(Study(study_id="s_1", venue_type=VenueType.peer_reviewed_journal,
                     study_type="primary", title="T", body="x"), tmp_path / "studies" / "s_1.json")
    write_node(Claim(claim_id="c_1", study_id="s_1", frame="PICO",
                     intervention=Facet(label="GLP-1 RA", code="glp1-ra"),
                     outcome=Facet(label="MACE", code="MACE"),
                     population=Facet(label="T2D", code="t2d"),
                     code_status="validated", content_key="ck_1"),
               tmp_path / "claims" / "c_1.json")
    out = generate_review_html(tmp_path, "demo")
    html = out.read_text(encoding="utf-8")
    assert '"code": "MACE"' in html or '"code":"MACE"' in html
    assert '"code": "glp1-ra"' in html or '"code":"glp1-ra"' in html
    assert '"code_status": "validated"' in html or '"code_status":"validated"' in html
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/python -m pytest tests/test_review_generate_codes.py -v`
Expected: FAIL (`_facet` payload omits `code`).

- [ ] **Step 3: Extend generate.py payload**

In `src/living_evidence/tools/review/generate.py`, change `_facet` (the helper that returns `{"label","quote","confidence"}`) to include the code:

```python
def _facet(f) -> dict | None:
    if f is None:
        return None
    return {"label": f.label, "quote": f.quote, "confidence": f.confidence, "code": f.code}
```

In `_claim_payload`, add `code_status` to the returned dict (alongside the existing keys):

```python
        "code_status": c.code_status,
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/python -m pytest tests/test_review_generate_codes.py -v`
Expected: PASS (1 passed).

- [ ] **Step 5: Add the template render + confirm control**

In `src/living_evidence/tools/review/template.html`, find the per-facet render (search for where `intervention`/`outcome` facet `.label` is shown in the claim render — the same site Task 10 of the Tier-1 schema work bound to, around the `cl` claim element). For each facet, after its label, render the code + a confirm/override input. Bind to the file's REAL element variables (open the file; the claim element was `cl`). Add, per facet rendered:

```javascript
      // canonical code chip + override (facetName is "intervention"/"comparator"/"outcome"/"population")
      function codeControl(facetName, facet) {
        const wrap = document.createElement("span");
        wrap.className = "codechip";
        const code = facet && facet.code;
        wrap.innerHTML = `<span class="muted"> code: </span>` +
          `<input class="codeinput" data-facet="${facetName}" value="${code || ''}" placeholder="(uncoded)">`;
        return wrap;
      }
```

Append `codeControl(name, facet)` next to each facet's label element in the existing facet-render loop. Then, in the export handler (search for where the review export object's `field_corrections` is assembled per claim), include any non-empty code input as a structured correction:

```javascript
      // when building a claim's review export entry:
      el.querySelectorAll('.codeinput').forEach(inp => {
        const v = inp.value.trim();
        const orig = (claim[inp.dataset.facet] || {}).code || '';
        if (v && v !== orig) {
          entry.field_corrections = entry.field_corrections || {};
          entry.field_corrections[inp.dataset.facet + '.code'] = { value: v };
        }
      });
```

> Bind `el`, `entry`, and `claim` to the template's ACTUAL variables in the export handler — open the file and match the existing field-correction assembly. The fixed contract: a changed code input becomes `field_corrections["<facet>.code"] = {"value": <code>}` (structured `value`, never `raw`).

- [ ] **Step 6: Regenerate against the live store + structural check**

```bash
.venv/bin/python -m living_evidence.tools.schema.cli review-ui --store stores/glp1-cancer
```
Confirm the generated HTML contains `codeinput` and the facet payloads carry `"code"`. Note in the report whether you visually confirmed in a browser or only structurally.

- [ ] **Step 7: Commit**

```bash
git add src/living_evidence/tools/review/generate.py src/living_evidence/tools/review/template.html tests/test_review_generate_codes.py
git commit -m "feat(review): surface canonical codes + code-confirm control in the validation UI"
```

---

### Task 9: CanonicalQuestion rollup

**Files:**
- Create: `src/living_evidence/tools/canonical/__init__.py` (empty)
- Create: `src/living_evidence/tools/canonical/rollup.py`
- Test: `tests/test_canonical_rollup.py` (create)

**Interfaces:**
- Consumes: `read_node`/`write_node`, `Claim`/`Study`/`CanonicalQuestion`/`QuestionKey`/`StudySystem`, `Vocab` (Task 2).
- Produces: `build_canonical_questions(store_dir, vocab_root=None, hierarchical=False) -> dict` writing `canonical_question/q_*.json`; returns `{questions, provisional, hierarchical}`. `question_id = "q_" + sha1(pop|int|comp|outcome|system codes)[:12]`. A claim with no `outcome.code` is skipped (uncoded → not aggregatable). `status="validated"` iff every contributing claim's `code_status=="validated"`. With `hierarchical=True`, also emit one coarser question per outcome `broader` code, whose `answered_by` unions the narrower codes' claims.

- [ ] **Step 1: Write the failing test**

```python
import json
from pathlib import Path
from living_evidence.tools.canonical.rollup import build_canonical_questions
from living_evidence.tools.schema.mdio import read_node, write_node
from living_evidence.tools.schema.models import Claim, Facet, Study, VenueType


def _setup(tmp_path):
    (tmp_path / "studies").mkdir(); (tmp_path / "claims").mkdir()
    vroot = tmp_path / "vocab"; vroot.mkdir()
    (vroot / "outcomes.json").write_text(
        '[{"code":"MACE","label":"MACE","broader":["ctcae-cardiac-ge2"],"status":"validated"},'
        '{"code":"ctcae-cardiac-ge2","label":"CTCAE cardiac","status":"validated"}]', encoding="utf-8")
    for d in ("interventions","populations","comparators"):
        (vroot / f"{d}.json").write_text("[]", encoding="utf-8")
    write_node(Study(study_id="s_1", venue_type=VenueType.peer_reviewed_journal, study_system="human"),
               tmp_path / "studies" / "s_1.json")
    return tmp_path, vroot


def _coded_claim(cid, ocode):
    return Claim(claim_id=cid, study_id="s_1", frame="PICO",
                 intervention=Facet(label="GLP-1 RA", code="glp1-ra"),
                 outcome=Facet(label="o", code=ocode),
                 population=Facet(label="T2D", code="t2d"),
                 comparator=Facet(label="non-user", code="non-user"),
                 code_status="validated", content_key="ck_"+cid)


def test_groups_claims_by_codes(tmp_path):
    store, vroot = _setup(tmp_path)
    # two claims, same codes -> one question with 2 answered_by
    write_node(_coded_claim("c_1", "MACE"), store / "claims" / "c_1.json")
    write_node(_coded_claim("c_2", "MACE"), store / "claims" / "c_2.json")
    write_node(_coded_claim("c_3", "ctcae-cardiac-ge2"), store / "claims" / "c_3.json")
    res = build_canonical_questions(store, vocab_root=vroot)
    qs = [read_node(p) for p in sorted((store / "canonical_question").glob("q_*.json"))]
    assert res["questions"] == 2
    mace = next(q for q in qs if q.key.outcome == "MACE")
    assert sorted(mace.answered_by) == ["c_1", "c_2"]
    assert mace.status == "validated"


def test_skips_uncoded_outcome(tmp_path):
    store, vroot = _setup(tmp_path)
    write_node(_coded_claim("c_1", "MACE"), store / "claims" / "c_1.json")
    bad = _coded_claim("c_2", "MACE").model_copy(update={"outcome": Facet(label="o", code=None)})
    write_node(bad, store / "claims" / "c_2.json")
    res = build_canonical_questions(store, vocab_root=vroot)
    mace = next(read_node(p) for p in (store / "canonical_question").glob("q_*.json"))
    assert mace.answered_by == ["c_1"]


def test_hierarchical_rollup_unions_narrower(tmp_path):
    store, vroot = _setup(tmp_path)
    write_node(_coded_claim("c_1", "MACE"), store / "claims" / "c_1.json")
    write_node(_coded_claim("c_2", "ctcae-cardiac-ge2"), store / "claims" / "c_2.json")
    build_canonical_questions(store, vocab_root=vroot, hierarchical=True)
    qs = [read_node(p) for p in (store / "canonical_question").glob("q_*.json")]
    broad = next(q for q in qs if q.key.outcome == "ctcae-cardiac-ge2")
    # broader question's answered_by unions its own claim + MACE (a narrower code)
    assert sorted(broad.answered_by) == ["c_1", "c_2"]
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/python -m pytest tests/test_canonical_rollup.py -v`
Expected: FAIL (module not found).

- [ ] **Step 3: Implement rollup.py + package init**

Create `src/living_evidence/tools/canonical/__init__.py` empty.

Create `src/living_evidence/tools/canonical/rollup.py`:

```python
"""Aggregate coded claims into CanonicalQuestion nodes (the dashboard grain).

Groups claims by their facet codes into QuestionKey -> CanonicalQuestion, one
node per distinct (population, intervention, comparator, outcome, study_system).
Uncoded-outcome claims are skipped (not aggregatable). A question is 'validated'
iff every contributing claim is code_status='validated'. Optional hierarchical
roll-up emits a coarser question per outcome 'broader' code, unioning the claims
of its 'narrower' codes (distinct codes stay distinct; this is an added view).
"""
from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from pathlib import Path

from living_evidence.tools.normalize.vocab import Vocab
from living_evidence.tools.schema.mdio import read_node, write_node
from living_evidence.tools.schema.models import CanonicalQuestion, QuestionKey, StudySystem


def _qid(pop, intv, comp, outcome, system) -> str:
    seed = "|".join([pop or "", intv or "", comp or "", outcome or "", system])
    return "q_" + hashlib.sha1(seed.encode()).hexdigest()[:12]


def build_canonical_questions(store_dir, vocab_root: Path | None = None,
                              hierarchical: bool = False) -> dict:
    store = Path(store_dir)
    out_dir = store / "canonical_question"
    out_dir.mkdir(parents=True, exist_ok=True)

    study_system: dict[str, str] = {}
    for sf in (store / "studies").glob("s_*.json"):
        s = read_node(sf)
        study_system[s.study_id] = (s.study_system.value if s.study_system else "human")

    # group: key tuple -> {claim_ids, all_validated}
    groups: dict[tuple, dict] = defaultdict(lambda: {"claims": [], "validated": True})
    outcome_codes_seen: dict[str, set[str]] = defaultdict(set)  # outcome_code -> claim_ids

    for cf in sorted((store / "claims").glob("c_*.json")):
        c = read_node(cf)
        ocode = c.outcome.code if c.outcome else None
        if not ocode:
            continue
        system = study_system.get(c.study_id, "human")
        pop = c.population.code if c.population else None
        intv = c.intervention.code if c.intervention else None
        comp = c.comparator.code if c.comparator else None
        key = (pop, intv, comp, ocode, system)
        g = groups[key]
        g["claims"].append(c.claim_id)
        if c.code_status != "validated":
            g["validated"] = False
        outcome_codes_seen[ocode].add(c.claim_id)

    def _write(key, claim_ids, validated) -> None:
        pop, intv, comp, ocode, system = key
        qid = _qid(pop, intv, comp, ocode, system)
        q = CanonicalQuestion(
            question_id=qid,
            key=QuestionKey(population=pop, intervention=intv, comparator=comp,
                            outcome=ocode, study_system=StudySystem(system)),
            label=f"{intv or '?'} vs {comp or '?'} → {ocode} in {pop or '?'} [{system}]",
            status="validated" if validated else "provisional",
            answered_by=sorted(set(claim_ids)))
        write_node(q, out_dir / f"{qid}.json")

    written = provisional = 0
    for key, g in groups.items():
        _write(key, g["claims"], g["validated"])
        written += 1
        if not g["validated"]:
            provisional += 1

    if hierarchical:
        outcomes_vocab = Vocab.load("outcomes", root=vocab_root)
        # for each existing group, also emit a broader-outcome question unioning narrower claims
        broadened: dict[tuple, dict] = defaultdict(lambda: {"claims": [], "validated": True})
        for key, g in groups.items():
            pop, intv, comp, ocode, system = key
            entry = outcomes_vocab.entries.get(ocode)
            broaders = entry.broader if entry else []
            # include the broader code's own claims + this narrower group's claims
            for bcode in broaders:
                bkey = (pop, intv, comp, bcode, system)
                bg = broadened[bkey]
                bg["claims"].extend(g["claims"])
                bg["claims"].extend(outcome_codes_seen.get(bcode, set()))
                if not g["validated"]:
                    bg["validated"] = False
        for bkey, bg in broadened.items():
            _write(bkey, bg["claims"], bg["validated"])

    return {"questions": written, "provisional": provisional, "hierarchical": hierarchical}
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/python -m pytest tests/test_canonical_rollup.py -v`
Expected: PASS (3 passed).

- [ ] **Step 5: Commit**

```bash
git add src/living_evidence/tools/canonical/__init__.py src/living_evidence/tools/canonical/rollup.py tests/test_canonical_rollup.py
git commit -m "feat(canonical): CanonicalQuestion rollup (codes -> questions, optional hierarchy)"
```

---

### Task 10: `canonicalize` CLI + ledger `aggregate` phase

**Files:**
- Modify: `src/living_evidence/tools/state/ledger.py`
- Modify: `src/living_evidence/tools/schema/cli.py`
- Test: `tests/test_ledger_aggregate.py` (create)

**Interfaces:**
- Consumes: `build_canonical_questions` (Task 9). `"aggregate"` already added to PHASES in Task 6.
- Produces: `record_aggregate(state, result, now)`; CLI `canonicalize --store [--hierarchical]`.

- [ ] **Step 1: Write the failing test**

```python
from living_evidence.tools.state.ledger import new_state, record_aggregate

NOW = "2026-06-18T00:00:00+00:00"


def test_record_aggregate():
    s = new_state("store", now=NOW)
    record_aggregate(s, {"questions": 7, "provisional": 2, "hierarchical": False}, now=NOW)
    assert s.phases["aggregate"].counts["questions"] == 7
    assert any(e.kind == "aggregate" for e in s.lineage)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/python -m pytest tests/test_ledger_aggregate.py -v`
Expected: FAIL (`record_aggregate` import error).

- [ ] **Step 3: Implement**

In `ledger.py`, add after `record_normalize`:

```python
def record_aggregate(state: ProjectState, result: dict, now: str) -> None:
    """Map a build_canonical_questions result onto the aggregate phase."""
    state.phases["aggregate"] = PhaseState(
        status=PhaseStatus.done,
        counts={k: int(result.get(k, 0)) for k in ("questions", "provisional")},
        last_run=now)
    state.lineage.append(LineageEvent(date=now, kind="aggregate", detail=json.dumps(result)))
    state.updated = now
```

In `cli.py`, add the subparser (after `normalize`):

```python
    p_canon = sub.add_parser("canonicalize", help="roll coded claims into CanonicalQuestions")
    p_canon.add_argument("--store", required=True)
    p_canon.add_argument("--hierarchical", action="store_true")
```

And the dispatch block (after the `normalize` dispatch):

```python
    if args.command == "canonicalize":
        from living_evidence.tools.canonical.rollup import build_canonical_questions
        from living_evidence.tools.state.io import load_state, save_state
        from living_evidence.tools.state.ledger import record_aggregate
        result = build_canonical_questions(args.store, hierarchical=args.hierarchical)
        state_path = Path(args.store) / "state.json"
        if state_path.exists():
            state = load_state(args.store)
            record_aggregate(state, result, now=_now())
            save_state(state, args.store)
        print(json.dumps(result))
        return 0
```

> Mirror the `load_state`/`save_state` import names from the existing `extract` dispatch verbatim.

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/python -m pytest tests/test_ledger_aggregate.py -v`
Expected: PASS. Also `.venv/bin/python -m living_evidence.tools.schema.cli canonicalize --help` prints usage.

- [ ] **Step 5: Commit**

```bash
git add src/living_evidence/tools/state/ledger.py src/living_evidence/tools/schema/cli.py tests/test_ledger_aggregate.py
git commit -m "feat(canonical): canonicalize CLI + ledger aggregate phase"
```

---

### Task 11: Vocab seeding bootstrap

**Files:**
- Create: `src/living_evidence/tools/normalize/seed.py`
- Test: `tests/test_normalize_seed.py` (create)

**Interfaces:**
- Consumes: `Vocab`/`VocabEntry` (Task 2), `read_node` (claims).
- Produces: `collect_labels(store_dir) -> dict[str, list[str]]` (dimension → distinct facet labels across claims, excluding `(unspecified)`); `seed_vocab(store_dir, clusterer, vocab_root=None) -> dict` where `clusterer(labels: list[str], dimension: str) -> list[VocabEntry]` proposes entries; merges them as `provisional` into the dimension vocab (dedup by code, never overwriting an existing `validated` entry) and saves. Returns `{dimension: added_count}`.

- [ ] **Step 1: Write the failing test**

```python
from pathlib import Path
from living_evidence.tools.normalize.seed import collect_labels, seed_vocab
from living_evidence.tools.normalize.vocab import Vocab, VocabEntry
from living_evidence.tools.schema.mdio import write_node
from living_evidence.tools.schema.models import Claim, Facet


def _store(tmp_path):
    (tmp_path / "claims").mkdir()
    vroot = tmp_path / "vocab"; vroot.mkdir()
    for d in ("outcomes","interventions","populations","comparators"):
        (vroot / f"{d}.json").write_text("[]", encoding="utf-8")
    write_node(Claim(claim_id="c_1", study_id="s_1", frame="PICO",
                     intervention=Facet(label="GLP-1 RA"), outcome=Facet(label="MACE"),
                     population=Facet(label="T2D")), tmp_path / "claims" / "c_1.json")
    write_node(Claim(claim_id="c_2", study_id="s_1", frame="PICO",
                     intervention=Facet(label="GLP-1 RA"), outcome=Facet(label="(unspecified)"),
                     population=Facet(label="T2D")), tmp_path / "claims" / "c_2.json")
    return tmp_path, vroot


def test_collect_labels_distinct_excludes_placeholder(tmp_path):
    store, _ = _store(tmp_path)
    labels = collect_labels(store)
    assert labels["outcomes"] == ["MACE"]                 # (unspecified) excluded
    assert labels["interventions"] == ["GLP-1 RA"]        # distinct (deduped)
    assert sorted(labels["populations"]) == ["T2D"]


def test_seed_merges_provisional_without_clobbering(tmp_path):
    store, vroot = _store(tmp_path)
    # pre-seed a validated outcome that must NOT be overwritten
    v = Vocab.load("outcomes", root=vroot)
    v.add_provisional(VocabEntry(code="MACE", label="MACE", status="validated")); v.save()

    def clusterer(labels, dimension):
        return [VocabEntry(code=l.lower().replace(" ", "-"), label=l, synonyms=[l]) for l in labels]

    res = seed_vocab(store, clusterer, vocab_root=vroot)
    out = Vocab.load("outcomes", root=vroot)
    assert out.entries["MACE"].status == "validated"      # untouched
    assert res["interventions"] >= 1
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/python -m pytest tests/test_normalize_seed.py -v`
Expected: FAIL (module not found).

- [ ] **Step 3: Implement seed.py**

```python
"""Bootstrap vocabulary from a store's existing claims.

collect_labels gathers the distinct facet labels per dimension; seed_vocab hands
them to a clusterer (an LLM in production, a fake in tests) that proposes
VocabEntry objects, then merges them as 'provisional' into the dimension files
WITHOUT clobbering any existing entry (a validated curated entry always wins).
"""
from __future__ import annotations

from pathlib import Path

from living_evidence.tools.normalize.vocab import Vocab, VocabEntry
from living_evidence.tools.schema.mdio import read_node

_FACET_DIMENSION = {"population": "populations", "intervention": "interventions",
                    "comparator": "comparators", "outcome": "outcomes"}
_PLACEHOLDER = "(unspecified)"


def collect_labels(store_dir) -> dict[str, list[str]]:
    store = Path(store_dir)
    acc: dict[str, list[str]] = {d: [] for d in _FACET_DIMENSION.values()}
    seen: dict[str, set[str]] = {d: set() for d in _FACET_DIMENSION.values()}
    for cf in sorted((store / "claims").glob("c_*.json")):
        c = read_node(cf)
        for facet_name, dim in _FACET_DIMENSION.items():
            f = getattr(c, facet_name)
            if not f or not f.label or f.label == _PLACEHOLDER:
                continue
            if f.label not in seen[dim]:
                seen[dim].add(f.label)
                acc[dim].append(f.label)
    return acc


def seed_vocab(store_dir, clusterer, vocab_root: Path | None = None) -> dict:
    labels = collect_labels(store_dir)
    added: dict[str, int] = {}
    for dim, labs in labels.items():
        if not labs:
            added[dim] = 0
            continue
        vocab = Vocab.load(dim, root=vocab_root)
        n = 0
        for entry in clusterer(labs, dim):
            if entry.code in vocab.entries:          # never clobber an existing entry
                continue
            entry.status = "provisional"
            vocab.add_provisional(entry)
            n += 1
        vocab.save()
        added[dim] = n
    return added
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/python -m pytest tests/test_normalize_seed.py -v`
Expected: PASS (2 passed).

- [ ] **Step 5: Commit**

```bash
git add src/living_evidence/tools/normalize/seed.py tests/test_normalize_seed.py
git commit -m "feat(normalize): vocab seeding bootstrap (collect labels, merge provisional)"
```

---

### Task 12: Back-compat + full-suite gate

**Files:**
- Test: `tests/test_normalize_backcompat.py` (create)

- [ ] **Step 1: Write the back-compat test**

```python
import json
from pathlib import Path
from living_evidence.tools.schema.mdio import read_node


def test_legacy_claim_without_code_fields_loads(tmp_path):
    legacy = {"node_type": "claim", "claim_id": "c_old", "study_id": "s_old", "frame": "PICO",
              "intervention": {"label": "GLP-1 RA"}, "outcome": {"label": "MACE"},
              "population": {"label": "T2D"}}
    p = tmp_path / "c_old.json"; p.write_text(json.dumps(legacy), encoding="utf-8")
    c = read_node(p)
    assert c.codes == {}
    assert c.code_status is None
    assert c.outcome_components == []
    assert c.outcome.code is None
```

- [ ] **Step 2: Run the back-compat test**

Run: `.venv/bin/python -m pytest tests/test_normalize_backcompat.py -v`
Expected: PASS (1 passed).

- [ ] **Step 3: Run the FULL suite**

Run: `.venv/bin/python -m pytest -q`
Expected: PASS — 279 prior + the new tests, zero failures. If a prior test asserted the exact `_facet` payload shape, update it for the additive `code` key (note it in the report).

- [ ] **Step 4: Commit**

```bash
git add tests/test_normalize_backcompat.py
git commit -m "test(normalize): canonical-coding back-compat (legacy claims load; code fields default)"
```

---

## Self-Review

**1. Spec coverage (spec §→tasks):**
- §1 vocab store (hybrid, synonyms, crosswalk, composite, broader/narrower, provisional/validated) → Task 2. ✓
- §2 what gets coded (Tier-1 = 4 PICO facets) → Task 5. Validate-only + free-text lists explicitly Tier 2 (out of scope). ✓
- §3 schema deltas (Claim.codes/code_status/outcome_components; Facet.code reuse) → Task 1. ✓
- §4 normalizer (Protocol+Fake, OpenRouter, fail-OPEN, synonym pre-filter, propose-new) → Tasks 3, 4, 5. ✓
- §5 phase/CLI/ledger (normalize) → Task 6; (canonicalize/aggregate) → Task 10. ✓
- §6 review + persistence (UI code surfacing; overlay code confirmation via field_corrections) → Tasks 7, 8. ✓
- §7 aggregation (CanonicalQuestion rollup; provisional gating; optional hierarchical roll-up) → Task 9. ✓
- §8 seeding bootstrap → Task 11. ✓
- §9 tiering: Tier-1 set built; Tier-2 explicitly excluded. ✓
- Back-compat (Global Constraint) → Task 12. ✓

**2. Placeholder scan:** No "TBD"/"handle edge cases". Two template-binding notes (Task 8) and two `load_state`/`save_state` "mirror the extract dispatch verbatim" notes (Tasks 6, 10) are explicit "match the existing real names" instructions with the fixed contract stated — acceptable because the tested contract (payload keys; ledger record fns) is fully specified; only the existing import/element names are environment-specific and the engineer is told exactly which existing block to copy.

**3. Type consistency:** Names agree across tasks — `Vocab.match`/`.codes`/`.add_provisional`/`.save`, `VocabEntry` fields, `FieldNormalizer.normalize(label, dimension, vocab) -> {code, confidence, proposed_new}`, `run_normalize(store, normalizer, vocab_root)`, `record_normalize`/`record_aggregate`, `build_canonical_questions(store, vocab_root, hierarchical)`, `field_corrections["<facet>.code"] = {"value": code}`. `QuestionKey.study_system` is built from the claim's study `study_system` (default "human"); `StudySystem(system)` coerces the string. `PHASES` gains `"normalize"` and `"aggregate"` in Task 6 (both used by Tasks 6/10). `_FACET_DIMENSION` map is defined identically in `normalize_run.py` and `seed.py` (small, intentional duplication across two files that change independently — acceptable per DRY/locality).
</content>
