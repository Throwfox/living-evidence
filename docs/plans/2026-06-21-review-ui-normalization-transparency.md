# Review-UI Normalization Transparency + Vocab Promotion Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make canonical codes visible/verifiable in the review UI (status badges + ontology links, cross-study claim locator, vocab helper panel) and route provisional-code changes through a guarded, auditable `LE vocab promote` that writes the central vocab so `normalize` re-codes every affected claim.

**Architecture:** `tools/review/generate.py` enriches the payload with per-facet `code_meta {status, crosswalk}` and a lean `vocab` block; `template.html` renders locked/grounded code chips, a global locator (anchored on `claim_id`), a vocab panel, and exports `vocab-edits-<slug>.json`; a new `tools/normalize/promote.py::apply_vocab_edits` (dry-run by default, `--apply` writes after a backup) mutates central vocab; two propagation-correctness fixes land in `canonicalize` (clean-rebuild) and `normalize_run` (fail-open code validation). No `agent/`/LLM, no schema change, no new dependency.

**Tech Stack:** Python 3.13, pydantic v2, pytest; static HTML/CSS/vanilla JS (no framework, CSP-free local file).

## Global Constraints

- Solo commits directly to `master` + push, no PRs.
- Test command: `.venv/bin/python -m pytest <path> -v` from repo root `~/workspace/living-evidence`. Full suite is 532 tests + 1 skipped; all must stay green.
- No new dependency, no schema change.
- **Verified-or-None:** never write/fabricate an ontology crosswalk id. The UI and `apply_vocab_edits` never set `crosswalk`; resolvers render unknown systems as plain text, never a fabricated link.
- **Only `provisional` vocab entries are mutable.** A `validated` entry is locked (UI) and refused (`apply_vocab_edits`).
- **Promotion is gated:** `apply_vocab_edits` is dry-run unless `apply=True`; on apply it snapshots each touched `./vocab/<dim>.json` to `./vocab/.backups/<dim>-<now>.json` first. The `now` timestamp is injected by the caller (repo injected-now convention; `tools/` never calls a clock inline in this feature).
- **Central vocab** lives at `VOCAB_ROOT = <repo>/vocab` (`tools/normalize/vocab.py:14`); `Vocab.load(dim, root)`, `.entries: dict[code]→VocabEntry`, `.match` normalizes `str.strip().lower()`, `.save()` writes `entries` values in dict order.
- **Back-compat retained:** `field_corrections[*.code]` with a `value` key is still applied by `overlay.apply_to_claim`'s existing numeric branch and asserted by `tests/test_overlay_code_confirmation.py` — that path is NOT removed; only the UI stops *emitting* new `.code` corrections.
- **Anchor on `claim_id`** (unique per claim node), never `content_key` (nullable + collides on duplicate same-study PICO).

---

### Task 1: Payload enrichment in `generate.py` (`code_meta` + lean vocab block)

**Files:**
- Modify: `src/living_evidence/tools/review/generate.py` (`_facet`, `_claim_payload`, `generate_review_html`)
- Test: `tests/test_review_generate_codemeta.py` (new)

**Interfaces:**
- Consumes: `Vocab.load(dim, root)` (`tools/normalize/vocab.py`); existing `_facet`/`_claim_payload`/`generate_review_html`.
- Produces: each facet dict in the payload gains `code_meta: {"status": str, "crosswalk": dict} | None`; the top-level payload gains `vocab: {dimension: [{"code","label","status","crosswalk"}]}`. Dimensions: `populations, interventions, comparators, outcomes`.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_review_generate_codemeta.py
import json
from pathlib import Path
from living_evidence.tools.review.generate import generate_review_html
from living_evidence.tools.schema.mdio import write_node
from living_evidence.tools.schema.models import Claim, Facet, Study, Identifiers


def _seed(tmp_path):
    (tmp_path / "claims").mkdir(); (tmp_path / "studies").mkdir()
    vroot = tmp_path / "vocab"; vroot.mkdir()
    (vroot / "outcomes.json").write_text(json.dumps([
        {"code": "MACE", "label": "Major adverse cardiovascular events", "status": "validated",
         "crosswalk": {"SNOMEDCT": "711434002"}},
        {"code": "prov-x", "label": "Prov X", "status": "provisional", "crosswalk": {}}]), encoding="utf-8")
    for d in ("populations", "interventions", "comparators"):
        (vroot / f"{d}.json").write_text("[]", encoding="utf-8")
    write_node(Study(study_id="s_1", title="T", identifiers=Identifiers(pmid="1")),
               tmp_path / "studies" / "s_1.json")
    write_node(Claim(claim_id="c_1", study_id="s_1", frame="PICO",
                     intervention=Facet(label="GLP-1 RA"),
                     outcome=Facet(label="mace", code="MACE"),
                     population=Facet(label="T2D"), content_key="ck_1"),
               tmp_path / "claims" / "c_1.json")
    return vroot


def _payload(html):
    blob = html.split('id="data" type="application/json">', 1)[1].split("</script>", 1)[0]
    return json.loads(blob.replace("<\\/", "</"))


def test_facet_carries_code_meta_and_vocab_block(tmp_path, monkeypatch):
    vroot = _seed(tmp_path)
    monkeypatch.setattr("living_evidence.tools.review.generate.VOCAB_ROOT", vroot)
    out = generate_review_html(tmp_path, slug="glp1-cancer")
    p = _payload(Path(out).read_text())
    claim = p["studies"][0]["claims"][0]
    assert claim["outcome"]["code_meta"] == {"status": "validated", "crosswalk": {"SNOMEDCT": "711434002"}}
    assert claim["intervention"]["code_meta"] is None          # uncoded facet
    assert {"code": "MACE", "label": "Major adverse cardiovascular events",
            "status": "validated", "crosswalk": {"SNOMEDCT": "711434002"}} in p["vocab"]["outcomes"]
```

- [ ] **Step 2: Run the test to verify it fails**

Run: `.venv/bin/python -m pytest tests/test_review_generate_codemeta.py -v`
Expected: FAIL — `code_meta` / `vocab` keys absent (and `VOCAB_ROOT` may not be importable in `generate` yet).

- [ ] **Step 3: Implement the enrichment**

In `src/living_evidence/tools/review/generate.py`, add imports near the top:

```python
from living_evidence.tools.normalize.vocab import Vocab, VOCAB_ROOT
```

Replace `_facet` so it accepts the dimension and attaches `code_meta` from a per-dimension lookup. Add a module-level helper that builds the lookups once and a thin `_facet` that reads them:

```python
_FACET_DIM = {"population": "populations", "intervention": "interventions",
              "comparator": "comparators", "outcome": "outcomes"}


def _load_vocabs(root):
    vocabs = {}
    for dim in _FACET_DIM.values():
        v = Vocab.load(dim, root=root)
        vocabs[dim] = {c: {"status": e.status, "crosswalk": dict(e.crosswalk)}
                       for c, e in v.entries.items()}
    return vocabs


def _facet(f, dim_meta):
    if not f:
        return None
    meta = dim_meta.get(f.code) if f.code else None
    return {"label": f.label, "quote": f.quote, "confidence": f.confidence,
            "code": f.code, "code_meta": meta}
