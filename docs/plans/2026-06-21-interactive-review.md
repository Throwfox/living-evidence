# Interactive In-Session Review Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add `review-queue` (read-only, emits ordered tiers→groups→evidence bundles of flagged claims) and `reviews record` (merge-safe single-verdict write) so a reviewer can validate flagged claims turn-by-turn in the `living-evidence` skill instead of the browser export→reimport round-trip.

**Architecture:** Two thin units over existing review machinery — `tools/review/queue.py: build_queue()` (pure: rank/group/bundle/skip-recorded, reusing `generate.py`'s payload helpers) and `tools/review/reviews_io.py: record_verdict()` (single-entry merge, reusing `parse_correction` + `overlay.py`'s rollup). Two CLI subcommands wire them. No change to the overlay format, `overlay.py`, or `import_reviews`; the browser path is a parallel input to the same `reviews/<slug>.json`.

**Tech Stack:** Python 3.13, pydantic models, pytest, stdlib `json`/`pathlib`. Repo `~/workspace/living-evidence`, `.venv`, run tests with `.venv/bin/python -m pytest`.

## Global Constraints

- No schema change, no ledger phase, no new dependency.
- The new reviews-write function is named **`record_verdict`** (NOT `record_review`) — `living_evidence.tools.state.ledger` already exports `record_review(state, rollup, now)`, which `cli.py` imports; reusing the name would shadow it.
- `verdict ∈ {approve, reject, flag}`; `kind ∈ {claim, study}`.
- Every CLI subcommand prints exactly one JSON object to stdout; error paths print `{"error": "..."}`.
- Writes are merge-only: a single-entry write never clobbers unrelated overlay entries.
- TDD, offline, fixture stores only. No network, no LLM, no `datetime.now()`/`Math.random()` in test paths.
- Solo commits directly to master + push (no PRs).
- The `living-evidence` SKILL.md lives in the VAULT, not the repo: `/Users/bianjiang/Library/Mobile Documents/iCloud~md~obsidian/Documents/ji0ng.bi0n/.claude/skills/living-evidence/SKILL.md`. Its edit (Task 4) is a doc change, committed separately from the repo, NOT part of any repo git commit.

---

### Task 1: `build_queue` — ordered review queue

**Files:**
- Create: `src/living_evidence/tools/review/queue.py`
- Test: `tests/test_review_queue.py`

**Interfaces:**
- Consumes (from existing code, do NOT redefine):
  - `from living_evidence.tools.review.generate import _claim_payload, _links` — `_claim_payload(claim) -> dict` (content_key, claim_id, facets, finding, grade, rwe, code_status, needs_review); `_links(ids: dict) -> list[dict]`.
  - `from living_evidence.tools.review.reviews_io import reviews_path` — `reviews_path(store_dir, slug) -> Path` (returns `<store>/reviews/<slug>.json`).
  - `from living_evidence.tools.schema.mdio import read_node` — parses a store `.json` into its pydantic model (`Claim`/`Study`).
  - `Claim` fields used: `.needs_review: bool`, `.review_reasons: list[str]`, `.content_key: str|None`, `.study_id: str`, `.extraction_check: Verification|None` (`.status: str|None`, `.note: str|None`).
  - `Study` fields used: `.study_id: str`, `.title: str|None`, `.identifiers: dict`.
- Produces (later tasks rely on these):
  - `build_queue(store_dir: str|Path, slug: str) -> dict` with shape:
    `{"slug": str, "counts": {"flagged": int, "recorded": int, "remaining": int}, "tiers": [{"tier":"correctness","label":...,"items":[bundle,...]}, {"tier":"groups","label":...,"groups":[{"group_key","study_title","shared_reasons","items":[bundle,...]}]}]}`.
  - A bundle is `_claim_payload(c)` plus keys `review_reasons`, `extraction_check` (`{"status","note"}` or `None`), `study_id`, `study_title`, `links`.

- [ ] **Step 1: Write the failing tests**

Create `tests/test_review_queue.py`:

