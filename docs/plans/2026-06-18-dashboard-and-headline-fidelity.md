# P4 Dashboard + Headline-Fidelity (A1+A2) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Ship A2 (headline-vs-full-text fidelity: a new `fidelity` phase + LLM judge that flags title/abstract overclaim) and A1 (a single self-contained `dashboard.html` rendering the mismatch clusters/distance map plus the fidelity results as its 4th tab).

**Architecture:** Same two-layer pattern as the rest of the repo. `tools/` holds framework-agnostic Python (Protocol + Fake + pipeline + deterministic dashboard builder); `agent/` holds the swappable OpenRouter judge with an injected `post`. A2 produces `fidelity/map.json`; A1's dashboard reads it + `mismatch/map.json` + the store and splices a JSON payload into a committed `template.html` (exactly like `tools/review/generate.py`). All new schema fields optional → JSON back-compat. Fail-open (judge outage → `unjudged`) and fail-soft (dangling store refs never crash).

**Tech Stack:** Python 3.11, pydantic v2, pytest, stdlib `urllib` via injected `post` for OpenRouter, vanilla JS/CSS in the dashboard template (no external network).

## Global Constraints

- Repo: `~/workspace/living-evidence`; venv at `.venv`; run tests with `.venv/bin/python -m pytest`. Currently 343 tests, tip `5637946`.
- Solo workflow: commit directly to the working branch; no PRs.
- All new schema fields MUST be optional/defaulted (old JSON nodes load unchanged).
- Fail-OPEN judge: a `FidelityUnreachable` (or judge returning `None`) leaves the study `unjudged`, never drops it.
- Fail-SOFT pipeline + dashboard: a dangling/unloadable claim or missing artifact is recorded/notice'd, never raises.
- Verdict vocabulary (per-headline-claim): `supported | overclaim | unsupported | caveat_omitted`. Study rollup = worst present, ordering `unsupported > overclaim > caveat_omitted > supported`; `unjudged` when nothing to compare or judge unreachable.
- Dashboard is ONE self-contained file: inline CSS+JS, zero `http(s)://` resource references, no server. Data injected into a `__DATA__` token in a committed `template.html` (mirror `tools/review/template.html` + `generate.py`).
- Dashboard is a render, NOT a ledger phase (like `review-ui`). `fidelity` IS a ledger phase.
- Two spaces between sentences in prose/docstrings is not required for Python; follow existing repo style.

---

### Task 1: Schema — HeadlineClaim + HeadlineFidelity + Study.headline_fidelity

**Files:**
- Modify: `src/living_evidence/tools/schema/models.py` (add two models before `class Study`; add one field to `Study`)
- Test: `tests/test_headline_fidelity_models.py`

**Interfaces:**
- Produces: `HeadlineClaim`, `HeadlineFidelity` (pydantic models); `Study.headline_fidelity: HeadlineFidelity | None = None`.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_headline_fidelity_models.py
from living_evidence.tools.schema.models import (
    Study, HeadlineClaim, HeadlineFidelity, VenueType)


def test_headline_models_defaults_and_roundtrip():
    hc = HeadlineClaim(text="GLP-1 RAs reduce cancer risk", verdict="overclaim",
                       mapped_claim_ids=["c_1"], rationale="abstract drops the null CI")
    hf = HeadlineFidelity(verdict="overclaim", headline_claims=[hc], fetched="full-text")
    assert hf.source == "title+abstract"
    s = Study(study_id="s_x", venue_type=VenueType.journal, headline_fidelity=hf)
    dumped = s.model_dump(mode="json")
    again = Study.model_validate(dumped)
    assert again.headline_fidelity.verdict == "overclaim"
    assert again.headline_fidelity.headline_claims[0].mapped_claim_ids == ["c_1"]


def test_study_backcompat_without_fidelity_field():
    # an old node dict with no headline_fidelity key still loads
    s = Study(study_id="s_y", venue_type=VenueType.journal)
    assert s.headline_fidelity is None
    raw = s.model_dump(mode="json")
    raw.pop("headline_fidelity", None)
    assert Study.model_validate(raw).headline_fidelity is None
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/python -m pytest tests/test_headline_fidelity_models.py -q`
Expected: FAIL (ImportError: cannot import name 'HeadlineClaim').

- [ ] **Step 3: Add the models**

In `models.py`, add immediately before `class Study(BaseModel):`:

```python
class HeadlineClaim(BaseModel):
    text: str                                   # the headline assertion (stated/paraphrased)
    effect: str | None = None                   # effect the headline names, if any
    direction: str | None = None                # direction as the headline frames it
    population: str | None = None
    outcome: str | None = None
    mapped_claim_ids: list[str] = Field(default_factory=list)  # full-text claims bearing on it
    verdict: str | None = None                  # supported|overclaim|unsupported|caveat_omitted
    rationale: str | None = None


class HeadlineFidelity(BaseModel):
    verdict: str | None = None                  # study rollup; worst of headline_claims, or "unjudged"
    headline_claims: list[HeadlineClaim] = Field(default_factory=list)
    source: str = "title+abstract"
    fetched: str | None = None                  # provenance of compared claims: full-text|abstract|mixed|none
    judged_at: str | None = None
    note: str | None = None
```

In `class Study`, add after the `synthesis:` line:

```python
    headline_fidelity: HeadlineFidelity | None = None   # A2: title/abstract vs full-text claims
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/python -m pytest tests/test_headline_fidelity_models.py -q`
Expected: PASS (2 passed).

- [ ] **Step 5: Run the full suite (back-compat guard)**

Run: `.venv/bin/python -m pytest -q`
Expected: all prior tests still pass (345+ passed).

- [ ] **Step 6: Commit**

```bash
git add src/living_evidence/tools/schema/models.py tests/test_headline_fidelity_models.py
git commit -m "feat(schema): HeadlineClaim/HeadlineFidelity + Study.headline_fidelity (A2)"
```

---

### Task 2: Ledger — `fidelity` phase + `record_fidelity`

**Files:**
- Modify: `src/living_evidence/tools/state/ledger.py` (extend `PHASES`; add `record_fidelity`)
- Test: `tests/test_ledger_fidelity.py`

**Interfaces:**
- Consumes: `ProjectState`, `PhaseState`, `PhaseStatus`, `LineageEvent` (existing).
- Produces: `record_fidelity(state: ProjectState, result: dict, now: str) -> None`; `"fidelity"` in `PHASES` directly after `"extract"`.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_ledger_fidelity.py
from living_evidence.tools.state.ledger import (
    PHASES, new_state, record_fidelity, PhaseStatus)


def test_fidelity_in_phases_after_extract():
    assert "fidelity" in PHASES
    assert PHASES.index("fidelity") == PHASES.index("extract") + 1


def test_record_fidelity_sets_counts_and_lineage():
    st = new_state("/tmp/store", now="2026-06-18T00:00:00Z")
    record_fidelity(st, {"studies": 5, "overclaim": 2, "unsupported": 1,
                         "caveat_omitted": 1, "supported": 1, "unjudged": 0},
                    now="2026-06-18T01:00:00Z")
    ph = st.phases["fidelity"]
    assert ph.status == PhaseStatus.done
    assert ph.counts["overclaim"] == 2
    assert st.lineage[-1].kind == "fidelity"
    assert st.updated == "2026-06-18T01:00:00Z"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/python -m pytest tests/test_ledger_fidelity.py -q`
Expected: FAIL (ImportError record_fidelity / assertion on PHASES).

- [ ] **Step 3: Implement**

In `ledger.py`, change the `PHASES` line to:

```python
PHASES = ("find", "digest", "gate", "judge", "extract", "fidelity",
          "normalize", "aggregate", "mismatch")
```

Add after `record_extract`:

