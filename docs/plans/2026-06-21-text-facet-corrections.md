# Text-Facet Field Corrections Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let a reviewer relabel a text-valued facet (e.g. `outcome.label` "enrichment" → "decreased") through the existing `field_corrections` overlay, so the relabel overwrites the field on read, carries lineage (`was`), and clears the stale canonical code so the next `normalize` re-codes from the corrected label.

**Architecture:** Three layers change, the synthesis chain does not. (1) Parse — `parse_correction` emits a `text` candidate; `record_verdict`/`import_reviews` stamp `was`. (2) Read-time apply — `apply_to_claim` gains a text branch that overwrites the field, nulls the facet `code` for a `*.label` relabel, and records a lineage reason. (3) Projection — a new `project_corrections(store)` writes corrected text onto pristine nodes and clears the affected code; it is folded into the front of `run_normalize`, whose coding loop re-codes every labelled facet from its label unconditionally and so picks up the corrected label.

**Tech Stack:** Python 3.13, pydantic v2 (`model_fields` annotation introspection), pytest. No new dependency, no schema change.

## Global Constraints

- Solo commits directly to `master` + push, no PRs (this repo's established workflow).
- DOCX author convention is irrelevant here; this is repo code only.
- Never invent ontology/NCIT codes — not in scope for this feature (no code is *assigned* here, only *cleared*).
- Test command: `.venv/bin/python -m pytest <path> -v` (run from repo root `~/workspace/living-evidence`).
- The full suite is 512 tests; `parse_correction`'s output shape changes (gains a `text` key), so the 4 existing exact-equality `parse_correction`/import tests are updated in Task 1 — every other test must still pass unchanged.
- `text` is set on the correction by the parser whenever the head is non-empty; the **applier** (not the parser) decides text-vs-numeric by resolving the field's pydantic type. A `text` value on a numeric-typed path (e.g. `finding.value`) is ignored.
- `Claim` is the single source of type truth — no enumerated whitelist of correctable paths.
- New helpers live next to `_set_path` in `tools/review/overlay.py`: `_get_path`, `_field_is_text`.
- `project_corrections` derives the slug as `Path(store).name` (same as `review-ui`/`reviews import`).

---

### Task 1: `parse_correction` emits a `text` candidate

**Files:**
- Modify: `src/living_evidence/tools/review/reviews_io.py:28-56` (`parse_correction`)
- Test: `tests/test_review_io.py`

**Interfaces:**
- Consumes: nothing new.
- Produces: `parse_correction(raw: str) -> dict` now returns `{value?, ci?, text?, note?}`. `text` = the head (raw minus a trailing ` — note`), set whenever the head is non-empty. `value`/`ci`/`note` are unchanged. The whole-string `{note: raw}` fallback for no-number strings is **removed** — a number-less string now returns `{text: <head>}`.

- [ ] **Step 1: Update the existing exact-equality tests to the new shape**

In `tests/test_review_io.py`, replace the three `parse_correction` tests and the import test with these (the numeric outputs now carry a junk `text` head; the note-only case becomes a text case):

```python
def test_parse_correction_value_ci_note():
    assert parse_correction("2.50 ci 0.49-12.86 — per Table 3") == {
        "value": 2.5, "ci": [0.49, 12.86], "text": "2.50 ci 0.49-12.86",
        "note": "per Table 3"}


def test_parse_correction_value_only():
    assert parse_correction("0.82") == {"value": 0.82, "text": "0.82"}


def test_parse_correction_text_only_when_no_number():
    assert parse_correction("looks wrong, check figure 3") == {
        "text": "looks wrong, check figure 3"}


def test_parse_correction_text_with_note():
    assert parse_correction("decreased — per Fig 2B") == {
        "text": "decreased", "note": "per Fig 2B"}
```

And update the import round-trip test's expectation (it gains the `text` key):

```python
def test_import_parses_raw_correction_to_structured(tmp_path):
    export = tmp_path / "e.json"
    export.write_text(json.dumps({"claims": {"ck_a": {
        "verdict": "approve",
        "field_corrections": {"finding.value": {"raw": "2.50 ci 0.49-12.86 — per Table 3"}}}}}))
    import_reviews(tmp_path, export, slug="glp1-cancer")
    saved = json.loads(reviews_path(tmp_path, "glp1-cancer").read_text())
    corr = saved["claims"]["ck_a"]["field_corrections"]["finding.value"]
    assert corr == {"value": 2.5, "ci": [0.49, 12.86], "text": "2.50 ci 0.49-12.86",
                    "note": "per Table 3"}
    assert "raw" not in corr
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `.venv/bin/python -m pytest tests/test_review_io.py -v`
Expected: FAIL — `test_parse_correction_value_ci_note`, `test_parse_correction_value_only`, the new `text_only`/`text_with_note`, and `test_import_parses_raw_correction_to_structured` fail because current `parse_correction` does not emit `text`.

- [ ] **Step 3: Add the `text` candidate to `parse_correction`**

In `src/living_evidence/tools/review/reviews_io.py`, replace the body of `parse_correction` (lines 28-56) with this. The only change is: capture the head as a `text` candidate and drop the `{note: raw}` no-number fallback.

```python
def parse_correction(raw: str) -> dict:
    """Parse a free-text correction into {value?, ci?, text?, note?}.

    value = leading numeric token; ci = the two numbers following 'ci';
    note = text after the separator (— / – / -); text = the head verbatim
    (raw minus a trailing ' — note'), set whenever the head is non-empty.
    The applier (not this parser) decides text-vs-numeric by field type, so a
    numeric correction also carries a junk `text` that a numeric field ignores."""
    out: dict = {}
    note = ""
    parts = _NOTE_SEP.split(raw, maxsplit=1)
    head = parts[0]
    if len(parts) > 1:
        note = parts[1].strip()
    # ci: the pair of numbers following the token 'ci'
    ci_idx = head.lower().find("ci")
    if ci_idx >= 0:
        ci_m = _CI.search(head[ci_idx + 2:])
        if ci_m:
            out["ci"] = [float(ci_m.group(1)), float(ci_m.group(2))]
        value_region = head[:ci_idx]
    else:
        value_region = head
    # value: leading numeric token of the value region only
    val_m = _LEAD_NUM.match(value_region)
    if val_m:
        out["value"] = float(val_m.group(1))
    # text: the head verbatim — the applier disambiguates by field type
    head_text = head.strip()
    if head_text:
        out["text"] = head_text
    if note:
        out["note"] = note
    return out
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `.venv/bin/python -m pytest tests/test_review_io.py -v`
Expected: PASS (all tests in the file).

- [ ] **Step 5: Commit**

```bash
git add src/living_evidence/tools/review/reviews_io.py tests/test_review_io.py
git commit -m "feat(review): parse_correction emits a text candidate (relabel support)"
```

---

### Task 2: apply-time typing helpers `_get_path` + `_field_is_text`

**Files:**
- Modify: `src/living_evidence/tools/review/overlay.py` (add helpers after `_set_path` at line 58)
- Test: `tests/test_review_overlay_typing.py` (new)

**Interfaces:**
- Consumes: the `Claim`/`Facet`/`Finding` models (already importable from `living_evidence.tools.schema.models`; `Claim` is already imported at `overlay.py:11`).
- Produces:
  - `_get_path(obj, dotted: str)` → reads a one-level-nested attribute (`'outcome.label'` → `obj.outcome.label`), returning `None` if any segment is missing.
  - `_field_is_text(model_cls, dotted: str) -> bool` → `True` iff the pydantic annotation at the dotted path resolves to `str` or `str | None`; `False` for `float`/`float | None` and for any path that does not resolve to a field.

- [ ] **Step 1: Write the failing test**

Create `tests/test_review_overlay_typing.py`:

```python
from living_evidence.tools.review.overlay import _field_is_text, _get_path
from living_evidence.tools.schema.models import Claim, Facet, Finding


def _claim():
    return Claim(claim_id="c_1", study_id="s_1", frame="PICO",
                 intervention=Facet(label="GLP-1 RA"),
                 outcome=Facet(label="enrichment", code="C_enr"),
                 population=Facet(label="T2D"),
                 finding=Finding(effect="OR", value=2.5, direction="increased"))


def test_field_is_text_true_for_label():
    assert _field_is_text(Claim, "outcome.label") is True


def test_field_is_text_false_for_numeric():
    assert _field_is_text(Claim, "finding.value") is False


def test_field_is_text_true_for_optional_str():
    assert _field_is_text(Claim, "finding.direction") is True


def test_field_is_text_false_for_unknown_path():
    assert _field_is_text(Claim, "outcome.lable") is False  # typo -> not a field


def test_get_path_reads_nested_value():
    c = _claim()
    assert _get_path(c, "outcome.label") == "enrichment"
    assert _get_path(c, "outcome.code") == "C_enr"


def test_get_path_missing_segment_is_none():
    c = _claim()
    assert _get_path(c, "comparator.label") is None  # comparator defaults to None
```

- [ ] **Step 2: Run the test to verify it fails**

Run: `.venv/bin/python -m pytest tests/test_review_overlay_typing.py -v`
Expected: FAIL with `ImportError: cannot import name '_field_is_text'`.

- [ ] **Step 3: Add the helpers to `overlay.py`**

In `src/living_evidence/tools/review/overlay.py`, add `import types` and `import typing` to the import block at the top (after `import json`), then insert these three functions immediately after `_set_path` (after line 58):

```python
def _get_path(obj, dotted: str):
    """Read a one-level-nested attribute, e.g. 'outcome.label' -> obj.outcome.label.
    Returns None if any segment is missing."""
    head, _, tail = dotted.partition(".")
    cur = getattr(obj, head, None)
    if tail:
        cur = getattr(cur, tail, None) if cur is not None else None
    return cur


def _strip_optional(ann):
    """Return the sole non-None member of an Optional/Union annotation, else ann."""
    origin = typing.get_origin(ann)
    if origin in (typing.Union, types.UnionType):
        non_none = [a for a in typing.get_args(ann) if a is not type(None)]
        if len(non_none) == 1:
            return non_none[0]
    return ann


def _field_is_text(model_cls, dotted: str) -> bool:
    """True iff the pydantic annotation at `dotted` (one level deep) is str or
    str | None. False for float/float | None and for any path that does not
    resolve to a field (unknown/typo -> note-only, never crash)."""
    head, _, tail = dotted.partition(".")
    f = getattr(model_cls, "model_fields", {}).get(head)
    if f is None:
        return False
    ann = f.annotation
    if tail:
        sub = _strip_optional(ann)
        subfields = getattr(sub, "model_fields", None)
        if not subfields:
            return False
        f2 = subfields.get(tail)
        if f2 is None:
            return False
        ann = f2.annotation
    return _strip_optional(ann) is str
```

- [ ] **Step 4: Run the test to verify it passes**

Run: `.venv/bin/python -m pytest tests/test_review_overlay_typing.py -v`
Expected: PASS (6 tests).

- [ ] **Step 5: Commit**

```bash
git add src/living_evidence/tools/review/overlay.py tests/test_review_overlay_typing.py
git commit -m "feat(review): apply-time field typing helpers (_get_path, _field_is_text)"
```

---

### Task 3: `apply_to_claim` text branch (read-time overwrite + code-null + lineage reason)

**Files:**
- Modify: `src/living_evidence/tools/review/overlay.py:74-102` (`apply_to_claim`)
- Test: `tests/test_review_overlay.py` (add tests)

**Interfaces:**
- Consumes: `_set_path`, `_field_is_text` from Task 2; `Claim` (imported at `overlay.py:11`).
- Produces: `apply_to_claim(claim, ov)` now overwrites a text-typed facet/finding field from `corr["text"]`, nulls the facet `code` on the in-memory copy when the path ends in `.label`, and appends a reason `human-corrected {path}: '{was}' → '{text}' — {note}` (the ` — {note}` suffix omitted when `note` is empty). Numeric and note-only behavior is unchanged.

- [ ] **Step 1: Write the failing test**

Add to `tests/test_review_overlay.py`:

```python
def test_apply_text_relabel_overwrites_and_nulls_code():
    from living_evidence.tools.review.overlay import Overlay, apply_to_claim
    from living_evidence.tools.schema.models import Claim, Facet
    claim = Claim(claim_id="c_1", study_id="s_1", frame="PICO",
                  intervention=Facet(label="GLP-1 RA"),
                  outcome=Facet(label="enrichment", code="C_enr"),
                  population=Facet(label="T2D"), content_key="ck_1")
    ov = Overlay.from_dict({"claims": {"ck_1": {
        "verdict": "approve",
        "field_corrections": {"outcome.label": {
            "text": "decreased", "was": "enrichment", "note": "per Fig 2B"}}}}})
    updated, verdict = apply_to_claim(claim, ov)
    assert updated.outcome.label == "decreased"
    assert updated.outcome.code is None           # stale code nulled on read
    assert verdict == "approve"
    assert any("'enrichment' → 'decreased'" in r and "per Fig 2B" in r
               for r in updated.review_reasons)


def test_apply_text_relabel_on_non_label_keeps_code():
    from living_evidence.tools.review.overlay import Overlay, apply_to_claim
    from living_evidence.tools.schema.models import Claim, Facet, Finding
    claim = Claim(claim_id="c_2", study_id="s_1", frame="PICO",
                  intervention=Facet(label="GLP-1 RA"),
                  outcome=Facet(label="MACE", code="C_mace"),
                  population=Facet(label="T2D"),
                  finding=Finding(effect="OR", direction="increased"),
                  content_key="ck_2")
    ov = Overlay.from_dict({"claims": {"ck_2": {
        "field_corrections": {"finding.direction": {"text": "decreased", "was": "increased"}}}}})
    updated, _ = apply_to_claim(claim, ov)
    assert updated.finding.direction == "decreased"
    assert updated.outcome.code == "C_mace"       # untouched: not a .label relabel


def test_apply_numeric_correction_unchanged():
    from living_evidence.tools.review.overlay import Overlay, apply_to_claim
    from living_evidence.tools.schema.models import Claim, Facet, Finding
    claim = Claim(claim_id="c_3", study_id="s_1", frame="PICO",
                  intervention=Facet(label="GLP-1 RA"),
                  outcome=Facet(label="MACE"), population=Facet(label="T2D"),
                  finding=Finding(effect="OR", value=1.0), content_key="ck_3")
    ov = Overlay.from_dict({"claims": {"ck_3": {
        "field_corrections": {"finding.value": {
            "value": 2.5, "ci": [0.49, 12.86], "text": "2.50 ci 0.49-12.86",
            "note": "Table 3"}}}}})
    updated, _ = apply_to_claim(claim, ov)
    assert updated.finding.value == 2.5           # numeric branch wins; text ignored
    assert updated.finding.ci == [0.49, 12.86]
    assert any(r.startswith("human-corrected finding.value") for r in updated.review_reasons)


def test_apply_note_only_unknown_path():
    from living_evidence.tools.review.overlay import Overlay, apply_to_claim
    from living_evidence.tools.schema.models import Claim, Facet
    claim = Claim(claim_id="c_4", study_id="s_1", frame="PICO",
                  intervention=Facet(label="GLP-1 RA"),
                  outcome=Facet(label="MACE"), population=Facet(label="T2D"),
                  content_key="ck_4")
    ov = Overlay.from_dict({"claims": {"ck_4": {
        "field_corrections": {"outcome.lable": {"text": "typo path", "note": "n"}}}}})
    updated, _ = apply_to_claim(claim, ov)
    assert updated.outcome.label == "MACE"        # typo path -> not applied
    assert any("human note on outcome.lable" in r for r in updated.review_reasons)
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `.venv/bin/python -m pytest tests/test_review_overlay.py -v -k "relabel or numeric_correction_unchanged or note_only_unknown"`
Expected: FAIL — the text relabel is currently swallowed as a note, so `outcome.label` stays "enrichment" and no `'enrichment' → 'decreased'` reason appears.

- [ ] **Step 3: Rewrite the corrections loop in `apply_to_claim`**

In `src/living_evidence/tools/review/overlay.py`, replace the corrections loop (lines 80-89) with this. The numeric branch is byte-for-byte the same; a text branch is inserted before the note-only fallback.

```python
    for path, corr in (d.get("field_corrections") or {}).items():
        applied = False
        if "value" in corr:
            _set_path(updated, path, corr["value"]); applied = True
        if "ci" in corr and "." in path:
            _set_path(updated, path.rsplit(".", 1)[0] + ".ci", corr["ci"]); applied = True
        if applied:
            reasons.append(f"human-corrected {path} — {corr.get('note', '')}".strip())
            continue
        if "text" in corr and _field_is_text(Claim, path):
            _set_path(updated, path, corr["text"])
            if path.endswith(".label"):
                facet = getattr(updated, path.split(".", 1)[0], None)
                if facet is not None and getattr(facet, "code", None) is not None:
                    facet.code = None
            was = corr.get("was", "")
            note = corr.get("note", "")
            reason = f"human-corrected {path}: {was!r} → {corr['text']!r}"
            if note:
                reason += f" — {note}"
            reasons.append(reason)
            continue
        if corr.get("note"):
            reasons.append(f"human note on {path} — {corr['note']}".strip())
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `.venv/bin/python -m pytest tests/test_review_overlay.py -v`
Expected: PASS (existing overlay tests + the 4 new ones).

- [ ] **Step 5: Commit**

```bash
git add src/living_evidence/tools/review/overlay.py tests/test_review_overlay.py
git commit -m "feat(review): apply_to_claim text-relabel branch (overwrite + null code + lineage reason)"
```

---

### Task 4: stamp `was` lineage in `record_verdict` and `import_reviews`

**Files:**
- Modify: `src/living_evidence/tools/review/reviews_io.py` (add `_stamp_was` helper; call it in `record_verdict` and `import_reviews`)
- Test: `tests/test_reviews_record.py` (add a test), `tests/test_review_io.py` (add a test)

**Interfaces:**
- Consumes: `_field_is_text`, `_get_path` from Task 2; `read_node`; `Claim`; `study_content_key` (already imported in `reviews_io.py`).
- Produces: `_stamp_was(store_dir, content_key, fc, *, kind="claim") -> dict` — returns a copy of the `field_corrections` map where every text-target path (per `_field_is_text(Claim, path)`) that has `text` but no `was` gets `was` set to the pristine value at that path (read from the matching claim node); numeric/unknown paths and study-kind entries are returned unchanged. `record_verdict` and `import_reviews` route claim corrections through it.

- [ ] **Step 1: Write the failing tests**

Add to `tests/test_reviews_record.py` (mirror its existing store/claim fixture; if the file has a `_store`/`_claim` helper, reuse it — otherwise this self-contained version):

```python
def test_record_verdict_stamps_was_for_text_target(tmp_path):
    import json
    from living_evidence.tools.review.reviews_io import record_verdict, reviews_path
    from living_evidence.tools.schema.mdio import write_node
    from living_evidence.tools.schema.models import Claim, Facet
    (tmp_path / "claims").mkdir()
    claim = Claim(claim_id="c_1", study_id="s_1", frame="PICO",
                  intervention=Facet(label="GLP-1 RA"),
                  outcome=Facet(label="enrichment", code="C_enr"),
                  population=Facet(label="T2D"), content_key="ck_1")
    write_node(claim, tmp_path / "claims" / "c_1.json")
    record_verdict(tmp_path, "glp1-cancer", "ck_1", "approve",
                   corrections={"outcome.label": "decreased — per Fig 2B"})
    saved = json.loads(reviews_path(tmp_path, "glp1-cancer").read_text())
    corr = saved["claims"]["ck_1"]["field_corrections"]["outcome.label"]
    assert corr["text"] == "decreased"
    assert corr["was"] == "enrichment"          # stamped from the pristine facet


def test_record_verdict_numeric_correction_has_no_was(tmp_path):
    import json
    from living_evidence.tools.review.reviews_io import record_verdict, reviews_path
    from living_evidence.tools.schema.mdio import write_node
    from living_evidence.tools.schema.models import Claim, Facet, Finding
    (tmp_path / "claims").mkdir()
    claim = Claim(claim_id="c_2", study_id="s_1", frame="PICO",
                  intervention=Facet(label="GLP-1 RA"), outcome=Facet(label="MACE"),
                  population=Facet(label="T2D"),
                  finding=Finding(effect="OR", value=1.0), content_key="ck_2")
    write_node(claim, tmp_path / "claims" / "c_2.json")
    record_verdict(tmp_path, "glp1-cancer", "ck_2", "approve",
                   corrections={"finding.value": "2.50 ci 0.49-12.86 — Table 3"})
    saved = json.loads(reviews_path(tmp_path, "glp1-cancer").read_text())
    corr = saved["claims"]["ck_2"]["field_corrections"]["finding.value"]
    assert "was" not in corr                     # numeric target -> no lineage stamp
    assert corr["value"] == 2.5
```

Add to `tests/test_review_io.py`:

```python
def test_import_stamps_was_for_text_target(tmp_path):
    from living_evidence.tools.schema.mdio import write_node
    from living_evidence.tools.schema.models import Claim, Facet
    (tmp_path / "claims").mkdir()
    write_node(Claim(claim_id="c_1", study_id="s_1", frame="PICO",
                     intervention=Facet(label="GLP-1 RA"),
                     outcome=Facet(label="enrichment", code="C_enr"),
                     population=Facet(label="T2D"), content_key="ck_a"),
               tmp_path / "claims" / "c_1.json")
    export = tmp_path / "e.json"
    export.write_text(json.dumps({"claims": {"ck_a": {
        "verdict": "approve",
        "field_corrections": {"outcome.label": {"raw": "decreased — per Fig 2B"}}}}}))
    import_reviews(tmp_path, export, slug="glp1-cancer")
    saved = json.loads(reviews_path(tmp_path, "glp1-cancer").read_text())
    corr = saved["claims"]["ck_a"]["field_corrections"]["outcome.label"]
    assert corr["text"] == "decreased" and corr["was"] == "enrichment"
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `.venv/bin/python -m pytest tests/test_reviews_record.py tests/test_review_io.py -v -k "was"`
Expected: FAIL — `was` is never stamped, so `corr["was"]` raises `KeyError`.

- [ ] **Step 3: Add `_stamp_was` and wire it in**

In `src/living_evidence/tools/review/reviews_io.py`, add the import for the typing helpers and `Claim`, the helper, and route both writers through it.

Add to the import block (after the existing `from living_evidence.tools.review.overlay import Overlay`):

```python
from living_evidence.tools.review.overlay import _field_is_text, _get_path
from living_evidence.tools.schema.models import Claim
```

Add the helper (place it after `_normalize_corrections`):

```python
def _claim_by_content_key(store_dir, content_key: str):
    """Return the pristine claim whose content_key matches, else None."""
    for cf in (Path(store_dir) / "claims").glob("c_*.json"):
        try:
            c = read_node(cf)
        except (OSError, ValueError):
            continue
        if c.content_key == content_key:
            return c
    return None


def _stamp_was(store_dir, content_key: str, fc: dict, *, kind: str = "claim") -> dict:
    """Stamp `was` (the pristine value) onto each text-target correction that has
    `text` but no `was`. Numeric/unknown paths and non-claim kinds are untouched."""
    if kind != "claim" or not fc:
        return fc
    claim = None
    out = {}
    for path, corr in fc.items():
        if (isinstance(corr, dict) and "text" in corr and "was" not in corr
                and _field_is_text(Claim, path)):
            if claim is None:
                claim = _claim_by_content_key(store_dir, content_key)
            if claim is not None:
                out[path] = {**corr, "was": _get_path(claim, path)}
                continue
        out[path] = corr
    return out
```

In `record_verdict`, after building `entry["field_corrections"]` (currently lines 117-119), stamp `was`:

```python
    if corrections:
        fc = {path: parse_correction(raw) for path, raw in corrections.items()}
        entry["field_corrections"] = _stamp_was(store_dir, content_key, fc, kind=kind)
```

In `import_reviews`, change the claim merge line so each claim entry's corrections get `was` stamped after normalization. Replace the merge loop body (lines 77-81) with:

```python
    for section in ("studies", "claims"):
        merged = dict(current.get(section) or {})
        for key, entry in (incoming.get(section) or {}).items():
            if section == "claims":
                entry = _normalize_corrections(entry)
                fc = entry.get("field_corrections")
                if fc:
                    entry = {**entry, "field_corrections": _stamp_was(store_dir, key, fc)}
            merged[key] = entry
        current[section] = merged
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `.venv/bin/python -m pytest tests/test_reviews_record.py tests/test_review_io.py -v`
Expected: PASS (existing tests in both files + the 3 new ones).

- [ ] **Step 5: Commit**

```bash
git add src/living_evidence/tools/review/reviews_io.py tests/test_reviews_record.py tests/test_review_io.py
git commit -m "feat(review): stamp 'was' lineage on text relabels (record_verdict + import_reviews)"
```

---

### Task 5: `project_corrections` — write relabels onto pristine + clear stale codes

**Files:**
- Create: `src/living_evidence/tools/review/project.py`
- Test: `tests/test_review_project.py` (new)

**Interfaces:**
- Consumes: `Overlay.load` (overlay.py), `_field_is_text`, `_set_path`, `_get_path` (overlay.py, Task 2), `reviews_path` (reviews_io.py), `read_node`/`write_node` (mdio), `Claim` (models).
- Produces: `project_corrections(store_dir) -> dict` returning `{claims_projected, fields_relabeled, codes_cleared}`. Offline, deterministic, idempotent. For each pristine `c_*.json` whose `content_key` matches an overlay claim entry: writes the corrected text onto each text-target facet/finding field; if the path ends in `.label` and the facet has a code, sets `facet.code = None` and `claim.code_status = None`; `write_node` only when something changed. A single unreadable/unwritable claim is skipped, never aborting the batch.

- [ ] **Step 1: Write the failing test**

Create `tests/test_review_project.py`:

```python
import json
from living_evidence.tools.review.project import project_corrections
from living_evidence.tools.review.reviews_io import reviews_path
from living_evidence.tools.schema.mdio import read_node, write_node
from living_evidence.tools.schema.models import Claim, Facet, Finding


def _store_with_relabel(tmp_path):
    (tmp_path / "claims").mkdir()
    claim = Claim(claim_id="c_1", study_id="s_1", frame="PICO",
                  intervention=Facet(label="GLP-1 RA"),
                  outcome=Facet(label="enrichment", code="C_enr"),
                  population=Facet(label="T2D"),
                  finding=Finding(effect="OR", direction="increased"),
                  code_status="provisional", content_key="ck_1")
    write_node(claim, tmp_path / "claims" / "c_1.json")
    rp = reviews_path(tmp_path, tmp_path.name)   # slug == store dir name
    rp.parent.mkdir(parents=True, exist_ok=True)
    rp.write_text(json.dumps({"claims": {"ck_1": {
        "verdict": "approve",
        "field_corrections": {"outcome.label": {
            "text": "decreased", "was": "enrichment"}}}}}))
    return tmp_path


def test_project_writes_label_and_clears_code(tmp_path):
    store = _store_with_relabel(tmp_path)
    out = project_corrections(store)
    c = read_node(store / "claims" / "c_1.json")
    assert c.outcome.label == "decreased"
    assert c.outcome.code is None
    assert c.code_status is None
    assert out == {"claims_projected": 1, "fields_relabeled": 1, "codes_cleared": 1}


def test_project_is_idempotent(tmp_path):
    store = _store_with_relabel(tmp_path)
    project_corrections(store)
    out2 = project_corrections(store)            # second run: nothing left to change
    assert out2 == {"claims_projected": 0, "fields_relabeled": 0, "codes_cleared": 0}


def test_project_non_label_relabel_clears_no_code(tmp_path):
    (tmp_path / "claims").mkdir()
    claim = Claim(claim_id="c_2", study_id="s_1", frame="PICO",
                  intervention=Facet(label="GLP-1 RA"),
                  outcome=Facet(label="MACE", code="C_mace"), population=Facet(label="T2D"),
                  finding=Finding(effect="OR", direction="increased"), content_key="ck_2")
    write_node(claim, tmp_path / "claims" / "c_2.json")
    rp = reviews_path(tmp_path, tmp_path.name)
    rp.parent.mkdir(parents=True, exist_ok=True)
    rp.write_text(json.dumps({"claims": {"ck_2": {
        "field_corrections": {"finding.direction": {"text": "decreased", "was": "increased"}}}}}))
    out = project_corrections(tmp_path)
    c = read_node(tmp_path / "claims" / "c_2.json")
    assert c.finding.direction == "decreased"
    assert c.outcome.code == "C_mace"            # untouched
    assert out == {"claims_projected": 1, "fields_relabeled": 1, "codes_cleared": 0}


def test_project_no_overlay_is_noop(tmp_path):
    (tmp_path / "claims").mkdir()
    write_node(Claim(claim_id="c_3", study_id="s_1", frame="PICO",
                     intervention=Facet(label="GLP-1 RA"), outcome=Facet(label="MACE"),
                     population=Facet(label="T2D"), content_key="ck_3"),
               tmp_path / "claims" / "c_3.json")
    out = project_corrections(tmp_path)          # no reviews file at all
    assert out == {"claims_projected": 0, "fields_relabeled": 0, "codes_cleared": 0}
```

- [ ] **Step 2: Run the test to verify it fails**

Run: `.venv/bin/python -m pytest tests/test_review_project.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'living_evidence.tools.review.project'`.

- [ ] **Step 3: Write `project.py`**

Create `src/living_evidence/tools/review/project.py`:

```python
"""Project text-facet relabels from the review overlay onto pristine claim nodes.

Synthesis (normalize/canonicalize/mismatch) reads pristine c_*.json, not the
read-time overlay. This offline, deterministic, idempotent step writes a
reviewer's corrected text onto the pristine facet/finding field and clears the
affected canonical code so the next normalize re-codes from the corrected label.
It is called at the front of run_normalize. The durable record (including `was`
lineage) stays in the overlay; this only re-derives pristine."""
from __future__ import annotations

from pathlib import Path

from living_evidence.tools.review.overlay import (
    Overlay, _field_is_text, _get_path, _set_path)
from living_evidence.tools.review.reviews_io import reviews_path
from living_evidence.tools.schema.mdio import read_node, write_node
from living_evidence.tools.schema.models import Claim


def project_corrections(store_dir) -> dict:
    store = Path(store_dir)
    slug = store.name
    ov = Overlay.load(reviews_path(store, slug))
    claims_projected = fields_relabeled = codes_cleared = 0

    for cf in sorted((store / "claims").glob("c_*.json")):
        try:
            claim = read_node(cf)
        except (OSError, ValueError):
            continue
        d = ov.claim(claim.content_key)
        if not d:
            continue
        changed = False
        for path, corr in (d.get("field_corrections") or {}).items():
            if "text" not in corr or not _field_is_text(Claim, path):
                continue
            if _get_path(claim, path) != corr["text"]:
                _set_path(claim, path, corr["text"])
                fields_relabeled += 1
                changed = True
            if path.endswith(".label"):
                facet = getattr(claim, path.split(".", 1)[0], None)
                if facet is not None and getattr(facet, "code", None) is not None:
                    facet.code = None
                    claim.code_status = None
                    codes_cleared += 1
                    changed = True
        if changed:
            try:
                write_node(claim, cf)
            except (OSError, ValueError):
                continue
            claims_projected += 1

    return {"claims_projected": claims_projected,
            "fields_relabeled": fields_relabeled,
            "codes_cleared": codes_cleared}
```

- [ ] **Step 4: Run the test to verify it passes**

Run: `.venv/bin/python -m pytest tests/test_review_project.py -v`
Expected: PASS (4 tests).

- [ ] **Step 5: Commit**

```bash
git add src/living_evidence/tools/review/project.py tests/test_review_project.py
git commit -m "feat(review): project_corrections — relabel pristine + clear stale code"
```

---

### Task 6: fold projection into `run_normalize` (re-code from corrected label)

**Files:**
- Modify: `src/living_evidence/tools/pipeline/normalize_run.py` (import + call at top of `run_normalize`)
- Test: `tests/test_normalize_run_relabel.py` (new)

**Interfaces:**
- Consumes: `project_corrections` from Task 5; `run_normalize`'s coding loop, which calls `_resolve_code(facet.label, ...)` unconditionally (`normalize_run.py:82`) and so re-codes from the corrected label. (Clearing the code in projection is not what triggers the normal re-code; it keeps the pristine node self-consistent and guards the fail-open keep-prior-code branch at `normalize_run.py:86`.)
- Produces: `run_normalize` now calls `project_corrections(store)` as its first step, so a relabeled facet's stale code is cleared before the coding loop and re-coded from the corrected label. `run_normalize`'s return dict is unchanged (projection runs for its side effects).

- [ ] **Step 1: Write the failing test**

Create `tests/test_normalize_run_relabel.py`:

```python
import json
from living_evidence.tools.pipeline.normalize_run import run_normalize
from living_evidence.tools.normalize.normalizer import FakeNormalizer
from living_evidence.tools.review.reviews_io import reviews_path
from living_evidence.tools.schema.mdio import read_node, write_node
from living_evidence.tools.schema.models import Claim, Facet


def test_relabel_reprojects_and_recodes_from_corrected_label(tmp_path):
    # Pristine outcome facet: label "enrichment", already coded "C_enr".
    # Overlay relabels it to "decreased". After run_normalize the pristine node
    # must carry label "decreased" and a freshly-resolved code for "decreased".
    (tmp_path / "claims").mkdir()
    vroot = tmp_path / "vocab"; vroot.mkdir()
    (vroot / "outcomes.json").write_text(json.dumps([
        {"code": "C_enr", "label": "enrichment", "synonyms": ["enrichment"], "status": "validated"},
        {"code": "C_dec", "label": "decreased", "synonyms": ["decreased"], "status": "validated"}]),
        encoding="utf-8")
    (vroot / "interventions.json").write_text(
        '[{"code":"glp1-ra","label":"GLP-1 RA","synonyms":["GLP-1 RA"],"status":"validated"}]',
        encoding="utf-8")
    (vroot / "populations.json").write_text(
        '[{"code":"t2d","label":"T2D","synonyms":["T2D"],"status":"validated"}]', encoding="utf-8")
    (vroot / "comparators.json").write_text("[]", encoding="utf-8")

    claim = Claim(claim_id="c_1", study_id="s_1", frame="PICO",
                  intervention=Facet(label="GLP-1 RA"),
                  outcome=Facet(label="enrichment", code="C_enr"),
                  population=Facet(label="T2D"), code_status="validated", content_key="ck_1")
    write_node(claim, tmp_path / "claims" / "c_1.json")

    rp = reviews_path(tmp_path, tmp_path.name)
    rp.parent.mkdir(parents=True, exist_ok=True)
    rp.write_text(json.dumps({"claims": {"ck_1": {
        "verdict": "approve",
        "field_corrections": {"outcome.label": {
            "text": "decreased", "was": "enrichment"}}}}}))

    run_normalize(tmp_path, FakeNormalizer(), vocab_root=vroot)

    c = read_node(tmp_path / "claims" / "c_1.json")
    assert c.outcome.label == "decreased"        # projection wrote the relabel onto pristine
    assert c.outcome.code == "C_dec"             # re-coded from the corrected label
    # overlay (the lineage record) is untouched by normalize
    saved = json.loads(rp.read_text())
    assert saved["claims"]["ck_1"]["field_corrections"]["outcome.label"]["was"] == "enrichment"
```

- [ ] **Step 2: Run the test to verify it fails**

Run: `.venv/bin/python -m pytest tests/test_normalize_run_relabel.py -v`
Expected: FAIL — without projection, pristine `outcome.label` stays "enrichment", so `c.outcome.label == "decreased"` fails (and the code stays `C_enr`).

- [ ] **Step 3: Call `project_corrections` at the front of `run_normalize`**

In `src/living_evidence/tools/pipeline/normalize_run.py`, add the import near the other review/normalize imports (after line 20's `from living_evidence.tools.schema.mdio import read_node, write_node`):

```python
from living_evidence.tools.review.project import project_corrections
```

Then in `run_normalize`, immediately after `store = Path(store_dir)` (line 52), add:

```python
    project_corrections(store)     # apply human text-relabels onto pristine, clear stale codes
```

- [ ] **Step 4: Run the test to verify it passes**

Run: `.venv/bin/python -m pytest tests/test_normalize_run_relabel.py tests/test_normalize_run.py -v`
Expected: PASS (the new relabel test + all existing normalize-run tests, which have no overlay file and so see a no-op projection).

- [ ] **Step 5: Run the full suite**

Run: `.venv/bin/python -m pytest -q`
Expected: PASS — all tests (the prior 512 plus the new ones; the 4 updated `parse_correction`/import tests from Task 1 reflect the new shape).

- [ ] **Step 6: Commit**

```bash
git add src/living_evidence/tools/pipeline/normalize_run.py tests/test_normalize_run_relabel.py
git commit -m "feat(normalize): project text relabels onto pristine before coding (re-code from corrected label)"
```

---

## Self-Review

**1. Spec coverage:**
- Decision 1 (any text leaf, typed at apply-time) → Task 2 (`_field_is_text`), exercised in Tasks 3/5.
- Decision 2 (overlay-durable + projection onto pristine) → Task 4 (`was` in overlay) + Task 5 (projection).
- Decision 3 (projection folded into normalize, no standalone CLI) → Task 6; no CLI task (YAGNI honored).
- Decision 4 (lineage `was` in overlay) → Task 4.
- Correction shape (`text`/`was`/`value`/`ci`/`note`) → Task 1 (parse) + Task 4 (`was`).
- Parse layer (`parse_correction` emits `text`) → Task 1.
- Read-time apply (text branch, null code on `.label`, lineage reason) → Task 3.
- Projection layer + counts → Task 5.
- Wiring into `run_normalize` + re-code via the unconditional coding loop → Task 6.
- Error handling: unknown/typo path → note-only (Task 3 `test_apply_note_only_unknown_path`); per-claim resilience (Task 5 try/except); idempotency (Task 5 `test_project_is_idempotent`). Stale-correction handling is the existing `Overlay.rollup`/`stale_claim_keys` mechanism — unchanged, no new task needed.
- Spec's 7 enumerated tests all map: parse (Task 1), `_field_is_text` (Task 2), `record_verdict` stamps `was` (Task 4), apply text branch (Task 3), `project_corrections` (Task 5), integration re-code (Task 6), unknown-path note-only (Task 3).

**2. Placeholder scan:** No TBD/TODO; every code step shows complete code; every test step shows the assertion; no "similar to Task N".

**3. Type consistency:** `_field_is_text(model_cls, dotted)`, `_get_path(obj, dotted)`, `_set_path(obj, dotted, value)`, `_stamp_was(store_dir, content_key, fc, *, kind)`, `project_corrections(store_dir) -> {claims_projected, fields_relabeled, codes_cleared}` are named identically across Tasks 2–6. Correction keys `text`/`was`/`value`/`ci`/`note` are consistent across parse (Task 1), stamp (Task 4), apply (Task 3), and project (Task 5).

**Out of scope (per spec, no task):** standalone `apply-corrections` CLI; refreshing `was` on later extract; a review-UI control for entering relabels (the browser export already round-trips `field_corrections`).