```python
import json
from pathlib import Path
from living_evidence.tools.review.queue import build_queue
from living_evidence.tools.schema.mdio import write_node
from living_evidence.tools.schema.models import Claim, Facet, Study, Verification


def _store(tmp_path):
    (tmp_path / "claims").mkdir()
    (tmp_path / "studies").mkdir()
    return tmp_path


def _study(sid, title, pmid):
    return Study(study_id=sid, title=title, identifiers={"pmid": pmid})


def _claim(cid, sid, *, ck, reasons, status=None, needs_review=True):
    ec = Verification(status=status, note=f"note-{status}") if status else None
    return Claim(claim_id=cid, study_id=sid, frame="PICO",
                 intervention=Facet(label="GLP-1 RA"), outcome=Facet(label=f"out-{cid}"),
                 population=Facet(label="pop"), content_key=ck,
                 needs_review=needs_review, review_reasons=reasons, extraction_check=ec)


def test_correctness_tier_first_mismatch_before_unsupported(tmp_path):
    store = _store(tmp_path)
    write_node(_study("s_1", "Study One", "111"), store / "studies" / "s_1.json")
    write_node(_claim("c_1", "s_1", ck="ck_uns", reasons=["finding"], status="unsupported"),
               store / "claims" / "c_1.json")
    write_node(_claim("c_2", "s_1", ck="ck_mis", reasons=["finding"], status="mismatch"),
               store / "claims" / "c_2.json")
    q = build_queue(store, "slugx")
    corr = q["tiers"][0]
    assert corr["tier"] == "correctness"
    assert [i["content_key"] for i in corr["items"]] == ["ck_mis", "ck_uns"]


def test_groups_by_study_shared_reasons_largest_first(tmp_path):
    store = _store(tmp_path)
    write_node(_study("s_big", "Big Study", "200"), store / "studies" / "s_big.json")
    write_node(_study("s_small", "Small Study", "201"), store / "studies" / "s_small.json")
    # s_big: 2 claims sharing 'finding','outcome'; s_small: 2 claims sharing only 'rwe'
    write_node(_claim("c_a", "s_big", ck="ck_a", reasons=["finding", "outcome", "frame"]),
               store / "claims" / "c_a.json")
    write_node(_claim("c_b", "s_big", ck="ck_b", reasons=["finding", "outcome", "rwe"]),
               store / "claims" / "c_b.json")
    write_node(_claim("c_c", "s_small", ck="ck_c", reasons=["rwe", "frame"]),
               store / "claims" / "c_c.json")
    write_node(_claim("c_d", "s_small", ck="ck_d", reasons=["rwe", "outcome"]),
               store / "claims" / "c_d.json")
    q = build_queue(store, "slugx")
    groups = q["tiers"][1]["groups"]
    assert [g["group_key"] for g in groups][:2] == ["study:s_big", "study:s_small"]
    big = next(g for g in groups if g["group_key"] == "study:s_big")
    assert big["shared_reasons"] == ["finding", "outcome"]
    assert big["study_title"] == "Big Study"


def test_skips_recorded_and_counts(tmp_path):
    store = _store(tmp_path)
    write_node(_study("s_1", "Study One", "111"), store / "studies" / "s_1.json")
    write_node(_claim("c_1", "s_1", ck="ck_done", reasons=["finding"]),
               store / "claims" / "c_1.json")
    write_node(_claim("c_2", "s_1", ck="ck_todo", reasons=["finding"]),
               store / "claims" / "c_2.json")
    write_node(_claim("c_3", "s_1", ck="ck_clean", reasons=[], needs_review=False),
               store / "claims" / "c_3.json")
    (store / "reviews").mkdir()
    (store / "reviews" / "slugx.json").write_text(
        json.dumps({"claims": {"ck_done": {"verdict": "approve"}}}), encoding="utf-8")
    q = build_queue(store, "slugx")
    assert q["counts"] == {"flagged": 2, "recorded": 1, "remaining": 1}
    keys = [i["content_key"] for g in q["tiers"][1]["groups"] for i in g["items"]]
    assert keys == ["ck_todo"]


def test_bundle_carries_evidence(tmp_path):
    store = _store(tmp_path)
    write_node(_study("s_1", "Study One", "111"), store / "studies" / "s_1.json")
    write_node(_claim("c_1", "s_1", ck="ck_1", reasons=["finding", "outcome"], status="mismatch"),
               store / "claims" / "c_1.json")
    q = build_queue(store, "slugx")
    b = q["tiers"][0]["items"][0]
    assert b["study_title"] == "Study One"
    assert b["links"] == [{"label": "PubMed", "url": "https://pubmed.ncbi.nlm.nih.gov/111/"}]
    assert b["extraction_check"] == {"status": "mismatch", "note": "note-mismatch"}
    assert b["review_reasons"] == ["finding", "outcome"]
    assert b["study_id"] == "s_1"


def test_singleton_study_lands_in_misc_last(tmp_path):
    store = _store(tmp_path)
    write_node(_study("s_big", "Big", "300"), store / "studies" / "s_big.json")
    write_node(_study("s_lone", "Lone", "301"), store / "studies" / "s_lone.json")
    write_node(_claim("c_a", "s_big", ck="ck_a", reasons=["finding"]),
               store / "claims" / "c_a.json")
    write_node(_claim("c_b", "s_big", ck="ck_b", reasons=["finding"]),
               store / "claims" / "c_b.json")
    write_node(_claim("c_lone", "s_lone", ck="ck_lone", reasons=["rwe"]),
               store / "claims" / "c_lone.json")
    q = build_queue(store, "slugx")
    groups = q["tiers"][1]["groups"]
    assert groups[-1]["group_key"] == "misc"
    assert [i["content_key"] for i in groups[-1]["items"]] == ["ck_lone"]


def test_missing_study_file_failsoft(tmp_path):
    store = _store(tmp_path)
    # claim references a study with no studies/ file
    write_node(_claim("c_1", "s_ghost", ck="ck_1", reasons=["finding"], status="mismatch"),
               store / "claims" / "c_1.json")
    q = build_queue(store, "slugx")
    b = q["tiers"][0]["items"][0]
    assert b["study_title"] is None
    assert b["links"] == []
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv/bin/python -m pytest tests/test_review_queue.py -q`
Expected: FAIL with `ModuleNotFoundError: No module named 'living_evidence.tools.review.queue'`