```python
def record_fidelity(state: ProjectState, result: dict, now: str) -> None:
    """Map a run_fidelity result onto the fidelity phase."""
    state.phases["fidelity"] = PhaseState(
        status=PhaseStatus.done,
        counts={k: int(result.get(k, 0)) for k in
                ("studies", "supported", "overclaim", "unsupported",
                 "caveat_omitted", "unjudged")},
        last_run=now)
    state.lineage.append(LineageEvent(date=now, kind="fidelity", detail=json.dumps(result)))
    state.updated = now
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/python -m pytest tests/test_ledger_fidelity.py -q`
Expected: PASS (2 passed).

- [ ] **Step 5: Run full suite**

Run: `.venv/bin/python -m pytest -q`
Expected: all pass. (Note: `new_state` already builds a `PhaseState` for every name in `PHASES`, so the new phase is auto-initialized — verify no existing test asserts an exact phase count that this breaks; if one does, update it.)

- [ ] **Step 6: Commit**

```bash
git add src/living_evidence/tools/state/ledger.py tests/test_ledger_fidelity.py
git commit -m "feat(ledger): fidelity phase + record_fidelity (A2)"
```

---

### Task 3: FidelityJudge Protocol + FakeFidelityJudge

**Files:**
- Create: `src/living_evidence/tools/fidelity/__init__.py` (empty)
- Create: `src/living_evidence/tools/fidelity/judge.py`
- Test: `tests/test_fidelity_judge.py`

**Interfaces:**
- Produces:
  - `FidelityUnreachable(RuntimeError)`
  - `FidelityJudge` Protocol: `judge(self, title: str, abstract: str, claims: list[dict]) -> dict | None` where the returned dict is `{"headline_claims": [ {text, effect?, direction?, population?, outcome?, mapped_claim_ids:[...], verdict, rationale}, ... ], "fetched": str|None}` (or `None` = unreachable, fail-open).
  - `FakeFidelityJudge(result: dict | None = None, raise_: bool = False)`.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_fidelity_judge.py
import pytest
from living_evidence.tools.fidelity.judge import (
    FidelityJudge, FakeFidelityJudge, FidelityUnreachable)


def test_fake_returns_configured_result():
    res = {"headline_claims": [{"text": "X reduces Y", "verdict": "overclaim",
                                "mapped_claim_ids": ["c_1"], "rationale": "drops CI"}],
           "fetched": "full-text"}
    j = FakeFidelityJudge(result=res)
    assert isinstance(j, FidelityJudge)
    assert j.judge("t", "a", [{"claim_id": "c_1"}]) == res


def test_fake_can_raise_unreachable():
    j = FakeFidelityJudge(raise_=True)
    with pytest.raises(FidelityUnreachable):
        j.judge("t", "a", [])


def test_fake_default_is_none():
    assert FakeFidelityJudge().judge("t", "a", []) is None
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/python -m pytest tests/test_fidelity_judge.py -q`
Expected: FAIL (module not found).

- [ ] **Step 3: Implement**

`src/living_evidence/tools/fidelity/__init__.py`: empty file.

`src/living_evidence/tools/fidelity/judge.py`:

```python
"""Headline-fidelity judge contract + offline fake.

Pluggable + fail-OPEN, mirroring tools/normalize/normalizer.py. The real LLM
backend lives in agent/openrouter_fidelity.py; tools/ sees only this Protocol.
A FidelityUnreachable (or a judge returning None) leaves the study unjudged
rather than dropping it.
"""
from __future__ import annotations

from typing import Protocol, runtime_checkable


class FidelityUnreachable(RuntimeError):
    """Raised when the fidelity backend cannot be reached (fail-open)."""


@runtime_checkable
class FidelityJudge(Protocol):
    def judge(self, title: str, abstract: str, claims: list[dict]) -> dict | None:
        """Compare the study's headline (title + abstract) against its full-text
        claims. Return {"headline_claims": [...], "fetched": str|None} or None
        when the backend is unreachable (fail-open)."""
        ...


class FakeFidelityJudge:
    """Test judge: returns a fixed result, or raises, or returns None."""

    def __init__(self, result: dict | None = None, raise_: bool = False):
        self._result = result
        self._raise = raise_

    def judge(self, title: str, abstract: str, claims: list[dict]) -> dict | None:
        if self._raise:
            raise FidelityUnreachable("fake raise")
        return self._result
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/python -m pytest tests/test_fidelity_judge.py -q`
Expected: PASS (3 passed).

- [ ] **Step 5: Commit**

```bash
git add src/living_evidence/tools/fidelity/ tests/test_fidelity_judge.py
git commit -m "feat(fidelity): FidelityJudge protocol + FakeFidelityJudge (A2)"
```

---

### Task 4: run_fidelity pipeline + artifact

**Files:**
- Create: `src/living_evidence/tools/fidelity/run.py`
- Test: `tests/test_fidelity_run.py`

**Interfaces:**
- Consumes: `FidelityJudge`/`FidelityUnreachable` (Task 3); `read_node`/`write_node` (mdio); `Study`, `HeadlineFidelity`, `HeadlineClaim` (Task 1).
- Produces:
  - `WORST_FIRST` ordering constant.
  - `rollup_verdict(verdicts: list[str | None]) -> str` (worst present; `"unjudged"` if empty/all-None).
  - `run_fidelity(store_dir, judge: FidelityJudge, now: str | None = None) -> dict` → summary `{studies, supported, overclaim, unsupported, caveat_omitted, unjudged}`. Writes each `study.headline_fidelity` back and writes `<store>/fidelity/map.json`.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_fidelity_run.py
import json
from pathlib import Path
from living_evidence.tools.schema.models import Study, Claim, Facet, Finding, VenueType
from living_evidence.tools.schema.mdio import write_node, read_node
from living_evidence.tools.fidelity.judge import FakeFidelityJudge
from living_evidence.tools.fidelity.run import run_fidelity, rollup_verdict


def _facet(label):
    return Facet(label=label)


def _mkstore(tmp_path):
    (tmp_path / "studies").mkdir()
    (tmp_path / "claims").mkdir()
    return tmp_path


def _study(sid, title="T", body="A"):
    return Study(study_id=sid, venue_type=VenueType.journal, title=title, body=body,
                 study_type="primary")


def _claim(cid, sid):
    return Claim(claim_id=cid, study_id=sid, frame="PICO",
                 intervention=_facet("glp1"), outcome=_facet("cancer"),
                 population=_facet("adults"), finding=Finding(effect="HR", value=0.8, ci=[0.7, 0.95]))


def test_rollup_orders_worst_first():
    assert rollup_verdict(["supported", "overclaim"]) == "overclaim"
    assert rollup_verdict(["overclaim", "unsupported"]) == "unsupported"
    assert rollup_verdict(["supported", "caveat_omitted"]) == "caveat_omitted"
    assert rollup_verdict([]) == "unjudged"
    assert rollup_verdict([None, None]) == "unjudged"


def test_study_with_no_claims_is_unjudged_without_calling_judge(tmp_path):
    store = _mkstore(tmp_path)
    write_node(_study("s_1"), store / "studies" / "s_1.json")
    # judge that would raise if called — proves it is NOT called
    judge = FakeFidelityJudge(raise_=True)
    summary = run_fidelity(store, judge)
    s = read_node(store / "studies" / "s_1.json")
    assert s.headline_fidelity.verdict == "unjudged"
    assert "no full-text claims" in s.headline_fidelity.note
    assert summary["unjudged"] == 1


def test_judge_unreachable_is_failopen_unjudged(tmp_path):
    store = _mkstore(tmp_path)
    write_node(_study("s_1"), store / "studies" / "s_1.json")
    write_node(_claim("c_1", "s_1"), store / "claims" / "c_1.json")
    judge = FakeFidelityJudge(raise_=True)
    summary = run_fidelity(store, judge)
    s = read_node(store / "studies" / "s_1.json")
    assert s.headline_fidelity.verdict == "unjudged"
    assert "unreachable" in s.headline_fidelity.note
    assert summary["unjudged"] == 1


def test_verdict_rollup_and_artifact(tmp_path):
    store = _mkstore(tmp_path)
    write_node(_study("s_1"), store / "studies" / "s_1.json")
    write_node(_claim("c_1", "s_1"), store / "claims" / "c_1.json")
    judge = FakeFidelityJudge(result={"headline_claims": [
        {"text": "reduces cancer", "verdict": "overclaim", "mapped_claim_ids": ["c_1"],
         "rationale": "drops CI"},
        {"text": "in all adults", "verdict": "supported", "mapped_claim_ids": ["c_1"],
         "rationale": "ok"}], "fetched": "full-text"})
    summary = run_fidelity(store, judge)
    s = read_node(store / "studies" / "s_1.json")
    assert s.headline_fidelity.verdict == "overclaim"          # worst of the two
    assert len(s.headline_fidelity.headline_claims) == 2
    assert summary["overclaim"] == 1 and summary["studies"] == 1
    art = json.loads((store / "fidelity" / "map.json").read_text())
    assert art["studies"][0]["study_id"] == "s_1"
    assert art["counts"]["overclaim"] == 1


def test_dangling_claim_ref_failsoft(tmp_path):
    store = _mkstore(tmp_path)
    write_node(_study("s_1"), store / "studies" / "s_1.json")
    # write a broken claim file that won't load as a node
    (store / "claims" / "c_bad.json").write_text('{"node_type": "claim"', encoding="utf-8")
    judge = FakeFidelityJudge(result={"headline_claims": [], "fetched": "none"})
    summary = run_fidelity(store, judge)   # must not raise
    assert summary["studies"] == 1
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/python -m pytest tests/test_fidelity_run.py -q`
Expected: FAIL (module not found).

