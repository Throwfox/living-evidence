# Extraction-Schema Tier 2 (RCTMethods + Transparency) Plan

> Execute task-by-task, TDD, commit per task. Implements §3f + §3g + §4 Tier-2 of
> docs/specs/2026-06-18-extraction-schema-reporting-standards.md (Tier-1 §3a–3e shipped `13b4a6a`).

**Goal:** Add the two deferred reporting-standard blocks: `RCTMethods` (CONSORT, on Claim, rct-tier) and `Transparency` (cross-cutting, on Study), plus `Facet.is_primary` for the outcome. Schema + extractor-prompt wiring + draft→model mapping. Mirror the shipped optional-sub-model pattern (`rwe`, `synthesis`, `grade`).

**Architecture:** All new fields optional/defaulted (JSON back-compat). The study-type-aware extractor gains an `rct` tier block; the cross-cutting transparency spec goes in `_BASE_TAIL` (study-level, on any one claim, like `synthesis`); `is_primary` is added to the outcome-facet spec. `claims.py` gains `_arm`/`_rct`/`build_transparency` builders and wires `rct` + `is_primary`; `extract_run.py` copies `transparency` onto the Study (like `synthesis`). The verifier is generic/fail-open over any Claim — no change.

## Global Constraints

- Repo `~/workspace/living-evidence`, `.venv`, `pytest` (365 tests green at tip), solo commits to working branch.
- New schema fields optional/defaulted; legacy nodes load unchanged.
- `study_type == "rct"` is what `classify_design_tier` emits for RCTs (design.py:104) — key the tier block on it.
- Validate-and-flag, never hard-fail (consistent with estimand enums).
- Builders return `None` when the block is all-empty (`model_dump(exclude_none=True, exclude_defaults=True)` empty → None), as `_rwe`/`_grade` do.

---

### Task 1: Schema — Arm, RCTMethods, Transparency, Claim.rct, Study.transparency, Facet.is_primary

**Files:** Modify `src/living_evidence/tools/schema/models.py`. Test `tests/test_extraction_tier2_models.py`.

- [ ] **Step 1: failing test**

```python
# tests/test_extraction_tier2_models.py
from living_evidence.tools.schema.models import (
    Arm, RCTMethods, Transparency, Claim, Study, Facet, VenueType)


def test_rct_and_transparency_roundtrip():
    rct = RCTMethods(registration_id="NCT01", randomization_method="computer",
                     allocation_concealment="central", blinding=["participants", "assessors"],
                     arms=[Arm(label="tirzepatide", n_randomized=100, n_analyzed=95)],
                     analysis_set="ITT", harms=["nausea"])
    c = Claim(claim_id="c_1", study_id="s_1", frame="PICO",
              intervention=Facet(label="tirzepatide"), outcome=Facet(label="hba1c", is_primary=True),
              population=Facet(label="t2d"), rct=rct)
    again = Claim.model_validate(c.model_dump(mode="json"))
    assert again.rct.arms[0].n_randomized == 100
    assert again.outcome.is_primary is True
    t = Transparency(funding="NIH", conflicts="none", data_sharing="on request")
    s = Study(study_id="s_1", venue_type=VenueType.peer_reviewed_journal, transparency=t)
    assert Study.model_validate(s.model_dump(mode="json")).transparency.funding == "NIH"


def test_tier2_backcompat_absent_fields():
    c = Claim(claim_id="c_1", study_id="s_1", frame="PICO",
              intervention=Facet(label="x"), outcome=Facet(label="y"), population=Facet(label="z"))
    assert c.rct is None and c.outcome.is_primary is None
    s = Study(study_id="s_1", venue_type=VenueType.peer_reviewed_journal)
    assert s.transparency is None
```

- [ ] **Step 2: run, expect ImportError.**
- [ ] **Step 3: implement.** In `models.py`:
  - Add `is_primary: bool | None = None  # outcome only` to `Facet` (after `validation`).
  - Add before `class Study`:
    ```python
    class Arm(BaseModel):
        label: str
        n_randomized: int | None = None
        n_analyzed: int | None = None


    class RCTMethods(BaseModel):
        registration_id: str | None = None        # NCT/ISRCTN
        randomization_method: str | None = None
        allocation_concealment: str | None = None
        blinding: list[str] = Field(default_factory=list)   # participants/providers/assessors
        arms: list[Arm] = Field(default_factory=list)
        analysis_set: str | None = None            # ITT | mITT | per_protocol
        harms: list[str] = Field(default_factory=list)


    class Transparency(BaseModel):
        funding: str | None = None
        conflicts: str | None = None
        code_availability: str | None = None
        protocol_url: str | None = None
        data_sharing: str | None = None
    ```
  - Add to `Claim` (after `rwe:`): `rct: RCTMethods | None = None  # RCT/CONSORT methods (rct tier)`
  - Add to `Study` (after `headline_fidelity:` or `synthesis:`): `transparency: Transparency | None = None  # funding/conflicts/availability (cross-cutting)`