- [ ] **Step 3: Write the implementation**

Create `src/living_evidence/tools/review/queue.py`:

```python
"""Build the ordered review queue from a store's flagged claims: a `correctness`
tier (extraction_check mismatch/unsupported, one-at-a-time) then `groups`
(remaining flagged claims clustered by study, batch-reviewable). Pure read; the
skill walks the result and records verdicts via reviews_io.record_verdict.
Reuses generate.py's bundle helpers so the in-session bundle matches the HTML."""
from __future__ import annotations

import json
from pathlib import Path

from living_evidence.tools.review.generate import _claim_payload, _links
from living_evidence.tools.review.reviews_io import reviews_path
from living_evidence.tools.schema.mdio import read_node

_CORRECTNESS = ("mismatch", "unsupported")
_CORR_ORDER = {"mismatch": 0, "unsupported": 1}


def _bundle(claim, study) -> dict:
    b = _claim_payload(claim)
    b["review_reasons"] = list(claim.review_reasons)
    ec = claim.extraction_check
    b["extraction_check"] = ({"status": ec.status, "note": ec.note} if ec else None)
    b["study_id"] = claim.study_id
    b["study_title"] = study.title if study else None
    b["links"] = _links(study.identifiers) if study else []
    return b


def build_queue(store_dir: str | Path, slug: str) -> dict:
    store = Path(store_dir)
    studies = {}
    for sf in sorted((store / "studies").glob("s_*.json")):
        s = read_node(sf)
        studies[s.study_id] = s

    recorded: set[str] = set()
    rp = reviews_path(store_dir, slug)
    if rp.exists():
        data = json.loads(rp.read_text(encoding="utf-8"))
        recorded = set((data.get("claims") or {}).keys())

    flagged = skipped = 0
    correctness = []
    rest = []
    for cf in sorted((store / "claims").glob("c_*.json")):
        c = read_node(cf)
        if not c.needs_review:
            continue
        flagged += 1
        if c.content_key in recorded:
            skipped += 1
            continue
        ec = c.extraction_check
        status = ec.status if ec else None
        if status in _CORRECTNESS:
            correctness.append(c)
        else:
            rest.append(c)

    correctness.sort(key=lambda c: (_CORR_ORDER.get(c.extraction_check.status, 9),
                                    c.content_key or ""))
    correctness_items = [_bundle(c, studies.get(c.study_id)) for c in correctness]

    by_study: dict[str, list] = {}
    for c in rest:
        by_study.setdefault(c.study_id, []).append(c)
    groups = []
    misc = []
    for sid, claims in by_study.items():
        if len(claims) == 1:
            misc.append(claims[0])
            continue
        shared = set(claims[0].review_reasons)
        for c in claims[1:]:
            shared &= set(c.review_reasons)
        study = studies.get(sid)
        groups.append({
            "group_key": f"study:{sid}",
            "study_title": study.title if study else None,
            "shared_reasons": sorted(shared),
            "items": [_bundle(c, study) for c in claims],
        })
    groups.sort(key=lambda g: -len(g["items"]))
    if misc:
        groups.append({
            "group_key": "misc", "study_title": None, "shared_reasons": [],
            "items": [_bundle(c, studies.get(c.study_id)) for c in misc],
        })

    remaining = len(correctness_items) + sum(len(g["items"]) for g in groups)
    return {
        "slug": slug,
        "counts": {"flagged": flagged, "recorded": skipped, "remaining": remaining},
        "tiers": [
            {"tier": "correctness", "label": "Extraction-check failures",
             "items": correctness_items},
            {"tier": "groups", "label": "Flag clusters", "groups": groups},
        ],
    }
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv/bin/python -m pytest tests/test_review_queue.py -q`
Expected: PASS (6 passed)