- [ ] **Step 3: Implement**

`src/living_evidence/tools/fidelity/run.py`:

```python
"""FIDELITY runner: per study, compare the headline (title + abstract) against
the study's full-text-extracted claims and record where the headline overstates
them. Fail-OPEN (judge unreachable -> unjudged) and fail-SOFT (an unloadable
claim or one study erroring never aborts the run).
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from living_evidence.tools.fidelity.judge import FidelityJudge, FidelityUnreachable
from living_evidence.tools.schema.mdio import read_node, write_node
from living_evidence.tools.schema.models import HeadlineClaim, HeadlineFidelity

# Worst-first: index 0 is the worst verdict.
WORST_FIRST = ("unsupported", "overclaim", "caveat_omitted", "supported")


def rollup_verdict(verdicts) -> str:
    present = [v for v in verdicts if v in WORST_FIRST]
    for v in WORST_FIRST:
        if v in present:
            return v
    return "unjudged"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _claim_brief(c) -> dict:
    f = c.finding
    return {
        "claim_id": c.claim_id,
        "population": c.population.label if c.population else None,
        "intervention": c.intervention.label if c.intervention else None,
        "comparator": c.comparator.label if c.comparator else None,
        "outcome": c.outcome.label if c.outcome else None,
        "effect": f.effect if f else None,
        "value": f.value if f else None,
        "ci": list(f.ci) if (f and f.ci) else None,
        "direction": f.direction if f else None,
        "fetched": c.provenance.fetched if c.provenance else None,
    }


def _claims_for(store: Path, study_id: str) -> list:
    out = []
    for cf in sorted((store / "claims").glob("c_*.json")):
        try:
            c = read_node(cf)
        except Exception:
            continue                      # fail-soft: skip unloadable claim files
        if getattr(c, "study_id", None) == study_id:
            out.append(c)
    return out


def run_fidelity(store_dir, judge: FidelityJudge, now: str | None = None) -> dict:
    store = Path(store_dir)
    now = now or _now()
    counts = {k: 0 for k in ("supported", "overclaim", "unsupported",
                             "caveat_omitted", "unjudged")}
    rows = []

    for sf in sorted((store / "studies").glob("s_*.json")):
        try:
            study = read_node(sf)
        except Exception:
            continue                      # fail-soft: skip unloadable study file
        claims = _claims_for(store, study.study_id)
        if not claims:
            hf = HeadlineFidelity(verdict="unjudged", fetched="none",
                                  note="no full-text claims to compare", judged_at=now)
        else:
            briefs = [_claim_brief(c) for c in claims]
            valid_ids = {b["claim_id"] for b in briefs}
            try:
                res = judge.judge(study.title or "", study.body or "", briefs)
            except FidelityUnreachable:
                res = None
            if res is None:
                hf = HeadlineFidelity(verdict="unjudged",
                                      note="judge unreachable", judged_at=now,
                                      fetched=_provenance(briefs))
            else:
                hcs = []
                for h in res.get("headline_claims", []):
                    mapped = [m for m in h.get("mapped_claim_ids", []) if m in valid_ids]
                    hcs.append(HeadlineClaim(
                        text=h.get("text", ""), effect=h.get("effect"),
                        direction=h.get("direction"), population=h.get("population"),
                        outcome=h.get("outcome"), mapped_claim_ids=mapped,
                        verdict=h.get("verdict"), rationale=h.get("rationale")))
                verdict = rollup_verdict([h.verdict for h in hcs])
                hf = HeadlineFidelity(verdict=verdict, headline_claims=hcs,
                                      fetched=res.get("fetched") or _provenance(briefs),
                                      judged_at=now)
        study = study.model_copy(update={"headline_fidelity": hf})
        write_node(study, sf)
        counts[hf.verdict if hf.verdict in counts else "unjudged"] += 1
        rows.append({"study_id": study.study_id, "title": study.title,
                     "year": study.year, "study_type": study.study_type,
                     "verdict": hf.verdict, "fetched": hf.fetched, "note": hf.note,
                     "headline_claims": [h.model_dump(mode="json") for h in hf.headline_claims]})

    order = {v: i for i, v in enumerate(WORST_FIRST + ("unjudged",))}
    rows.sort(key=lambda r: order.get(r["verdict"], 99))
    art = {"studies": rows, "counts": counts}
    fdir = store / "fidelity"
    fdir.mkdir(parents=True, exist_ok=True)
    (fdir / "map.json").write_text(json.dumps(art, indent=2, ensure_ascii=False) + "\n",
                                   encoding="utf-8")
    summary = {"studies": len(rows), **counts}
    return summary


def _provenance(briefs) -> str:
    vals = {b.get("fetched") for b in briefs if b.get("fetched")}
    if not vals:
        return "none"
    if vals == {"full-text"}:
        return "full-text"
    if vals == {"abstract"}:
        return "abstract"
    return "mixed"
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/python -m pytest tests/test_fidelity_run.py -q`
Expected: PASS (5 passed).

- [ ] **Step 5: Run full suite**

Run: `.venv/bin/python -m pytest -q`
Expected: all pass.

- [ ] **Step 6: Commit**

```bash
git add src/living_evidence/tools/fidelity/run.py tests/test_fidelity_run.py
git commit -m "feat(fidelity): run_fidelity pipeline + map.json artifact (A2)"
```

---

### Task 5: OpenRouterFidelityJudge (agent layer)

**Files:**
- Create: `src/living_evidence/agent/openrouter_fidelity.py`
- Test: `tests/test_openrouter_fidelity.py`

**Interfaces:**
- Consumes: `_default_post`, `_strip_fences` from `agent/openrouter_judge.py`; `FidelityUnreachable` (Task 3).
- Produces: `OpenRouterFidelityJudge(api_key, model, post=_default_post)` implementing `FidelityJudge`. Returns the result dict, or raises `FidelityUnreachable` on network error, or returns `None` on unparseable response (fail-open at the run layer treats both as unjudged — but to match the Protocol contract, network errors RAISE `FidelityUnreachable` and a malformed body returns `None`).

- [ ] **Step 1: Write the failing test**