```

In `generate_review_html`, build the vocabs once and pass the right dimension lookup into each `_facet` call. Update `_claim_payload` to take the vocabs and route each facet through its dimension's lookup, e.g.:

```python
def _claim_payload(c, vocabs):
    return {
        "content_key": c.content_key, "claim_id": c.claim_id, "study_id": c.study_id,
        "population": _facet(c.population, vocabs["populations"]),
        "intervention": _facet(c.intervention, vocabs["interventions"]),
        "comparator": _facet(c.comparator, vocabs["comparators"]),
        "outcome": _facet(c.outcome, vocabs["outcomes"]),
        "finding": _finding(c.finding) if c.finding else None,
        "grade": _grade_payload(c.grade), "rwe": _rwe_payload(c.rwe),
        "code_status": c.code_status,
    }
```

(Preserve every key `_claim_payload` already emits — `finding`, `grade`, `rwe`, `code_status`, etc. Only the four facet calls change to pass the dimension lookup; do not drop existing fields.)

In `generate_review_html`, before building `studies`:

```python
    vocabs = _load_vocabs(VOCAB_ROOT)
```

pass `vocabs` into each `_claim_payload(c, vocabs)`, and add the lean vocab block to the payload dict:

```python
    vocab_block = {dim: [{"code": c, "label": m_label, "status": m["status"],
                          "crosswalk": m["crosswalk"]}
                         for c, (m, m_label) in _vocab_rows(dim).items()]
                   for dim in _FACET_DIM.values()}
```

Simpler: build the block directly from `Vocab.load` so labels are included (the `_load_vocabs` lookup above omits label). Replace the two helpers with one pass that yields both:

```python
def _load_vocabs(root):
    """Returns (meta_by_dim, rows_by_dim). meta_by_dim[dim][code] -> {status,crosswalk}
    for facet enrichment; rows_by_dim[dim] -> list of {code,label,status,crosswalk}
    for the helper panel."""
    meta, rows = {}, {}
    for dim in _FACET_DIM.values():
        v = Vocab.load(dim, root=root)
        meta[dim] = {c: {"status": e.status, "crosswalk": dict(e.crosswalk)} for c, e in v.entries.items()}
        rows[dim] = [{"code": e.code, "label": e.label, "status": e.status,
                      "crosswalk": dict(e.crosswalk)} for e in v.entries.values()]
    return meta, rows
```

and in `generate_review_html`:

```python
    meta_by_dim, vocab_rows = _load_vocabs(VOCAB_ROOT)
    # ... _claim_payload(c, meta_by_dim) for each claim ...
    payload = json.dumps({"slug": slug, "studies": studies, "vocab": vocab_rows}, ensure_ascii=False)
```

Update `_claim_payload(c, meta_by_dim)` to index `meta_by_dim["populations"]`, etc.

- [ ] **Step 4: Run the test to verify it passes**

Run: `.venv/bin/python -m pytest tests/test_review_generate_codemeta.py -v`
Expected: PASS.

- [ ] **Step 5: Run the existing review-generate tests**

Run: `.venv/bin/python -m pytest tests/ -k "generate or review_ui or review_html" -q`
Expected: PASS (no existing payload key dropped).

- [ ] **Step 6: Commit**

```bash
git add src/living_evidence/tools/review/generate.py tests/test_review_generate_codemeta.py
git commit -m "feat(review): payload carries per-facet code_meta + lean vocab block"
```

---

### Task 2: `apply_vocab_edits` applier (promote / relabel / merge, guards, collision, dry-run/apply, backup)

**Files:**
- Create: `src/living_evidence/tools/normalize/promote.py`
- Test: `tests/test_vocab_promote.py` (new)

**Interfaces:**
- Consumes: `Vocab.load(dim, root)`, `VOCAB_ROOT` (`tools/normalize/vocab.py`).
- Produces: `apply_vocab_edits(edits: dict, vocab_root: Path | None = None, *, apply: bool = False, now: str | None = None) -> dict` returning `{"promoted","relabeled","merged","skipped","diff","backups","impacted_claims"}`. `edits` shape: `{dimension: {code: {"promote"?: bool, "label"?: str|None, "merge_into"?: str|None}}}`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_vocab_promote.py
import json
from pathlib import Path
from living_evidence.tools.normalize.promote import apply_vocab_edits
from living_evidence.tools.normalize.vocab import Vocab


def _vroot(tmp_path, outcomes):
    v = tmp_path / "vocab"; v.mkdir()
    (v / "outcomes.json").write_text(json.dumps(outcomes), encoding="utf-8")
    return v


def test_dry_run_writes_nothing(tmp_path):
    v = _vroot(tmp_path, [{"code": "p1", "label": "Prov one", "status": "provisional", "crosswalk": {}}])
    before = (v / "outcomes.json").read_text()
    out = apply_vocab_edits({"outcomes": {"p1": {"promote": True}}}, vocab_root=v, apply=False)
    assert (v / "outcomes.json").read_text() == before        # untouched
    assert out["promoted"] == 1 and out["diff"]


def test_promote_sets_validated(tmp_path):
    v = _vroot(tmp_path, [{"code": "p1", "label": "Prov one", "status": "provisional", "crosswalk": {}}])
    apply_vocab_edits({"outcomes": {"p1": {"promote": True}}}, vocab_root=v, apply=True, now="T1")
    e = Vocab.load("outcomes", root=v).entries["p1"]
    assert e.status == "validated"
    assert (v / ".backups" / "outcomes-T1.json").exists()      # snapshot taken


def test_relabel_changes_label_keeps_code(tmp_path):
    v = _vroot(tmp_path, [{"code": "p1", "label": "old", "status": "provisional", "crosswalk": {}}])
    apply_vocab_edits({"outcomes": {"p1": {"label": "CD8+ T cell enrichment"}}}, vocab_root=v, apply=True, now="T1")
    e = Vocab.load("outcomes", root=v).entries["p1"]
    assert e.label == "CD8+ T cell enrichment" and e.code == "p1"


def test_merge_folds_synonyms_and_deletes(tmp_path):
    v = _vroot(tmp_path, [
        {"code": "tgt", "label": "Target", "status": "validated", "crosswalk": {}, "synonyms": []},
        {"code": "p1", "label": "Prov one", "status": "provisional", "crosswalk": {}, "synonyms": ["alt one"]}])
    out = apply_vocab_edits({"outcomes": {"p1": {"merge_into": "tgt"}}}, vocab_root=v, apply=True, now="T1")
    voc = Vocab.load("outcomes", root=v)
    assert "p1" not in voc.entries                              # provisional deleted
    syn = voc.entries["tgt"].synonyms
    assert "Prov one" in syn and "alt one" in syn               # folded
    assert out["merged"] == 1


def test_refuse_validated_edit(tmp_path):
    v = _vroot(tmp_path, [{"code": "v1", "label": "Val", "status": "validated", "crosswalk": {}}])
    out = apply_vocab_edits({"outcomes": {"v1": {"label": "x"}}}, vocab_root=v, apply=True, now="T1")
    assert out["skipped"] == 1 and out["relabeled"] == 0
    assert Vocab.load("outcomes", root=v).entries["v1"].label == "Val"


def test_merge_missing_target_skipped(tmp_path):
    v = _vroot(tmp_path, [{"code": "p1", "label": "P", "status": "provisional", "crosswalk": {}}])
    out = apply_vocab_edits({"outcomes": {"p1": {"merge_into": "nope"}}}, vocab_root=v, apply=True, now="T1")
    assert out["skipped"] == 1 and out["merged"] == 0


def test_collision_rejected(tmp_path):
    v = _vroot(tmp_path, [
        {"code": "other", "label": "Taken", "status": "validated", "crosswalk": {}, "synonyms": []},
        {"code": "p1", "label": "P", "status": "provisional", "crosswalk": {}}])
    out = apply_vocab_edits({"outcomes": {"p1": {"label": "taken"}}}, vocab_root=v, apply=True, now="T1")
    assert out["skipped"] == 1 and out["relabeled"] == 0        # label collides (casefold) with 'other'


def test_unknown_dim_and_code_skipped_idempotent(tmp_path):
    v = _vroot(tmp_path, [{"code": "p1", "label": "P", "status": "provisional", "crosswalk": {}}])
    apply_vocab_edits({"outcomes": {"p1": {"promote": True}}}, vocab_root=v, apply=True, now="T1")
    out = apply_vocab_edits({"outcomes": {"p1": {"promote": True}, "ghost": {"promote": True}}},
                            vocab_root=v, apply=True, now="T2")
    assert out["promoted"] == 0 and out["skipped"] >= 1         # already validated + unknown code
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `.venv/bin/python -m pytest tests/test_vocab_promote.py -v`
Expected: FAIL — `ModuleNotFoundError: living_evidence.tools.normalize.promote`.

- [ ] **Step 3: Write `promote.py`**

```python
# src/living_evidence/tools/normalize/promote.py
"""Apply reviewer vocab edits (promote / relabel / merge) to the central vocab.

Only `provisional` entries are mutable; `validated` is locked. No crosswalk id is
ever written (verified-or-None). Dry-run by default — `apply=True` snapshots each
touched vocab file to <root>/.backups/<dim>-<now>.json before writing. Merge folds
the provisional entry's label+synonyms into the target then deletes it; because
`normalize` re-codes from the label, the next normalize maps it to the target code."""
from __future__ import annotations