- [ ] **Step 5: Commit**

```bash
git add src/living_evidence/tools/review/queue.py tests/test_review_queue.py
git commit -m "feat(review): build_queue — tiered/grouped flagged-claim queue"
```

---

### Task 2: `record_verdict` — single-entry merge writer

**Files:**
- Modify: `src/living_evidence/tools/review/reviews_io.py` (append a new function; add an `Overlay` import)
- Test: `tests/test_reviews_record.py`

**Interfaces:**
- Consumes:
  - `parse_correction(raw: str) -> dict` (already in this module): `'2.50 ci 0.49-12.86 — Table 3' -> {"value":2.50,"ci":[0.49,12.86],"note":"Table 3"}`.
  - `reviews_path(store_dir, slug) -> Path` (already in this module).
  - `from living_evidence.tools.review.overlay import Overlay` — `Overlay.load(path)`, `.rollup(present_claim_keys: set[str]) -> dict` (`{approved,rejected,flagged,corrected,stale}`). NOTE: `overlay.py` imports only `identity` + `models`, so importing it here creates no cycle.
  - `from living_evidence.tools.review.identity import study_content_key` — `study_content_key(ids: dict) -> str`.
  - `from living_evidence.tools.schema.mdio import read_node`.
- Produces:
  - `record_verdict(store_dir, slug, content_key, verdict, *, kind="claim", note="", corrections=None) -> dict` — writes one entry, returns the post-write rollup dict. Raises `ValueError` on invalid `verdict`/`kind` or unknown `content_key`.

- [ ] **Step 1: Write the failing tests**

Create `tests/test_reviews_record.py`:

```python
import json
import pytest
from pathlib import Path
from living_evidence.tools.review.reviews_io import record_verdict
from living_evidence.tools.schema.mdio import write_node
from living_evidence.tools.schema.models import Claim, Facet, Study


def _store(tmp_path):
    (tmp_path / "claims").mkdir()
    (tmp_path / "studies").mkdir()
    return tmp_path


def _claim(cid, ck):
    return Claim(claim_id=cid, study_id="s_1", frame="PICO",
                 intervention=Facet(label="GLP-1 RA"), outcome=Facet(label="out"),
                 population=Facet(label="pop"), content_key=ck, needs_review=True)


def test_records_one_claim_merge_safe(tmp_path):
    store = _store(tmp_path)
    write_node(_claim("c_1", "ck_1"), store / "claims" / "c_1.json")
    write_node(_claim("c_2", "ck_2"), store / "claims" / "c_2.json")
    (store / "reviews").mkdir()
    (store / "reviews" / "s.json").write_text(
        json.dumps({"claims": {"ck_2": {"verdict": "approve"}}}), encoding="utf-8")
    rollup = record_verdict(store, "s", "ck_1", "reject", note="bad")
    data = json.loads((store / "reviews" / "s.json").read_text())
    assert data["claims"]["ck_1"] == {"verdict": "reject", "note": "bad"}
    assert data["claims"]["ck_2"] == {"verdict": "approve"}      # sibling untouched
    assert rollup["rejected"] == 1 and rollup["approved"] == 1


def test_records_correction_parsed(tmp_path):
    store = _store(tmp_path)
    write_node(_claim("c_1", "ck_1"), store / "claims" / "c_1.json")
    record_verdict(store, "s", "ck_1", "flag",
                   corrections={"finding.value": "2.50 ci 0.49-12.86 — Table 3"})
    data = json.loads((store / "reviews" / "s.json").read_text())
    fc = data["claims"]["ck_1"]["field_corrections"]["finding.value"]
    assert fc == {"value": 2.50, "ci": [0.49, 12.86], "note": "Table 3"}


def test_unknown_content_key_raises_no_write(tmp_path):
    store = _store(tmp_path)
    write_node(_claim("c_1", "ck_1"), store / "claims" / "c_1.json")
    with pytest.raises(ValueError):
        record_verdict(store, "s", "ck_missing", "approve")
    assert not (store / "reviews" / "s.json").exists()


def test_study_kind_writes_studies_section(tmp_path):
    store = _store(tmp_path)
    write_node(Study(study_id="s_1", title="T", identifiers={"pmid": "111"}),
               store / "studies" / "s_1.json")
    # study content key is derived from identifiers; fetch it the same way the writer does
    from living_evidence.tools.review.identity import study_content_key
    ck = study_content_key({"pmid": "111"})
    record_verdict(store, "s", ck, "reject", kind="study", note="news")
    data = json.loads((store / "reviews" / "s.json").read_text())
    assert data["studies"][ck] == {"verdict": "reject", "note": "news"}


def test_invalid_verdict_raises(tmp_path):
    store = _store(tmp_path)
    write_node(_claim("c_1", "ck_1"), store / "claims" / "c_1.json")
    with pytest.raises(ValueError):
        record_verdict(store, "s", "ck_1", "maybe")
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv/bin/python -m pytest tests/test_reviews_record.py -q`
Expected: FAIL with `ImportError: cannot import name 'record_verdict'`

- [ ] **Step 3: Write the implementation**

In `src/living_evidence/tools/review/reviews_io.py`, add these imports near the top (after the existing `from pathlib import Path`):

```python
from living_evidence.tools.review.identity import study_content_key
from living_evidence.tools.review.overlay import Overlay
from living_evidence.tools.schema.mdio import read_node
```

Append at the end of the file:

```python
_VERDICTS = ("approve", "reject", "flag")


def record_verdict(store_dir: str | Path, slug: str, content_key: str, verdict: str, *,
                   kind: str = "claim", note: str = "", corrections: dict | None = None) -> dict:
    """Merge one human verdict into reviews/<slug>.json (claim or study section).
    Validates content_key against the store before writing; never clobbers
    unrelated entries. Returns the post-write rollup. Raises ValueError on an
    invalid verdict/kind or an unknown content_key."""
    if verdict not in _VERDICTS:
        raise ValueError(f"invalid verdict: {verdict!r} (expected one of {_VERDICTS})")
    if kind not in ("claim", "study"):
        raise ValueError(f"invalid kind: {kind!r} (expected 'claim' or 'study')")
    store = Path(store_dir)

    if kind == "claim":
        keys = {read_node(cf).content_key for cf in (store / "claims").glob("c_*.json")}
        if content_key not in keys:
            raise ValueError(f"content_key not found in claims: {content_key}")
        section = "claims"
    else:
        keys = {study_content_key(read_node(sf).identifiers)
                for sf in (store / "studies").glob("s_*.json")}
        if content_key not in keys:
            raise ValueError(f"content_key not found in studies: {content_key}")
        section = "studies"

    entry: dict = {"verdict": verdict}
    if note:
        entry["note"] = note
    if corrections:
        entry["field_corrections"] = {path: parse_correction(raw)
                                      for path, raw in corrections.items()}

    rp = reviews_path(store_dir, slug)
    rp.parent.mkdir(parents=True, exist_ok=True)
    current = json.loads(rp.read_text(encoding="utf-8")) if rp.exists() else {}
    sect = dict(current.get(section) or {})
    sect[content_key] = entry
    current[section] = sect
    rp.write_text(json.dumps(current, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    present = {read_node(cf).content_key for cf in (store / "claims").glob("c_*.json")}
    present.discard(None)
    return Overlay.load(rp).rollup(present)
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv/bin/python -m pytest tests/test_reviews_record.py -q`
Expected: PASS (5 passed)