```python
# tests/test_openrouter_fidelity.py
import json
import pytest
from living_evidence.agent.openrouter_fidelity import OpenRouterFidelityJudge
from living_evidence.tools.fidelity.judge import FidelityJudge, FidelityUnreachable


def _post_returning(content):
    def post(url, headers, payload):
        return json.dumps({"choices": [{"message": {"content": content}}]}).encode()
    return post


def test_parses_llm_json_and_filters_unknown_ids():
    content = json.dumps({"headline_claims": [
        {"text": "reduces cancer", "verdict": "overclaim",
         "mapped_claim_ids": ["c_1", "c_unknown"], "rationale": "drops CI"}],
        "fetched": "full-text"})
    j = OpenRouterFidelityJudge("k", "m", post=_post_returning(content))
    assert isinstance(j, FidelityJudge)
    out = j.judge("title", "abstract", [{"claim_id": "c_1"}])
    assert out["headline_claims"][0]["verdict"] == "overclaim"
    # the agent passes claim ids through; run.py does the final filter, but the
    # agent must not invent ids — it returns what the model said.
    assert "fetched" in out


def test_network_error_raises_unreachable():
    def boom(url, headers, payload):
        raise OSError("down")
    j = OpenRouterFidelityJudge("k", "m", post=boom)
    with pytest.raises(FidelityUnreachable):
        j.judge("t", "a", [{"claim_id": "c_1"}])


def test_unparseable_body_returns_none():
    j = OpenRouterFidelityJudge("k", "m", post=_post_returning("not json {"))
    assert j.judge("t", "a", [{"claim_id": "c_1"}]) is None
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/python -m pytest tests/test_openrouter_fidelity.py -q`
Expected: FAIL (module not found).

- [ ] **Step 3: Implement**

`src/living_evidence/agent/openrouter_fidelity.py`:

```python
"""OpenRouter-backed headline-fidelity judge (agent/ layer).

One bounded LLM call: the study title + abstract + its full-text claims ->
decomposed headline claims, each mapped to supporting claim ids with a verdict
(supported|overclaim|unsupported|caveat_omitted) and a rationale. Network via an
injected `post` (testable offline). Network failure raises FidelityUnreachable
(fail-open); an unparseable body returns None.
"""
from __future__ import annotations

import json
from collections.abc import Callable

from living_evidence.agent.openrouter_judge import _default_post, _strip_fences
from living_evidence.tools.fidelity.judge import FidelityUnreachable

_ENDPOINT = "https://openrouter.ai/api/v1/chat/completions"

_SYSTEM = (
    "You audit whether a study's HEADLINE (its title + abstract conclusion) is "
    "faithful to what the study's FULL-TEXT CLAIMS actually support, for a living "
    "evidence synthesis on GLP-1 receptor agonists and cancer. Decompose the "
    "headline into its distinct assertions. For each, map it to the provided "
    "full-text claim ids that bear on it (use ONLY ids from the given list; never "
    "invent ids), then assign a verdict:\n"
    "- supported: a full-text claim bears it out (matching direction/magnitude).\n"
    "- overclaim: a full-text claim exists but the headline overstates it "
    "(stronger effect, drops the CI/uncertainty, generalizes population/outcome).\n"
    "- unsupported: no full-text claim supports the assertion.\n"
    "- caveat_omitted: technically supported but the headline omits a material "
    "caveat (subgroup-only, null primary, key limitation).\n"
    "If the full-text was itself only an abstract, still compare title-vs-abstract "
    "framing. Respond with ONLY a JSON object: "
    '{"headline_claims": [{"text": str, "effect": str|null, "direction": str|null, '
    '"population": str|null, "outcome": str|null, "mapped_claim_ids": [str], '
    '"verdict": str, "rationale": str}], "fetched": "full-text"|"abstract"|"mixed"|null}.'
)


def _claims_brief(claims: list[dict]) -> str:
    lines = []
    for c in claims:
        ci = c.get("ci")
        ci_s = f" CI {ci}" if ci else ""
        lines.append(
            f"- {c.get('claim_id')}: P={c.get('population')} I={c.get('intervention')} "
            f"C={c.get('comparator')} O={c.get('outcome')} | "
            f"{c.get('effect')}={c.get('value')}{ci_s} dir={c.get('direction')} "
            f"[{c.get('fetched')}]")
    return "\n".join(lines) or "(no full-text claims)"


class OpenRouterFidelityJudge:
    def __init__(self, api_key: str, model: str,
                 post: Callable[[str, dict, bytes], bytes] = _default_post):
        self._api_key = api_key
        self._model = model
        self._post = post

    def judge(self, title: str, abstract: str, claims: list[dict]) -> dict | None:
        user = (f"TITLE: {title}\n\nABSTRACT: {abstract}\n\n"
                f"FULL-TEXT CLAIMS:\n{_claims_brief(claims)}\n\nReturn the JSON object.")
        payload = json.dumps({
            "model": self._model,
            "messages": [{"role": "system", "content": _SYSTEM},
                         {"role": "user", "content": user}],
            "temperature": 0,
        }).encode()
        headers = {"Authorization": f"Bearer {self._api_key}",
                   "Content-Type": "application/json"}
        try:
            raw = self._post(_ENDPOINT, headers, payload)
        except (OSError, ValueError) as exc:
            raise FidelityUnreachable(f"network error: {exc}") from exc
        try:
            data = json.loads(raw)
            content = data["choices"][0]["message"]["content"]
            out = json.loads(_strip_fences(content))
        except (json.JSONDecodeError, KeyError, IndexError, TypeError):
            return None
        if not isinstance(out, dict) or "headline_claims" not in out:
            return None
        return {"headline_claims": out.get("headline_claims", []),
                "fetched": out.get("fetched")}
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/python -m pytest tests/test_openrouter_fidelity.py -q`
Expected: PASS (3 passed).

- [ ] **Step 5: Commit**

```bash
git add src/living_evidence/agent/openrouter_fidelity.py tests/test_openrouter_fidelity.py
git commit -m "feat(agent): OpenRouterFidelityJudge (A2)"
```

---

### Task 6: CLI `fidelity` command

**Files:**
- Modify: `src/living_evidence/tools/schema/cli.py` (add `p_fid = sub.add_parser("fidelity", ...)` near the other subparsers; add an `if args.command == "fidelity":` handler near the `mismatch` handler)
- Test: `tests/test_cli_fidelity.py`

**Interfaces:**
- Consumes: `run_fidelity` (Task 4), `OpenRouterFidelityJudge` (Task 5), `FakeFidelityJudge` (Task 3), `record_fidelity` (Task 2), state io.
- Produces: CLI subcommand `fidelity --store <dir> [--config config.json]`. Prints the summary JSON. Records the ledger `fidelity` phase when `state.json` exists. With no `openrouter_api_key`, uses `FakeFidelityJudge()` (all `unjudged`) and includes `"judge": "off"` in the printed summary.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_cli_fidelity.py
import json
from pathlib import Path
from living_evidence.tools.schema.cli import main
from living_evidence.tools.schema.models import Study, Claim, Facet, Finding, VenueType
from living_evidence.tools.schema.mdio import write_node
from living_evidence.tools.state.ledger import new_state
from living_evidence.tools.state.io import save_state, load_state


def _seed(store):
    (store / "studies").mkdir(parents=True)
    (store / "claims").mkdir(parents=True)
    write_node(Study(study_id="s_1", venue_type=VenueType.journal, title="T", body="A",
                     study_type="primary"), store / "studies" / "s_1.json")
    write_node(Claim(claim_id="c_1", study_id="s_1", frame="PICO",
                     intervention=Facet(label="glp1"), outcome=Facet(label="cancer"),
                     population=Facet(label="adults"),
                     finding=Finding(effect="HR", value=0.8, ci=[0.7, 0.95])),
               store / "claims" / "c_1.json")
    save_state(new_state(str(store), now="2026-06-18T00:00:00Z"), str(store))