- [ ] **Step 4: run test, expect PASS. Step 5: full suite. Step 6: commit** `feat(schema): RCTMethods + Transparency + Facet.is_primary (extraction Tier 2)`.

---

### Task 2: claims.py — _arm/_rct/build_transparency builders + wire rct + is_primary

**Files:** Modify `src/living_evidence/tools/extract/claims.py`. Test `tests/test_extraction_tier2_claims.py`.

- [ ] **Step 1: failing test**

```python
# tests/test_extraction_tier2_claims.py
from living_evidence.tools.extract.claims import build_claims, build_transparency


def test_build_claims_maps_rct_and_is_primary():
    drafts = [{
        "frame": "PICO",
        "outcome": {"label": "hba1c", "is_primary": True},
        "population": {"label": "t2d"},
        "intervention": {"label": "tirzepatide"},
        "rct": {"registration_id": "NCT01", "randomization_method": "computer",
                "blinding": ["participants"], "analysis_set": "ITT",
                "arms": [{"label": "tirzepatide", "n_randomized": 100, "n_analyzed": 95}],
                "harms": ["nausea"]},
    }]
    claims = build_claims("s_1", drafts, study_type="rct")
    c = claims[0]
    assert c.rct.registration_id == "NCT01"
    assert c.rct.arms[0].n_analyzed == 95
    assert c.outcome.is_primary is True


def test_rct_absent_is_none():
    drafts = [{"outcome": {"label": "o"}, "population": {"label": "p"},
               "intervention": {"label": "i"}}]
    assert build_claims("s_1", drafts)[0].rct is None


def test_build_transparency_from_first_carrier():
    drafts = [{"outcome": {"label": "o"}},
              {"transparency": {"funding": "NIH", "conflicts": "none"}}]
    t = build_transparency(drafts)
    assert t.funding == "NIH"
    assert build_transparency([{"outcome": {"label": "o"}}]) is None
```

- [ ] **Step 2: run, expect ImportError on build_transparency.**
- [ ] **Step 3: implement** in `claims.py`:
  - Import `Arm, RCTMethods, Transparency` from models.
  - Add `is_primary` to `_facet`: read `d.get("is_primary")` (bool|None) → pass `is_primary=...` to `Facet(...)` (coerce: `ip = d.get("is_primary"); is_primary=ip if isinstance(ip, bool) else None`).
  - Add builders:
    ```python
    def _arm(d: Any) -> "Arm | None":
        if not isinstance(d, dict) or not d.get("label"):
            return None
        def _i(k):
            v = d.get(k)
            return int(v) if isinstance(v, int) else None
        return Arm(label=str(d["label"]), n_randomized=_i("n_randomized"),
                   n_analyzed=_i("n_analyzed"))


    def _rct(d: Any) -> "RCTMethods | None":
        if not isinstance(d, dict):
            return None
        arms = [a for a in (_arm(x) for x in (d.get("arms") or [])) if a is not None]
        r = RCTMethods(
            registration_id=d.get("registration_id"),
            randomization_method=d.get("randomization_method"),
            allocation_concealment=d.get("allocation_concealment"),
            blinding=_str_list(d.get("blinding")),
            arms=arms,
            analysis_set=d.get("analysis_set"),
            harms=_str_list(d.get("harms")))
        return r if r.model_dump(exclude_none=True, exclude_defaults=True) else None


    def build_transparency(drafts: list[dict[str, Any]]) -> "Transparency | None":
        for d in drafts:
            t = d.get("transparency") if isinstance(d, dict) else None
            if not isinstance(t, dict):
                continue
            tr = Transparency(funding=t.get("funding"), conflicts=t.get("conflicts"),
                              code_availability=t.get("code_availability"),
                              protocol_url=t.get("protocol_url"),
                              data_sharing=t.get("data_sharing"))
            if tr.model_dump(exclude_none=True, exclude_defaults=True):
                return tr
        return None
    ```
  - In `build_claims`, after `rwe = _rwe(...)`: `rct = _rct(d.get("rct"))`; add `rct=rct,` to the `Claim(...)` constructor.
- [ ] **Step 4: PASS. Step 5: full suite. Step 6: commit** `feat(extract): map rct + transparency + is_primary from drafts (Tier 2)`.

---

### Task 3: extract_run.py — copy transparency onto Study

**Files:** Modify `src/living_evidence/tools/pipeline/extract_run.py`. Test: extend `tests/test_extraction_tier2_claims.py` or a pipeline test.

- [ ] **Step 1: failing test** (append to `tests/test_extraction_tier2_claims.py`):