- [ ] **Step 5: Run the full suite (no regressions from the new import)**

Run: `.venv/bin/python -m pytest -q`
Expected: PASS (all prior tests + 11 new pass)

- [ ] **Step 6: Commit**

```bash
git add src/living_evidence/tools/review/reviews_io.py tests/test_reviews_record.py
git commit -m "feat(review): record_verdict — merge-safe single-verdict overlay write"
```

---

### Task 3: CLI wiring — `review-queue` + `reviews record`

**Files:**
- Modify: `src/living_evidence/tools/schema/cli.py` (add two subparsers near line 142-149; add two handlers near line 727-752)
- Test: `tests/test_cli_review_interactive.py`

**Interfaces:**
- Consumes: `build_queue` (Task 1), `record_verdict` (Task 2); existing CLI helpers `_now()`, `read_node`, `Overlay`, `reviews_path`, and the ledger's `record_review(state, rollup, now)` (already imported in the `reviews import` handler — mirror that block to keep the state rollup current).
- Produces: CLI surface `LE review-queue --store S` and `LE reviews record --store S <content_key> <verdict> [--kind claim|study] [--note N] [--correct "path=raw" ...]`.

- [ ] **Step 1: Write the failing tests**

Create `tests/test_cli_review_interactive.py`:

```python
import json
from pathlib import Path
from living_evidence.tools.schema.cli import main
from living_evidence.tools.schema.mdio import read_node, write_node
from living_evidence.tools.schema.models import Claim, Facet, Study, Verification


def _store(tmp_path):
    (tmp_path / "claims").mkdir()
    (tmp_path / "studies").mkdir()
    return tmp_path


def _claim(cid, ck, status=None):
    ec = Verification(status=status, note="n") if status else None
    return Claim(claim_id=cid, study_id="s_1", frame="PICO",
                 intervention=Facet(label="GLP-1 RA"), outcome=Facet(label="out"),
                 population=Facet(label="pop"), content_key=ck,
                 needs_review=True, review_reasons=["finding"], extraction_check=ec)


def test_review_queue_emits_json(tmp_path, capsys):
    store = _store(tmp_path)
    write_node(Study(study_id="s_1", title="T", identifiers={"pmid": "1"}),
               store / "studies" / "s_1.json")
    write_node(_claim("c_1", "ck_1", status="mismatch"), store / "claims" / "c_1.json")
    rc = main(["review-queue", "--store", str(store)])
    out = json.loads(capsys.readouterr().out)
    assert rc == 0
    assert out["counts"]["remaining"] == 1
    assert out["tiers"][0]["items"][0]["content_key"] == "ck_1"


def test_reviews_record_writes_and_rolls_up(tmp_path, capsys):
    store = _store(tmp_path)
    write_node(_claim("c_1", "ck_1"), store / "claims" / "c_1.json")
    rc = main(["reviews", "record", "--store", str(store), "ck_1", "reject",
               "--note", "bad", "--correct", "finding.value=2.50 ci 0.49-12.86 — Table 3"])
    out = json.loads(capsys.readouterr().out)
    assert rc == 0
    assert out["recorded"] == "ck_1"
    assert out["rollup"]["rejected"] == 1
    data = json.loads((store / "reviews" / f"{store.name}.json").read_text())
    fc = data["claims"]["ck_1"]["field_corrections"]["finding.value"]
    assert fc == {"value": 2.50, "ci": [0.49, 12.86], "note": "Table 3"}


def test_reviews_record_bad_correct_syntax_errors(tmp_path, capsys):
    store = _store(tmp_path)
    write_node(_claim("c_1", "ck_1"), store / "claims" / "c_1.json")
    rc = main(["reviews", "record", "--store", str(store), "ck_1", "approve",
               "--correct", "no-equals-sign"])
    out = json.loads(capsys.readouterr().out)
    assert rc == 1
    assert "error" in out
    assert not (store / "reviews" / f"{store.name}.json").exists()


def test_reviews_record_unknown_key_errors(tmp_path, capsys):
    store = _store(tmp_path)
    write_node(_claim("c_1", "ck_1"), store / "claims" / "c_1.json")
    rc = main(["reviews", "record", "--store", str(store), "ck_missing", "approve"])
    out = json.loads(capsys.readouterr().out)
    assert rc == 1
    assert "error" in out


def test_record_then_overlay_applies(tmp_path, capsys):
    # round-trip: record reject -> overlay marks the claim rejected on read
    store = _store(tmp_path)
    write_node(_claim("c_1", "ck_1"), store / "claims" / "c_1.json")
    main(["reviews", "record", "--store", str(store), "ck_1", "reject"])
    capsys.readouterr()
    from living_evidence.tools.review.overlay import Overlay, apply_to_claim
    from living_evidence.tools.review.reviews_io import reviews_path
    ov = Overlay.load(reviews_path(store, store.name))
    claim = read_node(store / "claims" / "c_1.json")
    applied, verdict = apply_to_claim(claim, ov)
    assert verdict == "reject"
    assert applied.needs_review is False
```