def test_fidelity_cli_no_key_runs_judge_off(tmp_path, capsys):
    store = tmp_path / "s"
    _seed(store)
    (tmp_path / "config.json").write_text("{}")
    rc = main(["fidelity", "--store", str(store), "--config", str(tmp_path / "config.json")])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["judge"] == "off"
    assert out["studies"] == 1
    # artifact + ledger written
    assert (store / "fidelity" / "map.json").exists()
    st = load_state(str(store))
    assert st.phases["fidelity"].status.value == "done"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/python -m pytest tests/test_cli_fidelity.py -q`
Expected: FAIL (argparse: invalid choice 'fidelity').

- [ ] **Step 3: Implement**

Add a subparser near `p_mm` (the `mismatch` parser):

```python
    p_fid = sub.add_parser("fidelity", help="audit headline (title+abstract) vs full-text claims")
    p_fid.add_argument("--store", required=True)
    p_fid.add_argument("--config", default="config.json")
```

Add a handler near the `mismatch` handler:

```python
    if args.command == "fidelity":
        from living_evidence.tools.fidelity.run import run_fidelity
        from living_evidence.tools.fidelity.judge import FakeFidelityJudge
        from living_evidence.tools.state.io import state_path, load_state, save_state
        from living_evidence.tools.state.ledger import record_fidelity
        cfg = {}
        cfg_path = Path(args.config)
        if cfg_path.exists():
            try:
                cfg = json.loads(cfg_path.read_text())
            except json.JSONDecodeError as exc:
                print(json.dumps({"error": f"{args.config} is not valid JSON: {exc}"}))
                return 1
        or_key = cfg.get("openrouter_api_key")
        judge_state = "on"
        if or_key:
            from living_evidence.agent.openrouter_fidelity import OpenRouterFidelityJudge
            fc = cfg.get("fidelity_judge", {})
            judge = OpenRouterFidelityJudge(
                or_key, fc.get("model", "anthropic/claude-sonnet-4.6"))
        else:
            judge = FakeFidelityJudge()      # all-unjudged; warn the judge is off
            judge_state = "off"
        result = run_fidelity(args.store, judge, now=_now())
        if state_path(args.store).exists():
            state = load_state(args.store)
            record_fidelity(state, result, now=_now())
            save_state(state, args.store)
        result["judge"] = judge_state
        print(json.dumps(result))
        return 0
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/python -m pytest tests/test_cli_fidelity.py -q`
Expected: PASS (1 passed).

- [ ] **Step 5: Run full suite**

Run: `.venv/bin/python -m pytest -q`
Expected: all pass.

- [ ] **Step 6: Commit**

```bash
git add src/living_evidence/tools/schema/cli.py tests/test_cli_fidelity.py
git commit -m "feat(cli): fidelity command (A2)"
```

---

### Task 7: Dashboard payload assembly + build_dashboard

**Files:**
- Create: `src/living_evidence/tools/dashboard/__init__.py` (empty)
- Create: `src/living_evidence/tools/dashboard/build.py`
- Create: `src/living_evidence/tools/dashboard/template.html` (MINIMAL skeleton in this task; Task 8 replaces it with the full 4-tab UI)
- Test: `tests/test_dashboard_build.py`

**Interfaces:**
- Consumes: `read_node` (mdio); the store dirs; `mismatch/map.json`; `fidelity/map.json`.
- Produces:
  - `assemble_payload(store_dir) -> dict` with keys `{store, generated_label, mismatch, fidelity, questions, study_labels, counts, present}`. `present` is `{"mismatch": bool, "fidelity": bool}`. `study_labels` maps `study_id -> title or study_id` (the fail-soft label resolver). `questions` is a list of `{question_id, label, key:{population,intervention,comparator,outcome,study_system}, status, n_studies, n_claims}` derived from `canonical_question/` + `claims/`.
  - `build_dashboard(store_dir, out_path=None) -> dict` → `{path, tabs, counts}`. Splices `json.dumps(payload)` into the template's `__DATA__` token, writes `dashboard.html` (default `<store>/dashboard.html`).

- [ ] **Step 1: Write the failing test**

```python
# tests/test_dashboard_build.py
import json
from pathlib import Path
from living_evidence.tools.schema.models import (
    Study, Claim, Facet, CanonicalQuestion, QuestionKey, StudySystem, VenueType)
from living_evidence.tools.schema.mdio import write_node
from living_evidence.tools.dashboard.build import assemble_payload, build_dashboard


def _store(tmp_path):
    for d in ("studies", "claims", "canonical_question", "mismatch", "fidelity"):
        (tmp_path / d).mkdir(parents=True)
    write_node(Study(study_id="s_1", venue_type=VenueType.journal, title="Real Title",
                     study_type="primary"), tmp_path / "studies" / "s_1.json")
    write_node(Claim(claim_id="c_1", study_id="s_1", frame="PICO",
                     intervention=Facet(label="glp1", code="glp1-ra"),
                     outcome=Facet(label="cancer", code="cancer"),
                     population=Facet(label="adults", code="adults")),
               tmp_path / "claims" / "c_1.json")
    write_node(CanonicalQuestion(question_id="q_1", label="GLP-1 vs cancer",
                                 key=QuestionKey(population="adults", intervention="glp1-ra",
                                                 outcome="cancer", study_system=StudySystem.t3),
                                 status="provisional", answered_by=["c_1"]),
               tmp_path / "canonical_question" / "q_1.json")
    (tmp_path / "mismatch" / "map.json").write_text(json.dumps(
        {"pairs": [], "clusters": [{"cluster_id": 0, "question_ids": ["q_1"], "size": 1,
                                    "comparison": [{"claim_id": "c_1", "study_id": "s_1",
                                                    "study_title": None, "question_id": "q_1",
                                                    "study_type": None, "effect": "HR",
                                                    "value": 0.8, "ci": [0.7, 0.95],
                                                    "direction": "lower", "code_status": "provisional"}],
                                    "agreement": {"verdict": "concordant",
                                                  "directions": {}, "n_studies": 1, "n_claims": 1}}],
         "threshold": 0.25}))
    (tmp_path / "fidelity" / "map.json").write_text(json.dumps(
        {"studies": [{"study_id": "s_1", "title": "Real Title", "verdict": "overclaim",
                      "headline_claims": []}], "counts": {"overclaim": 1}}))
    return tmp_path


def test_assemble_resolves_null_titles_via_store(tmp_path):
    store = _store(tmp_path)
    p = assemble_payload(store)
    # the comparison row had study_title: null -> resolver falls back to the real node title
    assert p["study_labels"]["s_1"] == "Real Title"
    assert p["present"]["mismatch"] and p["present"]["fidelity"]
    assert p["questions"][0]["label"] == "GLP-1 vs cancer"
    assert p["questions"][0]["n_claims"] == 1


def test_build_writes_self_contained_html(tmp_path):
    store = _store(tmp_path)
    res = build_dashboard(store)
    html = Path(res["path"]).read_text()
    assert Path(res["path"]).name == "dashboard.html"
    # the data blob is present
    assert "GLP-1 vs cancer" in html
    # self-contained: no external network resources
    assert "http://" not in html and "https://" not in html
    assert res["counts"]["questions"] == 1


def test_build_failsoft_when_artifacts_missing(tmp_path):
    for d in ("studies", "claims", "canonical_question"):
        (tmp_path / d).mkdir(parents=True)
    res = build_dashboard(tmp_path)        # no mismatch/ or fidelity/ dirs
    html = Path(res["path"]).read_text()
    assert "dashboard.html" in res["path"]
    # payload marks both absent; build must not raise
    data = json.loads(html.split("__DATA_START__")[1].split("__DATA_END__")[0])
    assert data["present"]["mismatch"] is False
    assert data["present"]["fidelity"] is False
```

Note for the implementer: the `__DATA_START__`/`__DATA_END__` markers in the third test mean the template must wrap the injected JSON between those two literal comment markers so tests can extract it. Use them around the `__DATA__` token (see Step 3).

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/python -m pytest tests/test_dashboard_build.py -q`
Expected: FAIL (module not found).

