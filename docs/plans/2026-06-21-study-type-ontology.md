# Study-Type Ontology Redesign Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the flat, fallthrough `Study.study_type` with a grounded two-level ontology (`study_class` + `study_design` + NCIT `design_code`), detected PubMed-PublicationType-first with an LLM-judge backstop, so human-molecular and non-research papers stop being mis-bucketed as observational primary evidence.

**Architecture:** A deterministic `classify_study` (MeSH PublicationType → class/design, returns `None` when PubMed gives only the generic `Journal Article`) runs at digest; the relevance judge supplies a class/design backstop when Layer 1 returns `None`. `study_class` drives RWD screening; `study_design` drives extractor routing. `study_type` survives as a **derived `@computed_field`** mapping (class, design) back to the extractor's existing tier vocabulary, so every existing `study_type` consumer keeps working unchanged.

**Tech Stack:** Python 3.13, pydantic v2 models, pytest, stdlib only. Repo `~/workspace/living-evidence`, `.venv` (uv-managed, no `pip`), run tests with `.venv/bin/python -m pytest`.

## Global Constraints

- No new dependency.
- Legacy JSON loads unchanged: a back-compat test must prove a store node with only the old `study_type` key still loads and round-trips.
- NCIT `design_code` values are taken from the verified crosswalk table only; an unresolved design has `design_code=None`. Never invent an NCIT id.
- Screening is fail-OPEN: a study is NEVER dropped because classification failed (judge unreachable / out-of-vocab class → keep, `study_class=None`, `needs_review=True`).
- `study_type` is a derived `@computed_field`, NOT a stored field — its value is the extractor tier token (`primary`/`case_report`/`synthesis`/`rct`), preserving all existing extractor + khoury + payload consumers.
- TDD: failing test first, confirm fail, implement, confirm pass. Offline fixtures only — no network, no LLM, no `datetime.now()`/`random` in test paths.
- Solo commits directly to master (no PR).
- This is spec #1 of 2; the text-facet `field_corrections` relabel fix is a SEPARATE later spec — out of scope here.

## Controlled vocabulary (use these exact strings everywhere)

Classes: `interventional`, `observational`, `synthesis`, `preclinical_human`, `preclinical_animal`, `basic_invitro`, `non_research`.
Designs (only where applicable): `rct`, `nonrandomized_trial`, `cohort`, `case_control`, `cross_sectional`, `case_report`, `systematic_review`, `meta_analysis`, `narrative_review`.

NCIT crosswalk (verified via BioPortal 2026-06-21; `None` where no exact concept):
```
class:  interventional=C98388  observational=C16084  synthesis=None
        preclinical_human=C15862  preclinical_animal=C93130  basic_invitro=C15263  non_research=C223335
design: rct=C15417  nonrandomized_trial=C93043  cohort=C15208  case_control=C15197
        cross_sectional=C53310  case_report=C15362  meta_analysis=C17886
        systematic_review=None  narrative_review=C42729
```

Extractor tier mapping — `study_type` computed field returns the existing tier token the extractor already understands:
```
interventional/*                     -> "rct"
observational + case_report          -> "case_report"
observational + (anything else/None) -> "primary"
synthesis/*                          -> "synthesis"
preclinical_human|preclinical_animal|basic_invitro|non_research -> "primary"
study_class is None                  -> None
```

---

### Task 1: Ontology constants + `classify_study` (Layer 1)

**Files:**
- Modify: `src/living_evidence/tools/sources/design.py`
- Test: `tests/test_classify_study.py`

**Interfaces:**
- Produces:
  - `classify_study(pub_types: list[str] | None, title: str | None) -> tuple[str, str | None, str | None] | None` — returns `(study_class, study_design, design_code)` from MeSH PublicationType + title backstops; returns `None` when nothing matches (incl. bare `Journal Article`).
  - Module constants: `STUDY_CLASSES: frozenset`, `NCIT_CLASS: dict[str,str|None]`, `NCIT_DESIGN: dict[str,str|None]`, `TIER_FOR` (the extractor-tier map above, used by Task 2).
- Consumes: the existing `_SYNTHESIS_PT`, `_RCT_PT`, `_EDITORIAL_PT`, `_SYNTHESIS_TITLE_RE`, `_CASE_TITLE_RE`, `_RCT_TITLE_RE`, `_TTE_TITLE_RE` in this module.