NOTE for the implementer: the slug used by these CLI handlers is `Path(args.store).name` (mirrors `review-ui` and `reviews import`), so the overlay file is `<store>/reviews/<store-dirname>.json`.

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv/bin/python -m pytest tests/test_cli_review_interactive.py -q`
Expected: FAIL — `review-queue` is an invalid choice / `reviews record` is an invalid choice.

- [ ] **Step 3: Add the subparsers**

In `src/living_evidence/tools/schema/cli.py`, immediately after the `review-ui` parser block (the two lines at ~142-143):

```python
    p_rqueue = sub.add_parser("review-queue",
                              help="emit the ordered in-session review queue (tiers/groups)")
    p_rqueue.add_argument("--store", required=True)
```

And inside the `reviews` subparser group, after the `import` parser block (~147-149):

```python
    p_rrecord = reviews_sub.add_parser("record", help="record one human verdict into the overlay")
    p_rrecord.add_argument("content_key")
    p_rrecord.add_argument("verdict", choices=["approve", "reject", "flag"])
    p_rrecord.add_argument("--store", required=True)
    p_rrecord.add_argument("--kind", choices=["claim", "study"], default="claim")
    p_rrecord.add_argument("--note", default="")
    p_rrecord.add_argument("--correct", action="append", default=[],
                           metavar="PATH=RAW", help="repeatable; split on the first '='")
```

- [ ] **Step 4: Add the handlers**

In `cli.py`, add a `review-queue` handler next to the `review-ui` handler (~728):

```python
    if args.command == "review-queue":
        from living_evidence.tools.review.queue import build_queue
        slug = Path(args.store).name
        try:
            q = build_queue(args.store, slug=slug)
        except (FileNotFoundError, NotADirectoryError, ValueError, json.JSONDecodeError) as exc:
            print(json.dumps({"error": f"cannot build review queue: {exc}"}))
            return 1
        print(json.dumps(q))
        return 0
```

Add a `reviews record` handler next to the `reviews import` handler (after its block, ~752):

```python
    if args.command == "reviews" and args.reviews_cmd == "record":
        from living_evidence.tools.review.reviews_io import record_verdict, reviews_path
        from living_evidence.tools.review.overlay import Overlay
        from living_evidence.tools.state.io import state_path, load_state, save_state
        from living_evidence.tools.state.ledger import record_review
        slug = Path(args.store).name
        corrections = {}
        for item in args.correct:
            if "=" not in item:
                print(json.dumps({"error": f"--correct must be PATH=RAW, got: {item!r}"}))
                return 1
            path, raw = item.split("=", 1)
            corrections[path] = raw
        try:
            rollup = record_verdict(args.store, slug, args.content_key, args.verdict,
                                    kind=args.kind, note=args.note,
                                    corrections=corrections or None)
        except (ValueError, OSError, json.JSONDecodeError) as exc:
            print(json.dumps({"error": f"cannot record verdict: {exc}"}))
            return 1
        if state_path(args.store).exists():
            state = load_state(args.store)
            record_review(state, rollup, now=_now())
            save_state(state, args.store)
        print(json.dumps({"recorded": args.content_key, "rollup": rollup}))
        return 0
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `.venv/bin/python -m pytest tests/test_cli_review_interactive.py -q`
Expected: PASS (5 passed)