- [ ] **Step 3: Implement**

`src/living_evidence/tools/dashboard/__init__.py`: empty.

`src/living_evidence/tools/dashboard/template.html` (minimal skeleton — Task 8 expands the UI; keep the markers):

```html
<!doctype html>
<meta charset="utf-8">
<title>Living Evidence Dashboard</title>
<body>
<div id="app">loading…</div>
<script type="application/json" id="data">
<!--__DATA_START__-->__DATA__<!--__DATA_END__-->
</script>
<script>
const DATA = JSON.parse(document.getElementById("data").textContent
  .replace("<!--__DATA_START__-->","").replace("<!--__DATA_END__-->",""));
document.getElementById("app").textContent =
  "questions: " + (DATA.questions||[]).length;
</script>
</body>
```

`src/living_evidence/tools/dashboard/build.py`:

```python
"""Build the self-contained static dashboard.html from a store.

NO model involvement: read the store + the mismatch/fidelity artifacts,
assemble a JSON payload, splice it into the committed template's __DATA__ token.
Fail-soft: a missing artifact disables its tab (present=false), never raises.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from living_evidence.tools.schema.mdio import read_node

_TEMPLATE = Path(__file__).with_name("template.html")


def _load_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def _study_labels(store: Path) -> dict:
    labels = {}
    for sf in sorted((store / "studies").glob("s_*.json")):
        try:
            s = read_node(sf)
        except Exception:
            continue
        labels[s.study_id] = s.title or s.study_id
    return labels


def _questions(store: Path) -> list:
    qdir = store / "canonical_question"
    cdir = store / "claims"
    # n_studies per question from the claims it answers
    claim_study = {}
    for cf in sorted(cdir.glob("c_*.json")):
        try:
            c = read_node(cf)
        except Exception:
            continue
        claim_study[c.claim_id] = c.study_id
    out = []
    for qf in sorted(qdir.glob("q_*.json")):
        try:
            q = read_node(qf)
        except Exception:
            continue
        sids = {claim_study.get(cid) for cid in q.answered_by} - {None}
        out.append({
            "question_id": q.question_id, "label": q.label or q.question_id,
            "key": {"population": q.key.population, "intervention": q.key.intervention,
                    "comparator": q.key.comparator, "outcome": q.key.outcome,
                    "study_system": q.key.study_system.value if q.key.study_system else None},
            "status": q.status, "n_studies": len(sids), "n_claims": len(q.answered_by)})
    return out


def assemble_payload(store_dir) -> dict:
    store = Path(store_dir)
    mismatch = _load_json(store / "mismatch" / "map.json")
    fidelity = _load_json(store / "fidelity" / "map.json")
    questions = _questions(store)
    labels = _study_labels(store)
    counts = {
        "questions": len(questions),
        "clusters": len((mismatch or {}).get("clusters", [])),
        "pairs": len((mismatch or {}).get("pairs", [])),
        "fidelity_studies": len((fidelity or {}).get("studies", [])),
    }
    return {
        "store": store.name,
        "generated_label": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        "mismatch": mismatch or {"pairs": [], "clusters": [], "threshold": None},
        "fidelity": fidelity or {"studies": [], "counts": {}},
        "questions": questions,
        "study_labels": labels,
        "counts": counts,
        "present": {"mismatch": mismatch is not None, "fidelity": fidelity is not None},
    }


def build_dashboard(store_dir, out_path=None) -> dict:
    store = Path(store_dir)
    payload = assemble_payload(store)
    template = _TEMPLATE.read_text(encoding="utf-8")
    blob = json.dumps(payload, ensure_ascii=False)
    html = template.replace("__DATA__", blob)
    out = Path(out_path) if out_path else (store / "dashboard.html")
    out.write_text(html, encoding="utf-8")
    return {"path": str(out), "tabs": ["clusters", "questions", "distance", "fidelity"],
            "counts": payload["counts"]}
```