- [ ] **Step 1: Write the failing tests**

Create `tests/test_classify_study.py`:

```python
from living_evidence.tools.sources.design import classify_study


def test_rct_publication_type():
    assert classify_study(["Randomized Controlled Trial"], "X") == ("interventional", "rct", "C15417")


def test_meta_analysis_and_systematic_review():
    assert classify_study(["Meta-Analysis"], "X") == ("synthesis", "meta_analysis", "C17886")
    assert classify_study(["Systematic Review"], "X") == ("synthesis", "systematic_review", None)


def test_bare_review_is_narrative():
    assert classify_study(["Review"], "A mechanistic overview") == ("synthesis", "narrative_review", "C42729")


def test_case_report_publication_type():
    assert classify_study(["Case Reports", "Journal Article"], "X") == ("observational", "case_report", "C15362")


def test_editorial_family_is_non_research():
    for pt in ("Editorial", "Comment", "Letter", "News"):
        assert classify_study([pt], "X") == ("non_research", None, "C223335")


def test_bare_journal_article_returns_none():
    # PubMed under-tags recent papers; the generic type resolves to nothing.
    assert classify_study(["Journal Article"], "A cohort study of GLP-1 and cancer") is None


def test_title_backstops():
    assert classify_study([], "A systematic review and meta-analysis")[:2] == ("synthesis", "meta_analysis")
    assert classify_study([], "GLP-1 in cancer: a case report")[:2] == ("observational", "case_report")
    assert classify_study([], "A randomized controlled trial of semaglutide")[:2] == ("interventional", "rct")


def test_target_trial_emulation_not_rct():
    # TTE is observational; the RCT title backstop must not claim it.
    assert classify_study([], "Target trial emulation of GLP-1 and cancer risk") is None
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv/bin/python -m pytest tests/test_classify_study.py -q`
Expected: FAIL with `ImportError: cannot import name 'classify_study'`

- [ ] **Step 3: Add constants + `classify_study`**

In `src/living_evidence/tools/sources/design.py`, after the existing tier constants and regexes, add:

```python
STUDY_CLASSES = frozenset({
    "interventional", "observational", "synthesis",
    "preclinical_human", "preclinical_animal", "basic_invitro", "non_research",
})

NCIT_CLASS = {
    "interventional": "C98388", "observational": "C16084", "synthesis": None,
    "preclinical_human": "C15862", "preclinical_animal": "C93130",
    "basic_invitro": "C15263", "non_research": "C223335",
}
NCIT_DESIGN = {
    "rct": "C15417", "nonrandomized_trial": "C93043",
    "cohort": "C15208", "case_control": "C15197", "cross_sectional": "C53310",
    "case_report": "C15362", "meta_analysis": "C17886",
    "systematic_review": None, "narrative_review": "C42729",
}


def _code_for(study_class: str, study_design: str | None) -> str | None:
    """The NCIT code for the most specific resolved level: the design code when a
    design is set and known, else the class code. None when neither resolves."""
    if study_design is not None:
        return NCIT_DESIGN.get(study_design)
    return NCIT_CLASS.get(study_class)


def classify_study(pub_types: list[str] | None,
                   title: str | None) -> "tuple[str, str | None, str | None] | None":
    """Layer-1 deterministic study classification from MeSH PublicationType + a
    title backstop. Returns (study_class, study_design, design_code), or None when
    nothing matches (incl. a bare 'Journal Article') — None means 'PubMed did not
    resolve this; ask the judge', NOT a fallthrough class."""
    pts = {(p or "").strip().lower() for p in (pub_types or [])}
    title = title or ""

    def out(cls: str, design: str | None) -> "tuple[str, str | None, str | None]":
        return cls, design, _code_for(cls, design)

    # synthesis first (a meta-analysis OF rcts must not be read as an rct)
    if "meta-analysis" in pts or _SYNTHESIS_TITLE_RE.search(title):
        return out("synthesis", "meta_analysis")
    if "systematic review" in pts:
        return out("synthesis", "systematic_review")
    if pts & _RCT_PT or (_RCT_TITLE_RE.search(title) and not _TTE_TITLE_RE.search(title)):
        return out("interventional", "rct")
    if "case reports" in pts or _CASE_TITLE_RE.search(title):
        return out("observational", "case_report")
    if "review" in pts:
        return out("synthesis", "narrative_review")
    if pts & _EDITORIAL_PT:
        return out("non_research", None)
    return None
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv/bin/python -m pytest tests/test_classify_study.py -q`
Expected: PASS (8 passed)