- [ ] **Step 6: Run the full suite**

Run: `.venv/bin/python -m pytest -q`
Expected: PASS (all green)

- [ ] **Step 7: Commit**

```bash
git add src/living_evidence/tools/schema/cli.py tests/test_cli_review_interactive.py
git commit -m "feat(cli): review-queue + reviews record subcommands"
```

---

### Task 4: Skill doc — Phase 3 interactive review mode

**Files:**
- Modify: `/Users/bianjiang/Library/Mobile Documents/iCloud~md~obsidian/Documents/ji0ng.bi0n/.claude/skills/living-evidence/SKILL.md` (Phase 3 section)

This file is in the VAULT, not the repo. It has NO pytest; verify by reading. Do NOT include it in any repo git commit.

- [ ] **Step 1: Read the current Phase 3 section**

Read the `## Phase 3 — Review` section and its table (the `review-ui` / `reviews import` / `status` rows) so the new content matches the existing voice and command idiom (`LE` shell function, `--store "$STORE"`).

- [ ] **Step 2: Add the interactive-review table row + loop contract**

Add a row to the Phase 3 table:

```markdown
| "review in session / let's review the claims here / interactive review / drive the review" | `LE review-queue --store "$STORE"` then walk the tiers (loop below) | present each item with its evidence; capture the verdict; `LE reviews record …` per claim/group; show the running rollup |
```

Then add, right after the table:

```markdown
**Interactive review loop (in-session; pacing = tiered).** `review-queue` returns `{counts, tiers:[correctness, groups]}`; every item carries its study title, links, finding, `review_reasons`, and `extraction_check`. Drive it:

1. **Tier 1 — `correctness` (one claim at a time).** These are extraction-check mismatch/unsupported failures. For each item show the study title + link, the claim's outcome + finding, and the `extraction_check` note/source against the claim's assertion (full content per the review rule). Ask the verdict. On answer: `LE reviews record --store "$STORE" <content_key> <approve|reject|flag> [--note "…"] [--correct "finding.value=2.50 ci 0.49-12.86 — Table 3"]`. Then the next item.
2. **Tier 2 — `groups` (batch per study).** For each group show the header (study title + `shared_reasons` + claim count), then list each claim's finding compactly. Ask **one** verdict for the whole group, accepting overrides ("approve all except reject #3, #7"). Expand any claim's full evidence on request. Apply by looping `reviews record` over the group's content_keys, substituting overrides.
3. After each claim/group, show the running `rollup` returned by `reviews record`.
4. Resume-safe: `review-queue` skips already-recorded claims, so a re-run continues where you left off. End with `LE status --store "$STORE" --format text` (review rollup + `next:`).

Corrections write `field_corrections` (parsed by the same `parse_correction` as the browser export); `overlay.py` applies them at read time. The browser `review-ui` export→`reviews import` path still works against the same overlay.
```

- [ ] **Step 3: Verify by reading**

Re-read the edited Phase 3 section; confirm the new row + loop are consistent with the existing `LE`/`$STORE` idiom and the command surface matches Tasks 1-3 (`review-queue`, `reviews record` with `--kind/--note/--correct`).

- [ ] **Step 4: Done — no repo commit.** Report the vault file was updated (it syncs via iCloud/Syncthing; not a repo artifact).

---

## Notes for the executor

- After Task 3, the repo has 3 new commits on master; push once at the end (`git push`) per the solo-to-master workflow, or after the final review.
- The live glp1-cancer store (64 flagged claims) is the real exercise target once the code lands — but that is a usage step, not part of this plan. Do not run live LLM calls during implementation; all tests are offline fixtures.
- `write_node`/`read_node` round-trip pydantic models to/from the store JSON; the test helpers rely on them, matching every other test in the suite.