from pathlib import Path

from living_evidence.tools.normalize.vocab import Vocab, VOCAB_ROOT


def _norm(s: str | None) -> str:
    return (s or "").strip().lower()


def _collision(vocab: Vocab, values, exclude: set[str]) -> str | None:
    """Return the code of an entry (not in `exclude`) whose label/synonym equals
    (casefold) any of `values`, else None."""
    vals = {_norm(v) for v in values if v}
    for code, e in vocab.entries.items():
        if code in exclude:
            continue
        if _norm(e.label) in vals:
            return code
        if any(_norm(s) in vals for s in e.synonyms):
            return code
    return None


def _impacted(root: Path, codes_by_dim: dict[str, set[str]]) -> int:
    """Count claims across all stores whose facet code is in a touched set."""
    import json
    stores = root.parent / "stores"
    facet_dim = {"population": "populations", "intervention": "interventions",
                 "comparator": "comparators", "outcome": "outcomes"}
    n = 0
    if not stores.exists():
        return 0
    for cf in stores.glob("*/claims/c_*.json"):
        try:
            d = json.loads(cf.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for facet, dim in facet_dim.items():
            code = (d.get(facet) or {}).get("code")
            if code and code in codes_by_dim.get(dim, set()):
                n += 1
                break
    return n


def apply_vocab_edits(edits: dict, vocab_root: Path | None = None, *,
                      apply: bool = False, now: str | None = None) -> dict:
    root = Path(vocab_root) if vocab_root is not None else VOCAB_ROOT
    counts = {"promoted": 0, "relabeled": 0, "merged": 0, "skipped": 0}
    diff: list[dict] = []
    backups: list[str] = []
    touched_codes: dict[str, set[str]] = {}

    for dim, dim_edits in (edits or {}).items():
        vocab = Vocab.load(dim, root=root)
        changed = False
        for code, op in (dim_edits or {}).items():
            entry = vocab.entries.get(code)
            if entry is None:
                counts["skipped"] += 1
                diff.append({"dim": dim, "code": code, "action": "skip", "reason": "unknown code"})
                continue
            if entry.status == "validated":
                counts["skipped"] += 1
                diff.append({"dim": dim, "code": code, "action": "skip", "reason": "validated entry is locked"})
                continue
            merge_into = (op or {}).get("merge_into")
            new_label = (op or {}).get("label")

            if merge_into:
                target = vocab.entries.get(merge_into)
                if target is None or target.code == entry.code:
                    counts["skipped"] += 1
                    diff.append({"dim": dim, "code": code, "action": "skip", "reason": "merge target missing"})
                    continue
                folded = [entry.label, *entry.synonyms]
                col = _collision(vocab, folded, {entry.code, target.code})
                if col:
                    counts["skipped"] += 1
                    diff.append({"dim": dim, "code": code, "action": "skip",
                                 "reason": f"label/synonym collides with {col}"})
                    continue
                if apply:
                    have = {_norm(s) for s in target.synonyms} | {_norm(target.label)}
                    for v in folded:
                        if _norm(v) and _norm(v) not in have:
                            target.synonyms.append(v); have.add(_norm(v))
                    del vocab.entries[entry.code]
                counts["merged"] += 1; changed = True
                touched_codes.setdefault(dim, set()).add(code)
                diff.append({"dim": dim, "code": code, "action": "merge", "into": merge_into})
                continue

            if new_label and _norm(new_label) != _norm(entry.label):
                col = _collision(vocab, [new_label], {entry.code})
                if col:
                    counts["skipped"] += 1
                    diff.append({"dim": dim, "code": code, "action": "skip",
                                 "reason": f"label collides with {col}"})
                    continue
                if apply:
                    entry.label = new_label
                counts["relabeled"] += 1; changed = True
                touched_codes.setdefault(dim, set()).add(code)
                diff.append({"dim": dim, "code": code, "action": "relabel", "label": new_label})

            if (op or {}).get("promote") and entry.status != "validated":
                if apply:
                    entry.status = "validated"
                counts["promoted"] += 1; changed = True
                diff.append({"dim": dim, "code": code, "action": "promote"})

        if apply and changed:
            ts = now or "snapshot"
            bdir = root / ".backups"; bdir.mkdir(parents=True, exist_ok=True)
            if vocab.path.exists():
                bpath = bdir / f"{dim}-{ts}.json"
                bpath.write_text(vocab.path.read_text(encoding="utf-8"), encoding="utf-8")
                backups.append(str(bpath))
            vocab.save()

    return {**counts, "diff": diff, "backups": backups,
            "impacted_claims": _impacted(root, touched_codes)}
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `.venv/bin/python -m pytest tests/test_vocab_promote.py -v`
Expected: PASS (8 tests).

- [ ] **Step 5: Commit**

```bash
git add src/living_evidence/tools/normalize/promote.py tests/test_vocab_promote.py
git commit -m "feat(normalize): apply_vocab_edits (promote/relabel/merge, guards, collision, dry-run+backup)"
```

---

### Task 3: `vocab promote` CLI + `vocab_promote` ledger phase

**Files:**
- Modify: `src/living_evidence/tools/state/ledger.py` (`PHASES`; add `record_vocab_promote`)
- Modify: `src/living_evidence/tools/schema/cli.py` (add `vocab` subcommand group with `promote`; dispatch)
- Test: `tests/test_cli_vocab_promote.py` (new)

**Interfaces:**
- Consumes: `apply_vocab_edits` (Task 2); `load_state`/`save_state`/`state_path` (`tools/state/io.py`); `_now` (`cli.py`).
- Produces: CLI `vocab promote <edits-file> [--apply] [--store <dir>] [--config <path>]`; dry-run prints `apply_vocab_edits(..., apply=False)` result and leaves vocab unchanged; `--apply` writes (after backup) and, when `--store` is given, records a `vocab_promote` phase. `record_vocab_promote(state, result, now)` sets `state.phases["vocab_promote"]`.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_cli_vocab_promote.py
import json
from pathlib import Path
from living_evidence.tools.schema.cli import main
from living_evidence.tools.normalize.vocab import Vocab


def _vroot(tmp_path):
    v = tmp_path / "vocab"; v.mkdir()
    (v / "outcomes.json").write_text(json.dumps(
        [{"code": "p1", "label": "P", "status": "provisional", "crosswalk": {}}]), encoding="utf-8")
    return v


def test_dry_run_default_leaves_vocab_unchanged(tmp_path, monkeypatch, capsys):
    v = _vroot(tmp_path); before = (v / "outcomes.json").read_text()
    monkeypatch.setattr("living_evidence.tools.normalize.promote.VOCAB_ROOT", v)
    ef = tmp_path / "edits.json"; ef.write_text(json.dumps({"outcomes": {"p1": {"promote": True}}}))
    rc = main(["vocab", "promote", str(ef)])
    assert rc == 0
    assert (v / "outcomes.json").read_text() == before                 # dry-run: no write
    assert json.loads(capsys.readouterr().out)["promoted"] == 1


def test_apply_writes_and_records_phase(tmp_path, monkeypatch):
    v = _vroot(tmp_path)
    monkeypatch.setattr("living_evidence.tools.normalize.promote.VOCAB_ROOT", v)
    store = tmp_path / "store"; store.mkdir()
    main(["init", str(store), "--query", "q"])
    ef = tmp_path / "edits.json"; ef.write_text(json.dumps({"outcomes": {"p1": {"promote": True}}}))
    rc = main(["vocab", "promote", str(ef), "--apply", "--store", str(store)])
    assert rc == 0
    assert Vocab.load("outcomes", root=v).entries["p1"].status == "validated"
    state = json.loads((store / "state.json").read_text())
    assert state["phases"]["vocab_promote"]["status"] == "done"
```

- [ ] **Step 2: Run the test to verify it fails**

Run: `.venv/bin/python -m pytest tests/test_cli_vocab_promote.py -v`
Expected: FAIL — `vocab` is not a known subcommand / `vocab_promote` not in PHASES.

- [ ] **Step 3a: Add the phase + recorder to `ledger.py`**

In `src/living_evidence/tools/state/ledger.py`, extend `PHASES`:

```python
PHASES = ("find", "digest", "gate", "judge", "extract", "fidelity",
          "normalize", "aggregate", "mismatch", "vocab_promote")
```

Add a recorder near the other `record_*` helpers:

```python
def record_vocab_promote(state: ProjectState, result: dict, now: str) -> None:
    state.phases["vocab_promote"] = PhaseState(
        status=PhaseStatus.done, last_run=now,
        detail={k: result.get(k) for k in ("promoted", "relabeled", "merged",
                                           "skipped", "impacted_claims")})
```

(Match the existing `PhaseState` field names; if `detail` is not a field, store the counts in whatever per-phase detail field the other recorders use — mirror `record_normalize`.)

- [ ] **Step 3b: Add the CLI subcommand + dispatch**

In `cli.py` where subparsers are declared (near `p_canon`), add a `vocab` group mirroring `reviews`:

```python
    p_vocab = sub.add_parser("vocab", help="curate the central canonical vocab")
    vsub = p_vocab.add_subparsers(dest="vocab_cmd", required=True)
    p_vpromote = vsub.add_parser("promote", help="apply reviewer vocab edits (dry-run unless --apply)")
    p_vpromote.add_argument("file", help="vocab-edits-<slug>.json from the review UI")
    p_vpromote.add_argument("--apply", action="store_true", help="write changes (default: dry-run)")
    p_vpromote.add_argument("--store", default=None, help="store dir to record the ledger phase")
    p_vpromote.add_argument("--config", default="config.json")
```

Add the dispatch block (near the `canonicalize` block):

```python
    if args.command == "vocab" and args.vocab_cmd == "promote":
        from living_evidence.tools.normalize.promote import apply_vocab_edits
        edits = json.loads(Path(args.file).read_text(encoding="utf-8"))
        result = apply_vocab_edits(edits, apply=args.apply, now=_now())
        result["applied"] = bool(args.apply)
        if args.apply and args.store:
            from living_evidence.tools.state.io import state_path, load_state, save_state
            from living_evidence.tools.state.ledger import record_vocab_promote
            if state_path(args.store).exists():
                state = load_state(args.store)
                record_vocab_promote(state, result, now=_now())
                save_state(state, args.store)
        print(json.dumps(result))
        return 0
```

- [ ] **Step 4: Run the test to verify it passes**

Run: `.venv/bin/python -m pytest tests/test_cli_vocab_promote.py -v`
Expected: PASS.

- [ ] **Step 5: Run the ledger + CLI suites**

Run: `.venv/bin/python -m pytest tests/ -k "ledger or cli" -q`
Expected: PASS (adding a phase to `PHASES` must not break the state-init tests; if a test asserts the exact `PHASES` length/contents, update it to include `vocab_promote`).

- [ ] **Step 6: Commit**

```bash
git add src/living_evidence/tools/state/ledger.py src/living_evidence/tools/schema/cli.py tests/test_cli_vocab_promote.py
git commit -m "feat(cli): vocab promote subcommand (dry-run default, --apply) + vocab_promote ledger phase"
```

---

### Task 4: `canonicalize` clean-rebuild (drop orphaned questions)

**Files:**
- Modify: `src/living_evidence/tools/canonical/rollup.py` (`build_canonical_questions`)
- Test: `tests/test_canonical_clean_rebuild.py` (new)

**Interfaces:**
- Consumes: existing `build_canonical_questions(store_dir, vocab_root=None, hierarchical=False)`.
- Produces: same signature; on each run, `canonical_question/q_*.json` files not written this run are removed (clean rebuild), so a code that no longer appears on any claim leaves no dangling question.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_canonical_clean_rebuild.py
import json
from pathlib import Path
from living_evidence.tools.canonical.rollup import build_canonical_questions
from living_evidence.tools.schema.mdio import write_node
from living_evidence.tools.schema.models import Claim, Facet, Study, Identifiers


def test_orphan_question_removed(tmp_path):
    (tmp_path / "claims").mkdir(); (tmp_path / "studies").mkdir()
    qdir = tmp_path / "canonical_question"; qdir.mkdir()
    (qdir / "q_orphesphan.json").write_text('{"node_type":"canonical_question","question_id":"q_orphesphan"}')
    orphan = qdir / "q_orphesphan.json"
    write_node(Study(study_id="s_1", title="T", identifiers=Identifiers(pmid="1")),
               tmp_path / "studies" / "s_1.json")
    write_node(Claim(claim_id="c_1", study_id="s_1", frame="PICO",
                     intervention=Facet(label="i", code="i1"),
                     outcome=Facet(label="o", code="o1"),
                     population=Facet(label="p", code="p1"),
                     code_status="validated", content_key="ck_1"),
               tmp_path / "claims" / "c_1.json")
    build_canonical_questions(tmp_path)
    assert not orphan.exists()                                  # stale q removed
    assert list(qdir.glob("q_*.json"))                          # fresh one written
```

- [ ] **Step 2: Run the test to verify it fails**

Run: `.venv/bin/python -m pytest tests/test_canonical_clean_rebuild.py -v`
Expected: FAIL — the orphan file survives (current code never clears old `q_*.json`).

- [ ] **Step 3: Implement the clean rebuild**

In `src/living_evidence/tools/canonical/rollup.py`, track written ids and remove the rest. Change `_write` to record the qid, and after both write loops, delete unwritten files. Concretely, initialise a set and prune at the end of `build_canonical_questions`:

```python
    written_ids: set[str] = set()
```

In `_write`, after computing `qid`, add `written_ids.add(qid)` (before/after `write_node`). After the hierarchical block, before `return`:

```python
    for qf in out_dir.glob("q_*.json"):
        if qf.stem not in written_ids:
            qf.unlink()
```

(`_write` is a closure inside `build_canonical_questions`, so it can append to `written_ids` from the enclosing scope — declare `written_ids` above the `def _write`.)

- [ ] **Step 4: Run the test to verify it passes**

Run: `.venv/bin/python -m pytest tests/test_canonical_clean_rebuild.py -v`
Expected: PASS.

- [ ] **Step 5: Run the canonical/mismatch suites**

Run: `.venv/bin/python -m pytest tests/ -k "canonical or aggregate or mismatch" -q`
Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add src/living_evidence/tools/canonical/rollup.py tests/test_canonical_clean_rebuild.py
git commit -m "fix(canonical): clean-rebuild canonical_question (drop orphaned questions)"
```

---

### Task 5: `normalize_run` fail-open code validation

**Files:**
- Modify: `src/living_evidence/tools/pipeline/normalize_run.py` (unreachable branch, ~lines 85-91)
- Test: `tests/test_normalize_failopen_drop_stale_code.py` (new)

**Interfaces:**
- Consumes: existing `run_normalize`, `FakeNormalizer`.
- Produces: when the normalizer is unreachable for a facet, a prior `facet.code` is kept **only if it still resolves in the dimension vocab**; otherwise the code is dropped and the facet flagged uncoded.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_normalize_failopen_drop_stale_code.py
import json
from living_evidence.tools.pipeline.normalize_run import run_normalize
from living_evidence.tools.normalize.normalizer import FakeNormalizer
from living_evidence.tools.schema.mdio import read_node, write_node
from living_evidence.tools.schema.models import Claim, Facet


def test_unreachable_drops_code_absent_from_vocab(tmp_path):
    (tmp_path / "claims").mkdir()
    vroot = tmp_path / "vocab"; vroot.mkdir()
    # vocab does NOT contain 'gone-code'
    (vroot / "outcomes.json").write_text("[]", encoding="utf-8")
    for d in ("interventions", "populations", "comparators"):
        (vroot / f"{d}.json").write_text("[]", encoding="utf-8")
    claim = Claim(claim_id="c_1", study_id="s_1", frame="PICO",
                  intervention=Facet(label="i"), population=Facet(label="p"),
                  outcome=Facet(label="weird label", code="gone-code"), content_key="ck_1")
    write_node(claim, tmp_path / "claims" / "c_1.json")
    # normalizer unreachable on every label -> fail-open path
    run_normalize(tmp_path, FakeNormalizer(raise_on={"weird label", "i", "p"}), vocab_root=vroot)
    c = read_node(tmp_path / "claims" / "c_1.json")
    assert c.outcome.code is None                               # stale code dropped
    assert c.needs_review is True
    assert any("uncoded" in r for r in c.review_reasons)
```

- [ ] **Step 2: Run the test to verify it fails**

Run: `.venv/bin/python -m pytest tests/test_normalize_failopen_drop_stale_code.py -v`
Expected: FAIL — current fail-open branch keeps `gone-code` even though it's not in vocab.

- [ ] **Step 3: Harden the fail-open branch**

In `src/living_evidence/tools/pipeline/normalize_run.py`, the unreachable branch currently reads (around lines 85-91):

```python
            if kind == "unreachable":
                if facet.code:        # already coded on a prior run — fail-open, keep it
                    chosen = vocab.entries.get(facet.code)
                    if chosen is None or chosen.status != "validated":
                        all_validated = False
                    coded_any = True
                    continue
                reasons.append(f"normalize: {facet_name} uncoded (normalizer unreachable)")
                continue
```

Change the keep-prior condition so a code absent from the dimension vocab is dropped rather than kept:

```python
            if kind == "unreachable":
                chosen = vocab.entries.get(facet.code) if facet.code else None
                if chosen is not None:        # prior code still resolves — fail-open, keep it
                    if chosen.status != "validated":
                        all_validated = False
                    coded_any = True
                    continue
                if facet.code:                # had a code, but it's gone from vocab — drop it
                    update_facets[facet_name] = facet.model_copy(update={"code": None})
                reasons.append(f"normalize: {facet_name} uncoded (normalizer unreachable)")
                continue
```

- [ ] **Step 4: Run the test to verify it passes**

Run: `.venv/bin/python -m pytest tests/test_normalize_failopen_drop_stale_code.py tests/test_normalize_run.py -v`
Expected: PASS — new test passes AND `test_unreachable_keeps_prior_code_without_flag` still passes (its `prior-out` code IS in vocab, so it's kept).

- [ ] **Step 5: Commit**

```bash
git add src/living_evidence/tools/pipeline/normalize_run.py tests/test_normalize_failopen_drop_stale_code.py
git commit -m "fix(normalize): fail-open keeps a prior code only if it still resolves in vocab"
```

---

### Task 6: Template read-side — `esc()`, code chips + resolvers, study_id, global locator

**Files:**
- Modify: `src/living_evidence/tools/review/template.html`
- Test: `tests/test_review_html_readside.py` (new — generated-HTML smoke checks); manual Chrome verification.

**Interfaces:**
- Consumes: the Task 1 payload (`code_meta`, `claim_id`, `study_id`, top-level `vocab`).
- Produces: rendered HTML where each claim block has `id="claim-<claim_id>"`; code chips show status/links; the header search is a global locator; all interpolated text passes through `esc()`.

- [ ] **Step 1: Write the failing smoke test**

```python
# tests/test_review_html_readside.py
import json
from pathlib import Path
from living_evidence.tools.review.generate import generate_review_html
from living_evidence.tools.schema.mdio import write_node
from living_evidence.tools.schema.models import Claim, Facet, Study, Identifiers


def _seed(tmp_path):
    (tmp_path / "claims").mkdir(); (tmp_path / "studies").mkdir()
    v = tmp_path / "vocab"; v.mkdir()
    (v / "outcomes.json").write_text(json.dumps(
        [{"code": "MACE", "label": "MACE", "status": "validated", "crosswalk": {"SNOMEDCT": "711434002"}}]),
        encoding="utf-8")
    for d in ("populations", "interventions", "comparators"):
        (v / f"{d}.json").write_text("[]", encoding="utf-8")
    write_node(Study(study_id="s_1", title="T", identifiers=Identifiers(pmid="1")),
               tmp_path / "studies" / "s_1.json")
    write_node(Claim(claim_id="c_abc", study_id="s_1", frame="PICO",
                     intervention=Facet(label="GLP-1 RA"), outcome=Facet(label="mace", code="MACE"),
                     population=Facet(label="T2D"), content_key="ck_1"),
               tmp_path / "claims" / "c_abc.json")
    return v


def test_html_has_claim_anchor_resolver_esc_and_locator(tmp_path, monkeypatch):
    v = _seed(tmp_path)
    monkeypatch.setattr("living_evidence.tools.review.generate.VOCAB_ROOT", v)
    html = Path(generate_review_html(tmp_path, slug="glp1-cancer")).read_text()
    assert "claim-${" in html or "claim-'+":  # template builds id="claim-<claim_id>"
    assert "function esc(" in html                       # escaping helper present
    assert "bioportal.bioontology.org" in html           # resolver map present
    assert "whocc.no" in html and "RxNav" in html         # ATC + RXNORM resolvers
    assert "locator" in html.lower()                     # global locator present
```

(This is a coarse presence check; interactive behavior is verified manually in Step 4.)

- [ ] **Step 2: Run the test to verify it fails**

Run: `.venv/bin/python -m pytest tests/test_review_html_readside.py -v`
Expected: FAIL — none of those tokens exist in the current template.

- [ ] **Step 3: Edit `template.html`**

Make these changes in `src/living_evidence/tools/review/template.html`:

(a) Add an escaping helper near the top of the `<script>` (after `const DATA = ...`):

```javascript
function esc(s){return String(s==null?'':s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));}
const RESOLVERS = {
  NCIT:id=>`https://bioportal.bioontology.org/ontologies/NCIT/?p=classes&conceptid=${encodeURIComponent(id)}`,
  SNOMEDCT:id=>`https://bioportal.bioontology.org/ontologies/SNOMEDCT/?p=classes&conceptid=${encodeURIComponent(id)}`,
  MESH:id=>`https://meshb.nlm.nih.gov/record/ui?ui=${encodeURIComponent(id)}`,
  MSH:id=>`https://meshb.nlm.nih.gov/record/ui?ui=${encodeURIComponent(id)}`,
  MEDDRA:id=>`https://bioportal.bioontology.org/ontologies/MEDDRA/?p=classes&conceptid=${encodeURIComponent(id)}`,
  ICD10CM:id=>`https://bioportal.bioontology.org/ontologies/ICD10CM/?p=classes&conceptid=${encodeURIComponent(id)}`,
  RXNORM:id=>`https://mor.nlm.nih.gov/RxNav/search?searchBy=RXCUI&searchTerm=${encodeURIComponent(id)}`,
  ATC:id=>`https://www.whocc.no/atc_ddd_index/?code=${encodeURIComponent(id)}`,
};
function codeChip(f){
  if(!f || !f.code) return `<span class="codechip muted">code: (uncoded)</span>`;
  const m=f.code||'', meta=f.code_meta;
  const grounded = meta && meta.crosswalk && Object.values(meta.crosswalk).some(Boolean);
  let links='';
  if(grounded){ links=' '+Object.entries(meta.crosswalk).filter(([,v])=>v).map(([sys,id])=>{
      const u=RESOLVERS[sys]; return u?`<a href="${esc(u(id))}" target="_blank">${esc(sys)}:${esc(id)}↗</a>`:`<span class="muted">${esc(sys)}:${esc(id)}</span>`;
    }).join(' '); }
  const badge = grounded ? '' : (meta && meta.status==='validated' ? ' <span class="badge ok">✓validated</span>'
                                : ' <span class="badge warn">⚠provisional</span>');
  return `<span class="codechip"><span class="muted">code:</span> ${esc(m)}${badge}${links}</span>`;
}
```

(b) Replace `codeInput(...)` usage in `field(...)` with `codeChip(f)` (the chip is read-only; the editable input is removed here — promotion comes in Task 7). Route `f.label`, `f.quote` through `esc()`:

```javascript
function field(label, f){
  const code = f ? ' '+codeChip(f) : '';
  if(!f) return `<div class="field"><b>${esc(label)}:</b> —</div>`;
  const q = f.quote ? `<span class="q">“${esc(f.quote)}”</span>` : '';
  return `<div class="field"><b>${esc(label)}:</b> ${esc(f.label||'')} ${f.confidence!=null?`(conf ${esc(f.confidence)})`:''}${code}${q}</div>`;
}
```

Update the four `field('Population', c.population, ...)` calls to the new two-arg signature.

(c) In the claim block, add the DOM anchor and route head text through `esc()`:

```javascript
    const cl=document.createElement('div'); cl.id='claim-'+esc(c.claim_id);
    cl.className='claim'+(cm.verdict==='flag'?' flagged':'')+(cm.verdict?' done':'');
    const head=`Claim ${idx+1}: ${esc((c.intervention&&c.intervention.label)||'?')} → ${esc((c.outcome&&c.outcome.label)||'?')} · ${esc(findingStr(c.finding))}`;
```

Also route the evidence `hl(...)` output and study title/`study_id` through `esc()` where raw text is interpolated (full text passes through `esc()` before highlight markup is applied). Render `study_id` in the study `<h2>`: `<small>· ${esc(s.study_type||'')} · ${esc(s.study_id)}</small>`.

(d) Replace the per-study evidence filter with a **global locator**. Replace the `#search` handler:

```javascript
const ALL=[];
DATA.studies.forEach((s,si)=>s.claims.forEach((c,ci)=>ALL.push({si,ci,c,title:s.title||s.study_id,study_id:s.study_id})));
document.getElementById('search').placeholder='locator: find a claim across all studies…';
document.getElementById('search').oninput=e=>{
  const q=e.target.value.toLowerCase().trim(); const box=document.getElementById('locator');
  if(!q){box.innerHTML='';box.style.display='none';return;}
  const hits=ALL.filter(({c,title,study_id})=>{
    const blob=[title,study_id,c.intervention&&c.intervention.label,c.outcome&&c.outcome.label,
      c.population&&c.population.label,c.comparator&&c.comparator.label,
      c.outcome&&c.outcome.code,c.finding&&c.finding.quote].filter(Boolean).join(' ').toLowerCase();
    return blob.includes(q);
  }).slice(0,40);
  box.style.display='block';
  box.innerHTML=hits.map(h=>`<div class="hit" data-si="${h.si}" data-ck="${esc(h.c.claim_id)}">`+
    `Study ${h.si+1} · ${esc(h.title)} <span class="muted">(${esc(h.study_id)})</span> — `+
    `${esc((h.c.intervention&&h.c.intervention.label)||'?')} → ${esc((h.c.outcome&&h.c.outcome.label)||'?')}</div>`).join('')||'<div class="muted">no match</div>';
  box.querySelectorAll('.hit').forEach(d=>d.onclick=()=>{
    go(+d.dataset.si); box.style.display='none';
    const el=document.getElementById('claim-'+d.dataset.ck); if(el){el.scrollIntoView({behavior:'smooth'});el.style.outline='3px solid #2563eb';}
  });
};
```

Add a `<div id="locator"></div>` element just under the header, and CSS for `#locator{position:absolute;z-index:3;background:#fff;border:1px solid #cbd5e1;max-width:80ch;max-height:50vh;overflow:auto}`, `.hit{padding:4px 8px;cursor:pointer;border-bottom:1px solid #eee}`, `.badge{font-size:11px;padding:0 4px;border-radius:3px}.badge.ok{background:#dcfce7}.badge.warn{background:#fef3c7}`.

(e) Remove the `.codeinput` change handler in `bind()` and the `codeInput` function (the editable code path moves to Task 7's promote affordance; the inert `field_corrections[*.code]` emission in `buildExport` is removed in Task 7).

- [ ] **Step 4: Manual Chrome verification**

Regenerate against the live store and open it:

```bash
.venv/bin/python -m living_evidence.tools.schema.cli review-ui --store "$PWD/stores/glp1-cancer"
open "$PWD/stores/glp1-cancer/review-glp1-cancer.html"
```

Confirm: grounded codes (e.g. MACE) show ontology links that open the right class; provisional codes show ⚠provisional; uncoded shows muted; typing `CD8` in the header lists the thyroid study + jumps to the claim (highlighted); `study_id` is visible; labels/quotes with `<`/`&` render literally (no broken markup).

- [ ] **Step 5: Run the smoke test + generate suite**

Run: `.venv/bin/python -m pytest tests/test_review_html_readside.py tests/ -k "generate or review" -q`
Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add src/living_evidence/tools/review/template.html tests/test_review_html_readside.py
git commit -m "feat(review-ui): code chips + ontology links, esc() helper, study_id, cross-study locator"
```

---

### Task 7: Template write-side — vocab panel, promote affordance, `vocab-edits` export, drop `.code` emission

**Files:**
- Modify: `src/living_evidence/tools/review/template.html`
- Test: `tests/test_review_html_writeside.py` (new — presence checks); manual Chrome verification.

**Interfaces:**
- Consumes: Task 1 `vocab` block; Task 6 `esc()`/`codeChip`/locator scaffolding.
- Produces: a collapsible vocab panel; a promote control on provisional code chips; a second downloaded file `vocab-edits-<slug>.json` `{dim:{code:{promote?,label?,merge_into?}}}`; the `field_corrections[*.code]` emission removed from `buildExport`.

- [ ] **Step 1: Write the failing presence test**

```python
# tests/test_review_html_writeside.py
import json
from pathlib import Path
from living_evidence.tools.review.generate import generate_review_html
from living_evidence.tools.schema.mdio import write_node
from living_evidence.tools.schema.models import Claim, Facet, Study, Identifiers


def test_html_has_vocab_panel_and_vocab_edits_export(tmp_path, monkeypatch):
    (tmp_path / "claims").mkdir(); (tmp_path / "studies").mkdir()
    v = tmp_path / "vocab"; v.mkdir()
    (v / "outcomes.json").write_text(json.dumps(
        [{"code": "p1", "label": "Prov", "status": "provisional", "crosswalk": {}}]), encoding="utf-8")
    for d in ("populations", "interventions", "comparators"):
        (v / f"{d}.json").write_text("[]", encoding="utf-8")
    monkeypatch.setattr("living_evidence.tools.review.generate.VOCAB_ROOT", v)
    write_node(Study(study_id="s_1", title="T", identifiers=Identifiers(pmid="1")),
               tmp_path / "studies" / "s_1.json")
    write_node(Claim(claim_id="c_1", study_id="s_1", frame="PICO",
                     intervention=Facet(label="i"), outcome=Facet(label="o", code="p1"),
                     population=Facet(label="p"), content_key="ck_1"),
               tmp_path / "claims" / "c_1.json")
    html = Path(generate_review_html(tmp_path, slug="glp1-cancer")).read_text()
    assert "vocab-edits-" in html                    # second export artifact
    assert "vocabPanel" in html or "vocab-panel" in html
    assert "field_corrections" in html               # still emitted for finding.value/labels
    assert "'.code'" not in html and '".code"' not in html and "+'.code'" not in html  # no .code emission
```

- [ ] **Step 2: Run the test to verify it fails**

Run: `.venv/bin/python -m pytest tests/test_review_html_writeside.py -v`
Expected: FAIL — no vocab panel / no `vocab-edits` export; `.code` emission still present.

- [ ] **Step 3: Edit `template.html`**

(a) Add a vocab panel: a header button `<button id="vocabBtn">Vocab</button>` and a `<aside id="vocabPanel" hidden></aside>`. Render it from `DATA.vocab`:

```javascript
function renderVocabPanel(){
  const el=document.getElementById('vocabPanel');
  const q=(document.getElementById('vocabFilter')||{}).value||'';
  const dims=Object.keys(DATA.vocab||{});
  el.innerHTML=`<div class="vphdr"><b>Canonical vocab</b> <input id="vocabFilter" placeholder="filter…" value="${esc(q)}"></div>`+
    dims.map(d=>`<div class="vpdim"><h4>${esc(d)}</h4>`+
      (DATA.vocab[d]||[]).filter(e=>!q||`${e.label} ${e.code}`.toLowerCase().includes(q.toLowerCase()))
       .map(e=>{
         const grounded=e.crosswalk&&Object.values(e.crosswalk).some(Boolean);
         const links=grounded?' '+Object.entries(e.crosswalk).filter(([,v])=>v).map(([s,id])=>{const u=RESOLVERS[s];return u?`<a href="${esc(u(id))}" target="_blank">${esc(s)}↗</a>`:esc(s+':'+id);}).join(' '):'';
         const badge=grounded?'':(e.status==='validated'?'<span class="badge ok">✓</span>':'<span class="badge warn">⚠</span>');
         return `<div class="vrow">${esc(e.label)} <span class="muted">${esc(e.code)}</span> ${badge}${links}</div>`;
       }).join('')+`</div>`).join('');
  const f=document.getElementById('vocabFilter'); if(f) f.oninput=renderVocabPanel;
}
document.getElementById('vocabBtn').onclick=()=>{const p=document.getElementById('vocabPanel');p.hidden=!p.hidden;if(!p.hidden)renderVocabPanel();};
```

(b) Promote affordance on **provisional** chips. Extend `codeChip` so a provisional code renders a `promote` link that reveals an inline control; store pending vocab edits in `marks.vocab[dim][code]`:

```javascript
marks.vocab = marks.vocab || {};
function promoteControl(dim, code){
  const v=(marks.vocab[dim]||{})[code]||{};
  const opts=(DATA.vocab[dim]||[]).filter(e=>e.code!==code).map(e=>`<option value="${esc(e.code)}" ${v.merge_into===e.code?'selected':''}>${esc(e.label)} (${esc(e.code)})</option>`).join('');
  return `<span class="promote" data-dim="${esc(dim)}" data-code="${esc(code)}">`+
    `<label><input type="checkbox" class="pp" ${v.promote?'checked':''}> validate</label> `+
    `<input class="pl" placeholder="relabel…" value="${esc(v.label||'')}"> `+
    `merge→<select class="pm"><option value="">—</option>${opts}</select></span>`;
}
```

In `codeChip`, when `meta && meta.status==='provisional'`, append a `⚠provisional` badge plus this control (the chip needs to know its dimension — pass `dim` into `field`/`codeChip`). Bind the three inputs in `bind()` to write `marks.vocab[dim][code] = {promote, label, merge_into}` and `save()`.

(c) Export. Add a second button `<button id="exportVocab">Export vocab edits</button>` (or extend the existing export to also download the vocab file when `marks.vocab` is non-empty). Build it:

```javascript
function buildVocabEdits(){
  const out={};
  for(const [dim,codes] of Object.entries(marks.vocab||{})){
    for(const [code,v] of Object.entries(codes)){
      const e={}; if(v.promote)e.promote=true; if(v.label&&v.label.trim())e.label=v.label.trim(); if(v.merge_into)e.merge_into=v.merge_into;
      if(Object.keys(e).length){out[dim]=out[dim]||{};out[dim][code]=e;}
    }
  }
  return out;
}
document.getElementById('exportVocab').onclick=()=>{
  const blob=new Blob([JSON.stringify(buildVocabEdits(),null,2)],{type:'application/json'});
  const a=document.createElement('a');a.href=URL.createObjectURL(blob);a.download='vocab-edits-'+DATA.slug+'.json';a.click();
};
```

(d) In `buildExport()` (claims export), **remove** the `if(v.codes){…field_corrections[facet+'.code']…}` block entirely. Keep the `finding.value` correction and verdict/note/label paths.

- [ ] **Step 4: Manual Chrome verification**

Regenerate + open (commands as in Task 6 Step 4). Confirm: the Vocab button opens a filterable panel; a provisional chip shows the promote control (validate / relabel / merge picker); "Export vocab edits" downloads `vocab-edits-glp1-cancer.json` with the expected shape; validated/grounded chips have NO editable control; "Export reviews" no longer emits any `*.code` correction.

- [ ] **Step 5: Run the write-side test + full review suite + the .code back-compat test**

Run: `.venv/bin/python -m pytest tests/test_review_html_writeside.py tests/test_overlay_code_confirmation.py tests/ -k "review or overlay" -q`
Expected: PASS — including `test_overlay_code_confirmation.py` (downstream `.code` support is untouched; only the UI stopped emitting it).

- [ ] **Step 6: Commit**

```bash
git add src/living_evidence/tools/review/template.html tests/test_review_html_writeside.py
git commit -m "feat(review-ui): vocab panel + provisional promote control + vocab-edits export; drop inert .code emission"
```

---

### Task 8: Integration — promote/merge → re-normalize → re-canonicalize

**Files:**
- Test: `tests/test_integration_vocab_promote_flow.py` (new)

**Interfaces:**
- Consumes: `apply_vocab_edits` (Task 2), `run_normalize` (Task 5), `build_canonical_questions` (Task 4).

- [ ] **Step 1: Write the failing test**

```python
# tests/test_integration_vocab_promote_flow.py
import json
from pathlib import Path
from living_evidence.tools.normalize.promote import apply_vocab_edits
from living_evidence.tools.pipeline.normalize_run import run_normalize
from living_evidence.tools.canonical.rollup import build_canonical_questions
from living_evidence.tools.normalize.normalizer import FakeNormalizer
from living_evidence.tools.schema.mdio import read_node, write_node
from living_evidence.tools.schema.models import Claim, Facet, Study, Identifiers


def _vocab(vroot, outcomes):
    vroot.mkdir(exist_ok=True)
    (vroot / "outcomes.json").write_text(json.dumps(outcomes), encoding="utf-8")
    for d in ("interventions", "populations", "comparators"):
        (vroot / f"{d}.json").write_text("[]", encoding="utf-8")


def test_promote_then_renormalize_validates(tmp_path):
    (tmp_path / "claims").mkdir(); (tmp_path / "studies").mkdir()
    vroot = tmp_path / "vocab"
    _vocab(vroot, [{"code": "p-out", "label": "prov outcome", "status": "provisional",
                    "synonyms": ["prov outcome"], "crosswalk": {}}])
    write_node(Study(study_id="s_1", title="T", identifiers=Identifiers(pmid="1")),
               tmp_path / "studies" / "s_1.json")
    write_node(Claim(claim_id="c_1", study_id="s_1", frame="PICO",
                     intervention=Facet(label="i"), outcome=Facet(label="prov outcome", code="p-out"),
                     population=Facet(label="p"), code_status="provisional", content_key="ck_1"),
               tmp_path / "claims" / "c_1.json")
    apply_vocab_edits({"outcomes": {"p-out": {"promote": True}}}, vocab_root=vroot, apply=True, now="T1")
    run_normalize(tmp_path, FakeNormalizer(), vocab_root=vroot)
    c = read_node(tmp_path / "claims" / "c_1.json")
    assert c.outcome.code == "p-out" and c.code_status == "validated"


def test_merge_then_renormalize_recodes_and_no_orphan(tmp_path):
    (tmp_path / "claims").mkdir(); (tmp_path / "studies").mkdir()
    vroot = tmp_path / "vocab"
    _vocab(vroot, [
        {"code": "tgt", "label": "target outcome", "status": "validated", "synonyms": [], "crosswalk": {}},
        {"code": "p-out", "label": "prov outcome", "status": "provisional",
         "synonyms": ["prov outcome"], "crosswalk": {}}])
    write_node(Study(study_id="s_1", title="T", identifiers=Identifiers(pmid="1")),
               tmp_path / "studies" / "s_1.json")
    write_node(Claim(claim_id="c_1", study_id="s_1", frame="PICO",
                     intervention=Facet(label="i"), outcome=Facet(label="prov outcome", code="p-out"),
                     population=Facet(label="p"), code_status="provisional", content_key="ck_1"),
               tmp_path / "claims" / "c_1.json")
    build_canonical_questions(tmp_path)                       # creates a q_ keyed on p-out
    apply_vocab_edits({"outcomes": {"p-out": {"merge_into": "tgt"}}}, vocab_root=vroot, apply=True, now="T1")
    run_normalize(tmp_path, FakeNormalizer(), vocab_root=vroot)
    build_canonical_questions(tmp_path)                       # clean rebuild
    c = read_node(tmp_path / "claims" / "c_1.json")
    assert c.outcome.code == "tgt"                            # label folded into tgt -> re-coded
    qids = [json.loads(q.read_text())["key"]["outcome"] for q in (tmp_path / "canonical_question").glob("q_*.json")]
    assert "p-out" not in qids and "tgt" in qids              # no orphan; question re-keyed
```

- [ ] **Step 2: Run the test to verify it fails**

Run: `.venv/bin/python -m pytest tests/test_integration_vocab_promote_flow.py -v`
Expected: FAIL until Tasks 2, 4, 5 are present (it depends on all three). If run after them, it should pass — if it fails, the failure pinpoints a cross-task integration gap.

- [ ] **Step 3: No new implementation**

This task is integration coverage only; it composes Tasks 2/4/5. If it fails, fix the responsible task (do not add glue here).

- [ ] **Step 4: Run the full suite (final gate)**

Run: `.venv/bin/python -m pytest -q`
Expected: PASS — all prior tests + the new ones; `vocab_promote` added to `PHASES` did not break state-init assertions.

- [ ] **Step 5: Commit**

```bash
git add tests/test_integration_vocab_promote_flow.py
git commit -m "test(integration): vocab promote/merge -> re-normalize -> clean re-canonicalize"
```

---

## Self-Review

**1. Spec coverage:**
- S1 payload+chips → Task 1 (payload) + Task 6 (chips/resolvers). ✓
- S2 locator (anchor `claim_id`) + study_id + vocab panel → Task 6 (locator/study_id) + Task 7 (panel). ✓
- S3 export `vocab-edits` + drop `.code` emission → Task 7. Applier promote/relabel/merge + guards + collision + dry-run/apply/backup + impacted scan → Task 2. CLI `vocab promote` + `vocab_promote` ledger phase → Task 3. ✓
- Propagation: canonical clean-rebuild → Task 4; fail-open code validation → Task 5. ✓
- Back-compat (`.code` downstream retained, `test_overlay_code_confirmation.py` green) → Task 7 Step 5 verifies; no code removed. ✓
- S4 errors/tests → covered per task; integration → Task 8.
- Decisions 1–6 (guarded-editable, promote-vocab, one spec, promote/relabel/merge no-crosswalk, Approach B CLI, dry-run gate) all mapped.

**2. Placeholder scan:** No TBD/TODO; every code step shows complete code; tests show real assertions. The two template tasks (6, 7) are presentation — they carry exact JS to add plus a python presence-test and an explicit manual-Chrome step (matches the spec's "resolver/locator/panel verified by manual render").

**3. Type consistency:** `apply_vocab_edits(edits, vocab_root=None, *, apply=False, now=None) -> {promoted,relabeled,merged,skipped,diff,backups,impacted_claims}` is identical in Tasks 2/3/8. `code_meta {status,crosswalk}` and the `vocab` block shape match across Tasks 1/6/7. `record_vocab_promote(state,result,now)` and `PHASES += "vocab_promote"` consistent in Task 3. Anchor `id="claim-<claim_id>"` consistent across Task 6 (write) and the locator jump (read). `vocab-edits` shape `{dim:{code:{promote?,label?,merge_into?}}}` matches Task 7 export and Task 2 applier input.

**Note for the executor:** Tasks 6 and 7 both edit `template.html` sequentially (Task 7 builds on Task 6's file state) — they are not parallel-safe. Run them in order.