Note: `generated_label` uses `datetime.now` — acceptable here (not under the ledger's injected-clock rule); tests don't assert on it.

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/python -m pytest tests/test_dashboard_build.py -q`
Expected: PASS (3 passed).

- [ ] **Step 5: Commit**

```bash
git add src/living_evidence/tools/dashboard/ tests/test_dashboard_build.py
git commit -m "feat(dashboard): payload assembly + build_dashboard + skeleton template (A1)"
```

---

### Task 8: Dashboard template — the 4 tabs (CSS/JS UI)

**Files:**
- Modify: `src/living_evidence/tools/dashboard/template.html` (replace the skeleton with the full UI; KEEP the `__DATA__` token and the `__DATA_START__`/`__DATA_END__` markers)
- Test: `tests/test_dashboard_template.py`

**Interfaces:**
- Consumes: the `DATA` payload shape from Task 7 (`mismatch.clusters[].comparison[]`, `mismatch.pairs[]`, `questions[]`, `fidelity.studies[]`, `study_labels`, `present`).
- Produces: a self-contained HTML rendering 4 tabs. Tests assert on emitted markup, not rendered DOM.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_dashboard_template.py
from pathlib import Path
from living_evidence.tools.dashboard.build import _TEMPLATE


def test_template_has_four_tabs_and_markers_and_no_external_refs():
    html = _TEMPLATE.read_text()
    assert "__DATA__" in html
    assert "__DATA_START__" in html and "__DATA_END__" in html
    for tab in ("Clusters", "Questions", "Distance", "Fidelity"):
        assert tab in html
    # self-contained: no external resource loads
    assert "http://" not in html and "https://" not in html
    assert "src=\"//" not in html and "@import" not in html
    # verdict + agreement vocab present so the JS can color them
    for token in ("overclaim", "unsupported", "caveat_omitted", "supported",
                  "concordant", "conflicting", "mixed"):
        assert token in html
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/python -m pytest tests/test_dashboard_template.py -q`
Expected: FAIL (skeleton lacks tab names / vocab tokens).

- [ ] **Step 3: Implement the full template**

Replace `template.html` with the following complete, self-contained UI. Keep `__DATA__` between the two markers.

```html
<!doctype html>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Living Evidence Dashboard</title>
<style>
:root{--bg:#0f1115;--card:#181b22;--ink:#e7e9ee;--mut:#9aa3b2;--line:#262b35;
--green:#2ea043;--amber:#d29922;--red:#da3633;--dred:#a01a17;--blue:#388bfd;--grey:#6e7681;}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);
font:14px/1.5 system-ui,-apple-system,Segoe UI,Roboto,sans-serif}
header{padding:18px 22px;border-bottom:1px solid var(--line);display:flex;
align-items:baseline;gap:14px;flex-wrap:wrap}
h1{font-size:18px;margin:0;font-weight:650}
.sub{color:var(--mut);font-size:12px}
nav{display:flex;gap:4px;padding:10px 18px;border-bottom:1px solid var(--line);flex-wrap:wrap}
nav button{background:transparent;border:1px solid transparent;color:var(--mut);
padding:7px 13px;border-radius:7px;cursor:pointer;font-size:13px}
nav button.on{background:var(--card);color:var(--ink);border-color:var(--line)}
main{padding:18px 22px;max-width:1200px}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;
padding:14px 16px;margin:0 0 14px}
.card h3{margin:0 0 8px;font-size:15px}
.row{display:flex;align-items:center;gap:10px;padding:5px 0;border-top:1px solid var(--line)}
.badge{font-size:11px;font-weight:650;padding:2px 8px;border-radius:20px;color:#fff;white-space:nowrap}
.b-concordant,.b-supported{background:var(--green)}
.b-mixed,.b-caveat_omitted{background:var(--amber);color:#1a1300}
.b-conflicting,.b-overclaim{background:var(--red)}
.b-unsupported{background:var(--dred)}
.b-unjudged{background:var(--grey)}
.pill{font-size:10px;padding:1px 7px;border-radius:20px;border:1px solid var(--line);color:var(--mut)}
.muted{color:var(--mut)}.small{font-size:12px}
.forest{position:relative;height:16px;flex:1;min-width:120px;max-width:340px;
background:linear-gradient(var(--line),var(--line)) center/100% 1px no-repeat}
.null{position:absolute;top:0;bottom:0;width:1px;background:var(--mut)}
.ci{position:absolute;top:6px;height:4px;border-radius:3px;background:var(--blue)}
.pt{position:absolute;top:3px;width:9px;height:9px;border-radius:50%;
background:var(--ink);transform:translateX(-4px)}
table{border-collapse:collapse;width:100%;font-size:13px}
th,td{text-align:left;padding:6px 9px;border-bottom:1px solid var(--line);vertical-align:top}
th{color:var(--mut);font-weight:600;cursor:pointer}
input,select{background:#0c0e12;color:var(--ink);border:1px solid var(--line);
border-radius:6px;padding:6px 9px;font-size:13px}
.filters{display:flex;gap:8px;margin-bottom:12px;flex-wrap:wrap}
.matrix{overflow:auto}.matrix table{font-size:11px}
.matrix td.cell{width:26px;height:26px;text-align:center;cursor:pointer;color:#0008}
.notice{color:var(--mut);padding:30px;text-align:center;border:1px dashed var(--line);border-radius:10px}
.hl{display:grid;grid-template-columns:1fr 1fr;gap:12px}
.hl .col h4{margin:0 0 6px;font-size:12px;color:var(--mut);text-transform:uppercase;letter-spacing:.04em}
.fnote{font-size:12px;color:var(--mut);margin-top:6px}
.kv{font-size:12px;color:var(--mut)}
</style>
<body>
<header>
  <h1>Living Evidence</h1>
  <span class="sub" id="hsub"></span>
</header>
<nav id="nav"></nav>
<main id="main"></main>

<script type="application/json" id="data">
<!--__DATA_START__-->__DATA__<!--__DATA_END__-->
</script>
<script>
const RAW = document.getElementById("data").textContent
  .replace("<!--__DATA_START__-->","").replace("<!--__DATA_END__-->","");
const D = JSON.parse(RAW);
const L = D.study_labels || {};
const label = id => L[id] || id || "—";
const el = (t,c,txt)=>{const e=document.createElement(t);if(c)e.className=c;
  if(txt!=null)e.textContent=txt;return e;};
const badge = (v)=>{const b=el("span","badge b-"+(v||"unjudged"),v||"unjudged");return b;};

// effect null point: ratio measures -> 1, difference measures -> 0
const DIFF=["difference","diff","md","rd","beta","change"];
function nullPoint(eff){eff=(eff||"").toLowerCase();
  return DIFF.some(t=>eff.includes(t))?0:1;}
function forest(eff,val,ci){
  const np=nullPoint(eff);
  const lo=ci&&ci[0]!=null?ci[0]:val, hi=ci&&ci[1]!=null?ci[1]:val;
  if(val==null&&!(ci&&ci[0]!=null))return el("span","muted small","no estimate");
  const vals=[lo,hi,val,np].filter(x=>x!=null);
  let mn=Math.min(...vals), mx=Math.max(...vals);
  const pad=(mx-mn)*0.15||0.5; mn-=pad; mx+=pad;
  const x=v=>((v-mn)/(mx-mn))*100;
  const f=el("div","forest");
  const n=el("div","null");n.style.left=x(np)+"%";f.appendChild(n);
  if(ci&&ci[0]!=null&&ci[1]!=null){const c=el("div","ci");
    c.style.left=x(lo)+"%";c.style.width=Math.max(2,x(hi)-x(lo))+"%";f.appendChild(c);}
  if(val!=null){const p=el("div","pt");p.style.left=x(val)+"%";f.appendChild(p);}
  return f;
}

// ---- Tab 1: Clusters ----
function tabClusters(root){
  if(!D.present.mismatch){root.appendChild(el("div","notice",
    "Mismatch map not built yet — run `mismatch --store …`."));return;}
  const cl=(D.mismatch.clusters||[]).slice()
    .sort((a,b)=>(b.size||1)-(a.size||1)||(a.cluster_id-b.cluster_id));
  if(!cl.length){root.appendChild(el("div","notice","No clusters."));return;}
  cl.forEach(c=>{
    const card=el("div","card");
    const h=el("h3");
    const qlabels=(c.question_ids||[]).map(qid=>{
      const q=(D.questions||[]).find(x=>x.question_id===qid);return q?q.label:qid;});
    h.textContent=qlabels.join("  ·  ")||("cluster "+c.cluster_id);
    const ag=c.agreement||{};
    h.appendChild(document.createTextNode("  "));h.appendChild(badge(ag.verdict));
    card.appendChild(h);
    const meta=el("div","kv",(ag.n_studies||0)+" studies · "+(ag.n_claims||0)+" claims");
    card.appendChild(meta);
    (c.comparison||[]).forEach(r=>{
      const row=el("div","row");
      const nm=el("div",null,label(r.study_id)||r.study_title||r.study_id);
      nm.style.flex="0 0 240px";nm.className="small";
      if(r.study_title&&!L[r.study_id])nm.textContent=r.study_title;
      row.appendChild(nm);
      const est=el("div","small");est.style.flex="0 0 130px";
      est.textContent=(r.effect||"?")+" "+(r.value!=null?r.value:"–")+
        (r.ci?" ["+r.ci[0]+", "+r.ci[1]+"]":"");
      row.appendChild(est);
      row.appendChild(forest(r.effect,r.value,r.ci));
      row.appendChild(el("span","pill",r.code_status||"—"));
      card.appendChild(row);
    });
    root.appendChild(card);
  });
}

// ---- Tab 2: Questions ----
function tabQuestions(root){
  const qs=D.questions||[];
  if(!qs.length){root.appendChild(el("div","notice","No canonical questions."));return;}
  const f=el("div","filters");
  const fText=el("input");fText.placeholder="filter facet code…";
  const fStatus=el("select");["","validated","provisional"].forEach(o=>{
    const op=el("option",null,o||"any status");op.value=o;fStatus.appendChild(op);});
  f.appendChild(fText);f.appendChild(fStatus);root.appendChild(f);
  const wrap=el("div");root.appendChild(wrap);
  let sortKey="n_studies",sortDir=-1;
  function draw(){
    wrap.innerHTML="";
    const t=el("table");const thead=el("tr");
    [["label","Question"],["population","P"],["intervention","I"],
     ["comparator","C"],["outcome","O"],["study_system","Sys"],
     ["status","Status"],["n_studies","#St"],["n_claims","#Cl"]].forEach(([k,h])=>{
      const th=el("th",null,h);th.onclick=()=>{sortDir=sortKey===k?-sortDir:1;sortKey=k;draw();};
      thead.appendChild(th);});
    t.appendChild(thead);
    const term=fText.value.toLowerCase(),st=fStatus.value;
    let rows=qs.filter(q=>{
      const hay=JSON.stringify(q.key).toLowerCase();
      return (!term||hay.includes(term))&&(!st||q.status===st);});
    rows.sort((a,b)=>{const av=a[sortKey]??a.key?.[sortKey]??"",bv=b[sortKey]??b.key?.[sortKey]??"";
      return (av>bv?1:av<bv?-1:0)*sortDir;});
    rows.forEach(q=>{const tr=el("tr");
      tr.appendChild(el("td",null,q.label));
      ["population","intervention","comparator","outcome","study_system"].forEach(k=>
        tr.appendChild(el("td","small",q.key[k]||"—")));
      const stc=el("td");stc.appendChild(el("span","pill",q.status));tr.appendChild(stc);
      tr.appendChild(el("td",null,q.n_studies));
      tr.appendChild(el("td",null,q.n_claims));
      t.appendChild(tr);});
    wrap.appendChild(t);
  }
  fText.oninput=draw;fStatus.onchange=draw;draw();
}

// ---- Tab 3: Distance map ----
function tabDistance(root){
  if(!D.present.mismatch){root.appendChild(el("div","notice",
    "Mismatch map not built yet."));return;}
  const pairs=D.mismatch.pairs||[];
  const ids=Array.from(new Set(pairs.flatMap(p=>[p.q_a,p.q_b])));
  if(!ids.length){root.appendChild(el("div","notice","No pairs."));return;}
  root.appendChild(el("div","kv","cluster threshold: "+(D.mismatch.threshold??"—")+
    " · cell = mean facet distance (dark=near, light=far, grey=uncoded)"));
  const m={};pairs.forEach(p=>{m[p.q_a+"|"+p.q_b]=p;m[p.q_b+"|"+p.q_a]=p;});
  const qlab=qid=>{const q=(D.questions||[]).find(x=>x.question_id===qid);
    return q?q.label.slice(0,18):qid;};
  const box=el("div","matrix");const t=el("table");
  const head=el("tr");head.appendChild(el("th",null,""));
  ids.forEach((id,i)=>head.appendChild(el("th",null,String(i+1))));
  t.appendChild(head);
  ids.forEach((ra,i)=>{const tr=el("tr");
    tr.appendChild(el("th",null,(i+1)+". "+qlab(ra)));
    ids.forEach(rb=>{
      const td=el("td","cell");
      if(ra===rb){td.style.background="#222832";}
      else{const p=m[ra+"|"+rb];const v=p?p.total:null;
        if(v==null){td.style.background="#2a2f3a";}
        else{const g=Math.round(40+v*150);td.style.background="rgb("+g+","+(190-g/2)+",90)";
          td.textContent=v.toFixed(2);
          td.title=p.flags&&p.flags.length?p.flags.join("; "):JSON.stringify(p.axes);}
      }
      tr.appendChild(td);});
    t.appendChild(tr);});
  box.appendChild(t);root.appendChild(box);
}

// ---- Tab 4: Headline fidelity ----
function tabFidelity(root){
  if(!D.present.fidelity){root.appendChild(el("div","notice",
    "Headline fidelity not built yet — run `fidelity --store …`."));return;}
  const studies=D.fidelity.studies||[];
  if(!studies.length){root.appendChild(el("div","notice","No studies."));return;}
  studies.forEach(s=>{
    const card=el("div","card");
    const h=el("h3",null,s.title||label(s.study_id));
    h.appendChild(document.createTextNode("  "));h.appendChild(badge(s.verdict));
    card.appendChild(h);
    if(s.note||s.fetched)card.appendChild(el("div","fnote",
      [s.fetched?("source: "+s.fetched):"",s.note||""].filter(Boolean).join(" · ")));
    (s.headline_claims||[]).forEach(hc=>{
      const g=el("div","hl");
      const left=el("div","col");left.appendChild(el("h4",null,"Headline"));
      const lt=el("div",null,hc.text);left.appendChild(lt);
      const v=el("div");v.style.marginTop="6px";v.appendChild(badge(hc.verdict));left.appendChild(v);
      if(hc.rationale)left.appendChild(el("div","fnote",hc.rationale));
      const right=el("div","col");right.appendChild(el("h4",null,"Mapped full-text claims"));
      if((hc.mapped_claim_ids||[]).length)
        hc.mapped_claim_ids.forEach(cid=>right.appendChild(el("div","small",cid)));
      else right.appendChild(el("div","muted small","none"));
      g.appendChild(left);g.appendChild(right);
      card.appendChild(g);
    });
    root.appendChild(card);
  });
}

const TABS=[["Clusters",tabClusters],["Questions",tabQuestions],
  ["Distance",tabDistance],["Fidelity",tabFidelity]];
const nav=document.getElementById("nav"),main=document.getElementById("main");
document.getElementById("hsub").textContent=
  D.store+" · "+D.counts.questions+" questions · "+D.counts.clusters+" clusters · "+
  D.counts.fidelity_studies+" fidelity · "+D.generated_label;
function show(i){main.innerHTML="";TABS[i][1](main);
  [...nav.children].forEach((b,j)=>b.className=j===i?"on":"");}
TABS.forEach(([name],i)=>{const b=el("button",null,name);b.onclick=()=>show(i);nav.appendChild(b);});
show(0);
</script>
</body>
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/python -m pytest tests/test_dashboard_template.py -q`
Expected: PASS (1 passed).

- [ ] **Step 5: Re-run Task 7 build tests (template still splices)**

Run: `.venv/bin/python -m pytest tests/test_dashboard_build.py tests/test_dashboard_template.py -q`
Expected: all pass (the `__DATA__` token + markers survive; `http(s)://` still absent — note the template purposely contains NO external URLs).

- [ ] **Step 6: Commit**

```bash
git add src/living_evidence/tools/dashboard/template.html tests/test_dashboard_template.py
git commit -m "feat(dashboard): full 4-tab UI (clusters/questions/distance/fidelity) (A1)"
```

---

### Task 9: CLI `dashboard` command

**Files:**
- Modify: `src/living_evidence/tools/schema/cli.py` (add `p_dash` subparser + handler)
- Test: `tests/test_cli_dashboard.py`

**Interfaces:**
- Consumes: `build_dashboard` (Task 7).
- Produces: CLI `dashboard --store <dir> [--out path]`. Prints `{path, tabs, counts}`. No ledger phase (render only).

- [ ] **Step 1: Write the failing test**

```python
# tests/test_cli_dashboard.py
import json
from pathlib import Path
from living_evidence.tools.schema.cli import main
from living_evidence.tools.schema.models import Study, VenueType
from living_evidence.tools.schema.mdio import write_node


def test_dashboard_cli_writes_file(tmp_path, capsys):
    store = tmp_path / "s"
    for d in ("studies", "claims", "canonical_question"):
        (store / d).mkdir(parents=True)
    write_node(Study(study_id="s_1", venue_type=VenueType.journal, title="T"),
               store / "studies" / "s_1.json")
    rc = main(["dashboard", "--store", str(store)])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["tabs"] == ["clusters", "questions", "distance", "fidelity"]
    assert Path(out["path"]).exists()
    assert Path(out["path"]).name == "dashboard.html"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/python -m pytest tests/test_cli_dashboard.py -q`
Expected: FAIL (invalid choice 'dashboard').

- [ ] **Step 3: Implement**

Add subparser near `p_reviewui`:

```python
    p_dash = sub.add_parser("dashboard", help="build the self-contained dashboard.html")
    p_dash.add_argument("--store", required=True)
    p_dash.add_argument("--out", default=None)
```

Add handler near the `review-ui` handler:

```python
    if args.command == "dashboard":
        from living_evidence.tools.dashboard.build import build_dashboard
        result = build_dashboard(args.store, out_path=args.out)
        print(json.dumps(result))
        return 0
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/python -m pytest tests/test_cli_dashboard.py -q`
Expected: PASS (1 passed).

- [ ] **Step 5: Run full suite**

Run: `.venv/bin/python -m pytest -q`
Expected: all pass.

- [ ] **Step 6: Commit**

```bash
git add src/living_evidence/tools/schema/cli.py tests/test_cli_dashboard.py
git commit -m "feat(cli): dashboard command (A1)"
```

---

## Post-plan live verification (controller, after all tasks)

1. Run A2 live on the store: `fidelity --store stores/glp1-cancer --config config.json` (OpenRouter key present → real judge). Inspect the summary + `fidelity/map.json` for sane overclaim/supported/unjudged splits; spot-check one `overclaim` study against its claims.
2. Build the dashboard: `dashboard --store stores/glp1-cancer`. Open `stores/glp1-cancer/dashboard.html` in Chrome; verify all 4 tabs render, the cluster forest rows + agreement badges look right, the distance matrix colors, and the fidelity cards. Capture a screenshot.
3. Update memory (`project_glp1_evidence_synthesis.md` + `MEMORY.md`) with the new tip, test count, and the A1/A2 capabilities.