```python
def test_extract_run_writes_transparency(tmp_path):
    import json
    from living_evidence.tools.schema.models import Study, VenueType
    from living_evidence.tools.schema.mdio import write_node, read_node
    from living_evidence.tools.extract.extractor import FakeExtractor
    from living_evidence.tools.pipeline.extract_run import run_extract
    (tmp_path / "studies").mkdir(); (tmp_path / "claims").mkdir()
    (tmp_path / "fulltext").mkdir()
    s = Study(study_id="s_1", venue_type=VenueType.peer_reviewed_journal, title="T",
              study_type="rct", body="text", lifecycle_status="accepted",
              identifiers={"pmid": "1"})
    write_node(s, tmp_path / "studies" / "s_1.json", body="text")
    drafts = [{"outcome": {"label": "o"}, "population": {"label": "p"},
               "intervention": {"label": "i"},
               "transparency": {"funding": "NIH"}}]
    # local full text so resolve uses the body; FakeExtractor returns drafts
    run_extract(tmp_path, FakeExtractor(drafts), verifier=None,
                resolve_text=lambda study: ("text", None, "local"))
    again = read_node(tmp_path / "studies" / "s_1.json")
    assert again.transparency.funding == "NIH"
```

NOTE to implementer: confirm `run_extract`'s real signature first (it may take a `resolve`/`fulltext` callable or read `fulltext/<id>.xml`). Adapt the test's invocation to the actual signature — the assertion (Study gains `transparency`) is the contract. If wiring a custom resolver is awkward, drop a `fulltext/s_1.xml` instead and call `run_extract(tmp_path, FakeExtractor(drafts), verifier=None)`.

- [ ] **Step 2: run, expect FAIL (transparency None).**
- [ ] **Step 3: implement** in `extract_run.py`, right after the synthesis block:

```python
        from living_evidence.tools.extract.claims import build_transparency
        transparency = build_transparency(drafts)
        if transparency is not None:
            study = study.model_copy(update={"transparency": transparency})
            write_node(study, study_path)
```

(Place the import at module top with the existing `from ...claims import build_claims, build_synthesis` → add `build_transparency`.)
- [ ] **Step 4: PASS. Step 5: full suite. Step 6: commit** `feat(extract): persist study-level transparency block (Tier 2)`.

---

### Task 4: extractor prompt — rct tier block + transparency + is_primary

**Files:** Modify `src/living_evidence/agent/openrouter_extractor.py`. Test `tests/test_extractor_prompt_tier2.py`.

- [ ] **Step 1: failing test**

```python
# tests/test_extractor_prompt_tier2.py
from living_evidence.agent.openrouter_extractor import _system_for


def test_rct_tier_block_present_only_for_rct():
    rct = _system_for("rct")
    assert "RANDOMIZED" in rct.upper() or "RCT" in rct
    assert '"rct"' in rct                    # the rct JSON object spec
    assert "allocation_concealment" in rct
    assert "arms" in rct
    # not present in a non-rct tier
    assert "allocation_concealment" not in _system_for("case_report")


def test_transparency_and_is_primary_in_base_tail_all_tiers():
    for st in ("primary", "synthesis", "rct", "case_report"):
        s = _system_for(st)
        assert "transparency" in s            # cross-cutting, always offered
        assert "is_primary" in s              # outcome flag, always offered
```

- [ ] **Step 2: run, expect FAIL.**
- [ ] **Step 3: implement** in `openrouter_extractor.py`:
  - Add an `"rct"` entry to `_TIER_BLOCKS`:
    ```python
    "rct": (
        "This paper is a RANDOMIZED CONTROLLED TRIAL: capture each primary and "
        "secondary outcome as a claim, marking the trial's primary outcome with "
        "the outcome facet's \"is_primary\": true. On ANY ONE claim add an \"rct\" "
        'object (CONSORT): {"registration_id": str|null, "randomization_method": '
        'str|null, "allocation_concealment": str|null, "blinding": [str], '
        '"arms": [{"label": str, "n_randomized": int|null, "n_analyzed": int|null}], '
        '"analysis_set": "ITT"|"mITT"|"per_protocol"|null, "harms": [str]}.'
    ),
    ```
  - In `_BASE_TAIL`, extend the outcome-facet description to mention `is_primary` (e.g. after `"outcome" may also carry "level": ...`): add `; the outcome facet may also carry "is_primary": true for the study's primary outcome`.
  - In `_BASE_TAIL`, add a cross-cutting transparency spec (mirroring how synthesis is described but cross-cutting — append before the final "Leave any field value null" sentence):
    ```
    '  on ANY ONE claim you may add a study-level "transparency" object: '
    '{"funding": str|null, "conflicts": str|null, "code_availability": str|null, '
    '"protocol_url": str|null, "data_sharing": str|null};\n'
    ```
- [ ] **Step 4: PASS. Step 5: full suite. Step 6: commit** `feat(extractor): rct tier prompt + transparency + is_primary (Tier 2)`.

---

## Post-plan
- Full suite green.
- Self-review the diff (mapping symmetry, back-compat, no hard-fail).
- Update spec status (Tier 2 SHIPPED) + memory.
- (RCT studies are excluded under the default `rwd` focus, so `rct` only populates under `--focus all`; `transparency` + `is_primary` populate for all tiers immediately.)