- [ ] **Step 5: Commit**

```bash
git add src/living_evidence/tools/sources/design.py tests/test_classify_study.py
git commit -m "feat(design): classify_study — 2-level ontology Layer-1 classifier"
```

---

### Task 2: Study model — class/design fields + derived `study_type` + migration

**Files:**
- Modify: `src/living_evidence/tools/schema/models.py` (the `Study` class, lines ~254-281)
- Test: `tests/test_study_type_migration.py`

**Interfaces:**
- Consumes: `TIER_FOR`-style mapping logic (replicated here as a module-level dict; design.py's `classify_study` is not imported into models.py to avoid a tools→tools import from the schema layer).
- Produces:
  - `Study.study_class: str | None`, `Study.study_design: str | None`, `Study.design_code: str | None` (stored fields).
  - `Study.study_type` as a pydantic `@computed_field` (read-only) returning the extractor tier token.
  - A `model_validator(mode="before")` that migrates a legacy stored `study_type` into `study_class`/`study_design` when `study_class` is absent.

- [ ] **Step 1: Write the failing tests**

Create `tests/test_study_type_migration.py`:

```python
import json
from living_evidence.tools.schema.models import Study, VenueType
from living_evidence.tools.schema.mdio import write_node, read_node


def _study(**kw):
    return Study(study_id="s_1", venue_type=VenueType.peer_reviewed_journal, **kw)


def test_new_fields_and_computed_study_type():
    s = _study(study_class="observational", study_design="cohort", design_code="C15208")
    assert s.study_type == "primary"           # observational + non-case_report -> primary tier
    s2 = _study(study_class="observational", study_design="case_report")
    assert s2.study_type == "case_report"
    s3 = _study(study_class="interventional", study_design="rct")
    assert s3.study_type == "rct"
    s4 = _study(study_class="synthesis", study_design="meta_analysis")
    assert s4.study_type == "synthesis"
    s5 = _study(study_class="preclinical_human")
    assert s5.study_type == "primary"          # no dedicated extractor tier -> base/primary
    s6 = _study()                              # unclassified
    assert s6.study_type is None


def test_legacy_study_type_migrates_on_load():
    legacy = {"node_type": "study", "study_id": "s_1",
              "venue_type": "peer-reviewed-journal", "study_type": "primary"}
    s = Study.model_validate(legacy)
    assert s.study_class == "observational"
    assert s.study_design is None
    s_cr = Study.model_validate({**legacy, "study_type": "case_report"})
    assert (s_cr.study_class, s_cr.study_design) == ("observational", "case_report")
    s_syn = Study.model_validate({**legacy, "study_type": "synthesis"})
    assert s_syn.study_class == "synthesis"
    s_rct = Study.model_validate({**legacy, "study_type": "rct"})
    assert (s_rct.study_class, s_rct.study_design) == ("interventional", "rct")


def test_legacy_round_trips_through_store(tmp_path):
    legacy = {"node_type": "study", "study_id": "s_1",
              "venue_type": "peer-reviewed-journal", "study_type": "case_report"}
    p = tmp_path / "s_1.json"
    p.write_text(json.dumps(legacy), encoding="utf-8")
    s = read_node(p)
    assert s.study_class == "observational" and s.study_design == "case_report"
    write_node(s, p)                            # must not raise
    s2 = read_node(p)
    assert s2.study_type == "case_report"


def test_new_class_wins_over_legacy_key():
    # If both present, the explicit class is authoritative; legacy key ignored.
    s = Study.model_validate({"node_type": "study", "study_id": "s_1",
                              "venue_type": "peer-reviewed-journal",
                              "study_type": "primary", "study_class": "preclinical_human"})
    assert s.study_class == "preclinical_human"
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv/bin/python -m pytest tests/test_study_type_migration.py -q`
Expected: FAIL (`study_class` is not a field / `study_type` still a stored str)

- [ ] **Step 3: Edit the Study model**

In `src/living_evidence/tools/schema/models.py`, add imports near the top if absent:

```python
from pydantic import computed_field, model_validator
```

Replace the `study_type: str | None = None` line in `Study` with the three stored fields:

```python
    study_class: str | None = None      # ontology top class (observational/interventional/...)
    study_design: str | None = None     # subcategory where applicable (cohort/rct/case_report/...)
    design_code: str | None = None       # NCIT concept code for the resolved class/design
```

Add these module-level maps just above the `Study` class:

```python
# Reverse map: a legacy flat study_type -> (study_class, study_design).
_LEGACY_TO_CLASS = {
    "primary": ("observational", None),
    "case_report": ("observational", "case_report"),
    "synthesis": ("synthesis", None),
    "rct": ("interventional", "rct"),
    "narrative_review": ("synthesis", "narrative_review"),
    "editorial": ("non_research", None),
}
```

Inside the `Study` class body, add the migration validator and the computed alias:

```python
    @model_validator(mode="before")
    @classmethod
    def _migrate_legacy_study_type(cls, data):
        # Back-compat: a node persisted with only the flat `study_type` gets its
        # class/design backfilled on load. An explicit study_class always wins.
        if isinstance(data, dict) and not data.get("study_class"):
            legacy = data.get("study_type")
            if legacy in _LEGACY_TO_CLASS:
                klass, design = _LEGACY_TO_CLASS[legacy]
                data["study_class"] = klass
                data["study_design"] = design
        if isinstance(data, dict):
            data.pop("study_type", None)   # never store it; it is derived
        return data

    @computed_field
    @property
    def study_type(self) -> str | None:
        """Derived extractor-tier token (primary/case_report/synthesis/rct) from
        the ontology, so existing extractor + khoury + payload consumers are
        unchanged. None when unclassified."""
        c, d = self.study_class, self.study_design
        if c is None:
            return None
        if c == "interventional":
            return "rct"
        if c == "synthesis":
            return "synthesis"
        if c == "observational":
            return "case_report" if d == "case_report" else "primary"
        return "primary"   # preclinical_*/basic_invitro/non_research -> base prompt
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv/bin/python -m pytest tests/test_study_type_migration.py -q`
Expected: PASS (5 passed)

- [ ] **Step 5: Run the full suite (the computed-field change is wide-reach)**

Run: `.venv/bin/python -m pytest -q`
Expected: most pass; any failures are call sites that constructed `Study(study_type=...)` directly — those are addressed in Task 3 (dedup) and the test fixtures across the suite. Note which fail and confirm they are only `study_type=`-constructor sites; if a non-construction consumer fails, STOP and report (it means the computed field broke a reader).

- [ ] **Step 6: Commit**

```bash
git add src/living_evidence/tools/schema/models.py tests/test_study_type_migration.py
git commit -m "feat(model): Study study_class/study_design/design_code + derived study_type + legacy migration"
```

---

### Task 3: dedup digest — wire Layer-1 `classify_study`

**Files:**
- Modify: `src/living_evidence/tools/sources/dedup.py` (lines ~108-115)
- Test: `tests/test_dedup_classify.py`

**Interfaces:**
- Consumes: `classify_study` (Task 1); `Study` with `study_class`/`study_design`/`design_code` (Task 2).
- Produces: digest sets the three ontology fields on each `Study` (all `None` when `classify_study` returns `None`).

- [ ] **Step 1: Write the failing test**

Create `tests/test_dedup_classify.py`:

```python
from living_evidence.tools.sources.dedup import dedup_to_studies


class _Rec:
    # Minimal record duck-type matching what dedup_to_studies reads.
    def __init__(self, pub_types, title, pmid):
        self.pmid = pmid; self.doi = None; self.raw_id = pmid
        self.source = "pubmed"; self.venue_type = "peer-reviewed-journal"
        self.year = 2026; self.title = title; self.pub_types = pub_types
        self.nct_refs = []


def test_digest_sets_ontology_fields_from_pubtypes():
    studies = dedup_to_studies([_Rec(["Case Reports", "Journal Article"], "A case of X", "1")])
    s = studies[0]
    assert (s.study_class, s.study_design, s.design_code) == ("observational", "case_report", "C15362")


def test_digest_leaves_ontology_none_for_bare_journal_article():
    studies = dedup_to_studies([_Rec(["Journal Article"], "A cohort study", "2")])
    s = studies[0]
    assert s.study_class is None and s.study_design is None and s.design_code is None
```

(If the real record type differs from `_Rec`, mirror the construction used in the existing `tests/` for dedup — check `tests/test_dedup*.py` for the canonical record fixture and reuse it.)

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/python -m pytest tests/test_dedup_classify.py -q`
Expected: FAIL (`study_class` is None even for Case Reports — dedup still calls the old classifier)

- [ ] **Step 3: Edit dedup**

In `src/living_evidence/tools/sources/dedup.py`, change the import at line ~10 from `classify_design_tier` to `classify_study`, and replace lines ~108-114:

```python
        pub_types = sorted({pt for m in members for pt in (m.pub_types or [])})
        classified = classify_study(pub_types, title)
        study_class, study_design, design_code = classified if classified else (None, None, None)

        studies.append(Study(
            study_id=study_id, venue_type=venue_type, identifiers=identifiers,
            sources=sources, trials=trials, title=title, year=year,
            pub_types=pub_types, study_class=study_class, study_design=study_design,
            design_code=design_code,
            lifecycle_status=LifecycleStatus.found,
        ))
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv/bin/python -m pytest tests/test_dedup_classify.py -q`
Expected: PASS (2 passed)

- [ ] **Step 5: Commit**

```bash
git add src/living_evidence/tools/sources/dedup.py tests/test_dedup_classify.py
git commit -m "feat(dedup): set study_class/study_design/design_code via classify_study"
```

---

### Task 4: Re-key RWD focus + khoury to study_class

**Files:**
- Modify: `src/living_evidence/tools/sources/design.py` (`FOCUS_PRESETS`, keep `resolve_excluded_tiers`/`resolve_focus_name` signatures)
- Modify: `src/living_evidence/tools/mismatch/compute.py` (`_KHOURY`, `khoury_tier` + its one call site at line ~86 to read `study_class`)
- Test: `tests/test_focus_classes.py`, and extend khoury coverage in `tests/test_focus_classes.py`

**Interfaces:**
- Consumes: `STUDY_CLASSES` (Task 1); `Study.study_class` (Task 2).
- Produces: `FOCUS_PRESETS` keyed on classes; `khoury_tier(study_class)` reading the class vocabulary.

- [ ] **Step 1: Write the failing tests**

Create `tests/test_focus_classes.py`:

```python
from living_evidence.tools.sources.design import resolve_excluded_tiers, FOCUS_PRESETS
from living_evidence.tools.mismatch.compute import khoury_tier


def test_rwd_keeps_only_observational():
    excl = resolve_excluded_tiers("rwd")
    assert "observational" not in excl
    for c in ("interventional", "synthesis", "preclinical_human",
              "preclinical_animal", "basic_invitro", "non_research"):
        assert c in excl


def test_all_keeps_observational_interventional_synthesis():
    excl = resolve_excluded_tiers("all")
    for c in ("observational", "interventional", "synthesis"):
        assert c not in excl
    for c in ("preclinical_human", "preclinical_animal", "basic_invitro", "non_research"):
        assert c in excl


def test_khoury_on_classes():
    # translational spectrum keyed on study_class
    assert khoury_tier("preclinical_animal") <= 1
    assert khoury_tier("preclinical_human") <= 1
    assert khoury_tier("interventional") == 2
    assert khoury_tier("observational") == 3
    assert khoury_tier("synthesis") == 4
    assert khoury_tier(None) == 3
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv/bin/python -m pytest tests/test_focus_classes.py -q`
Expected: FAIL (presets still hold the old tier names; khoury map keyed on `primary`/`rct`)

- [ ] **Step 3: Re-key the presets and khoury map**

In `design.py`, replace `FOCUS_PRESETS`/`DEFAULT_FOCUS`:

```python
FOCUS_PRESETS = {
    "rwd": frozenset({"interventional", "synthesis", "preclinical_human",
                      "preclinical_animal", "basic_invitro", "non_research"}),
    "all": frozenset({"preclinical_human", "preclinical_animal",
                      "basic_invitro", "non_research"}),
}
DEFAULT_FOCUS = "rwd"
```

Leave `resolve_excluded_tiers` / `resolve_focus_name` bodies unchanged (they already read `FOCUS_PRESETS`).

In `src/living_evidence/tools/mismatch/compute.py`, replace `_KHOURY` (lines ~18-22):

```python
# Khoury T0-T4 translational spectrum, keyed on study_class (RWD-centric v1).
_KHOURY = {
    "preclinical_animal": 0, "basic_invitro": 0,
    "preclinical_human": 1, "interventional": 2,
    "observational": 3, "non_research": 4, "synthesis": 4,
}
_KHOURY_DEFAULT = 3  # unknown/None -> observational default
```

And change the call site at line ~86 from `khoury_tier(s.study_type if s else None)` to `khoury_tier(s.study_class if s else None)`. Rename the `khoury_tier` parameter from `study_type` to `study_class` for clarity (line ~67-68).

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv/bin/python -m pytest tests/test_focus_classes.py -q`
Expected: PASS (3 passed)

- [ ] **Step 5: Commit**

```bash
git add src/living_evidence/tools/sources/design.py src/living_evidence/tools/mismatch/compute.py tests/test_focus_classes.py
git commit -m "feat(focus,mismatch): re-key RWD presets + khoury to study_class"
```

---

### Task 5: Judge backstop — carry class/design on the Relevance verdict

**Files:**
- Modify: `src/living_evidence/tools/schema/models.py` (`Relevance`)
- Modify: `src/living_evidence/agent/openrouter_relevance_judge.py` (prompt + parse to emit class/design) — confirm the exact filename in `agent/`; it is the `OpenRouterRelevanceJudge` used by `DualReviewerRelevanceJudge`.
- Test: `tests/test_relevance_studytype.py`

**Interfaces:**
- Consumes: `Relevance` model.
- Produces: `Relevance.study_class: str | None`, `Relevance.study_design: str | None` (optional fields the judge may populate). The `RelevanceJudge.judge(...)` signature is UNCHANGED (still returns `Relevance`); the classification rides on the returned verdict.

- [ ] **Step 1: Write the failing test**

Create `tests/test_relevance_studytype.py`:

```python
from living_evidence.tools.schema.models import Relevance


def test_relevance_carries_optional_studytype():
    r = Relevance(relevant=True, study_class="preclinical_human", study_design=None)
    assert r.study_class == "preclinical_human"
    r2 = Relevance(relevant=True)               # optional -> None
    assert r2.study_class is None and r2.study_design is None
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/python -m pytest tests/test_relevance_studytype.py -q`
Expected: FAIL (`Relevance` has no `study_class`)

- [ ] **Step 3: Add the fields + judge emission**

In `models.py`, add to `class Relevance`:

```python
    study_class: str | None = None     # judge-assigned ontology class (Layer-2 backstop)
    study_design: str | None = None    # judge-assigned subcategory (optional)
```

In the OpenRouter relevance judge (`agent/`), extend the prompt to also ask for `study_class` (one of the seven controlled values) and optional `study_design`, and parse them onto the returned `Relevance`. Constrain: if the model returns a `study_class` not in `STUDY_CLASSES` (import from `tools.sources.design`), set it to `None` (out-of-vocab is dropped, not stored). The dual-reviewer judge passes the verdict through unchanged (it already returns the chosen reviewer's `Relevance`); no extra reconciliation of class is needed for v1 — the tiebreaker's verdict carries its class.

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/python -m pytest tests/test_relevance_studytype.py -q`
Expected: PASS (1 passed)

- [ ] **Step 5: Run the judge's existing tests (no regression in agent/)**

Run: `.venv/bin/python -m pytest tests/ -q -k "relevance or judge or dual_reviewer"`
Expected: PASS (existing judge tests still green; the new optional fields default to None).

- [ ] **Step 6: Commit**

```bash
git add src/living_evidence/tools/schema/models.py src/living_evidence/agent/openrouter_relevance_judge.py tests/test_relevance_studytype.py
git commit -m "feat(judge): Relevance carries judge-assigned study_class/study_design (Layer-2)"
```

---

### Task 6: find_digest — re-order screening + apply Layer-2 class

**Files:**
- Modify: `src/living_evidence/tools/pipeline/find_digest.py` (lines ~108-134)
- Test: `tests/test_find_digest_ontology.py`

**Interfaces:**
- Consumes: `Study.study_class` (Task 2), `excluded` set of classes (Task 4), judge verdict carrying `study_class`/`study_design` (Task 5).
- Produces: screening that (a) rejects a Layer-1-known excluded class before the judge; (b) for an unclassified study, applies the judge's class/design then screens on it; (c) fail-OPEN keeps a still-unclassified study with `needs_review=True`.

- [ ] **Step 1: Write the failing tests**

Create `tests/test_find_digest_ontology.py`. Use the existing find_digest test harness as the template (check `tests/test_find_digest*.py` for the canonical store/record fixtures and the `run_find_digest` call). The new assertions:

```python
# (Construct a store + records via the existing harness; pseudocode for the asserts.)
# 1. A study Layer-1-classified preclinical? No — Layer 1 never yields preclinical;
#    that comes from the judge. So:
# CD8+ fixture: pub_types=["Journal Article"], title molecular -> Layer1 None ->
#    FakeJudge returns Relevance(relevant=True, study_class="preclinical_human")
#    -> study lands REJECTED under rwd focus (preclinical_human excluded),
#    and the persisted study has study_class == "preclinical_human".
# 2. News fixture: pub_types=["News"] -> Layer1 non_research -> rejected BEFORE judge
#    (judge never called for it); reason mentions design type.
# 3. Fail-open: Layer1 None + judge returns Relevance(relevant=True, study_class=None)
#    (out-of-vocab dropped) -> study KEPT (accepted), needs_review True.
```

Write these as concrete tests against `run_find_digest` with a `FakeJudge` whose verdict map keys on title, `focus="rwd"`, and assert the destination dir (`studies/` vs `_rejected/`) and the persisted `study_class`/`needs_review`. Model the fixture on the existing find_digest test file exactly.

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv/bin/python -m pytest tests/test_find_digest_ontology.py -q`
Expected: FAIL (screening still reads `study_type`/old tiers; judge class not applied)

- [ ] **Step 3: Edit the screening loop**

In `find_digest.py`, replace the screen + judge block (lines ~108-134) so it reads `study_class` and applies the judge backstop. The shape:

```python
    accepted = queued = rejected = flagged = 0
    for study in studies:
        # Layer-1 deterministic screen: a study whose class is already known AND
        # excluded by the focus is rejected before the (costly) judge.
        if study.study_class is not None and study.study_class in excluded:
            study = study.model_copy(update={"relevance": Relevance(
                relevant=False,
                reason=f"excluded by study class: {study.study_class}",
                judged_against=scope_label)})
            _place(study, rejected_dir, (studies_dir, queue_dir))
            rejected += 1
            continue

        abstract = _abstract_for(study, records)

        if judge is not None:
            try:
                verdict = judge.judge(query, scope, study.title, abstract)
            except JudgeUnreachable as exc:
                verdict = Relevance(relevant=None, reason=f"judge unreachable: {exc}",
                                    judged_against=scope_label)
            # Layer-2 backstop: adopt the judge's class/design only when Layer 1
            # left the study unclassified.
            upd = {"relevance": verdict}
            if study.study_class is None and verdict.study_class is not None:
                upd["study_class"] = verdict.study_class
                upd["study_design"] = verdict.study_design
                upd["design_code"] = _design_code(verdict.study_class, verdict.study_design)
            study = study.model_copy(update=upd)

            # If the judge resolved a class that the focus excludes, reject now.
            if study.study_class is not None and study.study_class in excluded:
                study = study.model_copy(update={"relevance": Relevance(
                    relevant=False,
                    reason=f"excluded by study class: {study.study_class}",
                    judged_against=scope_label)})
                _place(study, rejected_dir, (studies_dir, queue_dir))
                rejected += 1
                continue

            if verdict.relevant is False:
                _place(study, rejected_dir, (studies_dir, queue_dir))
                rejected += 1
                continue

            # Fail-OPEN: still unclassified after the judge -> keep, flag for a human.
            if study.study_class is None:
                study = study.model_copy(update={"needs_review": True,
                    "review_reasons": [*study.review_reasons,
                                       "study class unresolved (Layer-1 None + judge unclassified)"]})
        # ... existing citation-gate / accept path continues unchanged ...
```

Add a small import/helper for `_design_code` — reuse `design._code_for` (import it as `from living_evidence.tools.sources.design import _code_for as _design_code`). Keep the remainder of the loop (citation gate, accept, `accepted += 1`) exactly as it was after this block.

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv/bin/python -m pytest tests/test_find_digest_ontology.py -q`
Expected: PASS

- [ ] **Step 5: Run the full find_digest suite**

Run: `.venv/bin/python -m pytest tests/ -q -k "find_digest or find"`
Expected: PASS (existing find tests still green; the `excluded` set is now classes, which the focus presets supply).

- [ ] **Step 6: Commit**

```bash
git add src/living_evidence/tools/pipeline/find_digest.py tests/test_find_digest_ontology.py
git commit -m "feat(find): class-based screening + Layer-2 judge backstop (fail-open)"
```

---

### Task 7: Surface class/design in the review payload + full-suite green

**Files:**
- Modify: `src/living_evidence/tools/review/generate.py` (study payload, line ~103)
- Test: `tests/test_review_generate.py` (extend), then the whole suite

**Interfaces:**
- Consumes: `Study.study_class`/`study_design`/`study_type` (derived).
- Produces: the review-HTML study payload carries `study_class` + `study_design` alongside the existing `study_type`.

- [ ] **Step 1: Write the failing test**

Add to `tests/test_review_generate.py` (reuse its existing store fixture):

```python
def test_payload_carries_study_class_and_design(tmp_path):
    # build a store with one study + one claim via the file's existing helper,
    # set study_class="observational", study_design="cohort", generate, parse __DATA__.
    # assert the emitted study dict has study_class == "observational" and
    # study_design == "cohort" and study_type == "primary".
    ...
```

Model it exactly on the existing payload-assertion test in that file (it already parses the `__DATA__` JSON out of the generated HTML).

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/python -m pytest tests/test_review_generate.py -q -k study_class`
Expected: FAIL (payload lacks `study_class`)

- [ ] **Step 3: Edit the payload**

In `generate.py` line ~103, extend the study dict:

```python
            "title": s.title, "study_type": s.study_type,
            "study_class": s.study_class, "study_design": s.study_design,
            "links": _links(s.identifiers),
```

- [ ] **Step 4: Run the test to verify it passes**

Run: `.venv/bin/python -m pytest tests/test_review_generate.py -q -k study_class`
Expected: PASS

- [ ] **Step 5: Run the FULL suite and fix any remaining `study_type=` constructor fixtures**

Run: `.venv/bin/python -m pytest -q`
Expected: PASS. Any failure here is a test that constructs `Study(study_type=...)` or `Study(... study_type=)` directly — those now must use `study_class=`/`study_design=`. Update each such fixture to the ontology fields (mechanical). Confirm `extract_run`/`dual_extractor` still read `study.study_type` (the computed field) and route correctly — add no change there; just verify the existing extract tests pass.

- [ ] **Step 6: Commit**

```bash
git add -A
git commit -m "feat(review): surface study_class/study_design in review payload; suite green"
```

---

## Notes for the executor

- Push once at the end (`git push`) per solo-to-master, or after the final whole-branch review.
- Re-classifying the live glp1-cancer store (so the CD8+ thyroid study and the news item get the new classes) is a USAGE step after the code lands, NOT part of this plan. Do not run live LLM/network during implementation.
- The biggest cross-cutting risk is Task 2's computed `study_type`: it changes a stored field into a derived one. Task 2 Step 5 and Task 7 Step 5 are the safety nets — every `Study(study_type=...)` construction site (mostly test fixtures) must move to `study_class=`. Treat a failing NON-constructor consumer as a stop-and-report, not a fixture tweak.
- `agent/` LLM prompt edits (Task 5) are exercised offline via `FakeJudge`; the real OpenRouter path is validated later in a live run, not in CI.

## Self-review notes

- Spec coverage: schema (T2), Layer-1 classifier + NCIT crosswalk (T1), dedup wiring (T3), focus/khoury rekey (T4), judge backstop fields (T5), screening reorder + fail-open (T6), payload + migration proof + suite (T2/T7). All spec §Testing items map to a task test.
- The two non-exact NCIT codes (`systematic_review`, top-class `synthesis`) are encoded as `None` in the crosswalk (T1), never invented.
- `study_type` value vocabulary is unchanged for the extractor (computed field returns the legacy tier tokens), so `extract_run`/`dual_extractor` need no edit — verified by T7 Step 5.
