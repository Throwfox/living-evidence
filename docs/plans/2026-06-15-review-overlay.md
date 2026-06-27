# Human-Review Overlay + Validation UI — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make human verification decisions (verdicts, field corrections, notes) a persistent, non-destructive overlay keyed by content identity, plus a static templated HTML for claim-vs-evidence review whose marks export to a file the pipeline ingests — so decisions survive re-find/re-extract.

**Architecture:** A new `tools/review/` package: content-identity keys (`identity.py`), an overlay loader/applier (`overlay.py`), a merge-importer (`reviews_io.py`), a committed static HTML template (`template.html`) filled by a data-injector (`generate.py`). Extract stamps a stable `content_key` on claims and `identifiers.pmcid` on studies. CLI gains `review-ui` + `reviews import` and a `status` review rollup; the ledger gains a `review` phase. The `/living-evidence` skill maps natural-language intent to these commands.

**Tech Stack:** Python 3.13, Pydantic v2, pytest, stdlib `json`/`hashlib`/`re`; vanilla HTML/CSS/JS (no deps, no server). Spec: `docs/specs/2026-06-15-living-evidence-review-overlay-design.md`.

---

## File Structure

- Create `src/living_evidence/tools/review/__init__.py`
- Create `src/living_evidence/tools/review/identity.py` — content keys
- Create `src/living_evidence/tools/review/overlay.py` — load + apply overlay, stale + rollup
- Create `src/living_evidence/tools/review/reviews_io.py` — merge-import an export file
- Create `src/living_evidence/tools/review/template.html` — committed static UI template
- Create `src/living_evidence/tools/review/generate.py` — embed store data into the template
- Modify `src/living_evidence/tools/schema/models.py` — add `Claim.content_key`
- Modify `src/living_evidence/tools/extract/claims.py` — stamp `content_key`
- Modify `src/living_evidence/tools/pipeline/extract_run.py` — stamp `identifiers.pmcid`
- Modify `src/living_evidence/tools/state/ledger.py` — `review` phase + `record_review` + `next_action`
- Modify `src/living_evidence/tools/schema/cli.py` — `review-ui`, `reviews import`, status rollup
- Modify `.claude/skills/living-evidence/SKILL.md` (vault) — Phase 2 REVIEW orchestration
- Tests: `tests/test_review_identity.py`, `tests/test_review_overlay.py`, `tests/test_review_io.py`, `tests/test_review_generate.py`, `tests/test_cli_review.py`; extend `tests/test_claims_build.py`, `tests/test_extract_run.py`, `tests/test_state_ledger.py`

---

### Task 1: Content-identity keys

**Files:**
- Create: `src/living_evidence/tools/review/__init__.py` (empty)
- Create: `src/living_evidence/tools/review/identity.py`
- Test: `tests/test_review_identity.py`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_review_identity.py
from living_evidence.tools.review.identity import (
    norm, study_content_key, claim_content_key,
)
from living_evidence.tools.schema.models import Facet


def test_norm_lowercases_and_collapses():
    assert norm("  Thyroid   Cancer, Incidence!  ") == "thyroid cancer incidence"


def test_study_key_prefers_pmid_then_doi():
    assert study_content_key({"pmid": "42164611", "doi": "10.1/x"}) == "pmid:42164611"
    assert study_content_key({"doi": "10.1/x"}) == "doi:10.1/x"
    assert study_content_key({}) is None


def test_claim_key_stable_under_label_wording_drift():
    o1 = Facet(label="Thyroid cancer incidence")
    o2 = Facet(label="thyroid  cancer, incidence")   # reworded/punctuated
    iv = Facet(label="Tirzepatide")
    cp = Facet(label="Placebo")
    k1 = claim_content_key("pmid:1", o1, iv, cp)
    k2 = claim_content_key("pmid:1", o2, iv, cp)
    assert k1 == k2 and k1.startswith("ck_")


def test_claim_key_differs_by_intervention():
    o = Facet(label="Thyroid cancer incidence")
    cp = Facet(label="Placebo")
    a = claim_content_key("pmid:1", o, Facet(label="Tirzepatide"), cp)
    b = claim_content_key("pmid:1", o, Facet(label="All incretin"), cp)
    assert a != b


def test_claim_key_handles_no_comparator():
    o = Facet(label="MTC diagnosis")
    assert claim_content_key("pmid:1", o, Facet(label="Tirzepatide"), None).startswith("ck_")
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd ~/workspace/living-evidence && .venv/bin/python -m pytest tests/test_review_identity.py -q`
Expected: FAIL (`ModuleNotFoundError: ...review.identity`).

- [ ] **Step 3: Write minimal implementation**

```python
# src/living_evidence/tools/review/identity.py
"""Content-identity keys for binding human-review decisions across re-runs.

Node IDs (study_id/claim_id) are hashes of LLM-authored labels and change when a
re-extract rewords them. Review decisions must instead bind to stable CONTENT
identity: a study by its PMID/DOI, a claim by (study + normalized outcome +
intervention + comparator). Normalization absorbs minor wording/punctuation drift
so a decision re-attaches to the same underlying claim across regenerations.
"""
from __future__ import annotations

import hashlib
import re

from living_evidence.tools.schema.models import Facet

_WS = re.compile(r"\s+")
_PUNCT = re.compile(r"[^a-z0-9 ]+")


def norm(text: str | None) -> str:
    if not text:
        return ""
    t = _PUNCT.sub(" ", text.lower())
    return _WS.sub(" ", t).strip()


def study_content_key(identifiers: dict[str, str]) -> str | None:
    for kind in ("pmid", "doi"):
        if identifiers.get(kind):
            return f"{kind}:{identifiers[kind]}"
    return None


def claim_content_key(study_key: str, outcome: Facet, intervention: Facet,
                      comparator: Facet | None) -> str:
    comp = norm(comparator.label) if comparator else ""
    seed = "|".join([study_key, norm(outcome.label), norm(intervention.label), comp])
    return "ck_" + hashlib.sha1(seed.encode()).hexdigest()[:12]
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/python -m pytest tests/test_review_identity.py -q`
Expected: PASS (5 tests).

- [ ] **Step 5: Commit**

```bash
git add src/living_evidence/tools/review/__init__.py src/living_evidence/tools/review/identity.py tests/test_review_identity.py
git commit -m "review: content-identity keys (study + claim)"
```

---

### Task 2: Stamp content_key on claims + pmcid on studies

**Files:**
- Modify: `src/living_evidence/tools/schema/models.py` (Claim model — add `content_key`)
- Modify: `src/living_evidence/tools/extract/claims.py` (`build_claims` sets `content_key`)
- Modify: `src/living_evidence/tools/pipeline/extract_run.py` (stamp `identifiers.pmcid`)
- Test: extend `tests/test_claims_build.py`, `tests/test_extract_run.py`

- [ ] **Step 1: Write the failing tests**

```python
# append to tests/test_claims_build.py
def test_build_claim_stamps_content_key():
    from living_evidence.tools.review.identity import claim_content_key
    from living_evidence.tools.schema.models import Facet
    c = build_claims("s_1", [FULL], study_key="pmid:42252247")[0]
    expected = claim_content_key("pmid:42252247",
                                 Facet(label=c.outcome.label),
                                 Facet(label=c.intervention.label),
                                 Facet(label=c.comparator.label))
    assert c.content_key == expected
```

```python
# append to tests/test_extract_run.py
def test_pmcid_stamped_on_study(tmp_path):
    (tmp_path / "studies").mkdir()
    _mkstudy(tmp_path, "s_ggg7777777", "40000007", "PMC study")
    ELINK = b'{"linksets":[{"linksetdbs":[{"links":["10700001"]}]}]}'
    JATS = (b'<pmc-articleset><article><front><article-meta>'
            b'<article-title>T</article-title><abstract><p>HR 0.5.</p></abstract>'
            b'</article-meta></front><body><sec><p>Results: HR 0.5.</p></sec></body>'
            b'</article></pmc-articleset>')
    def fetch(url):
        return ELINK if "elink" in url else JATS
    run_extract(tmp_path, FakeExtractor([DRAFT]), fetch=fetch, sleep=lambda s: None)
    s = read_node(tmp_path / "studies" / "s_ggg7777777.json")
    assert s.identifiers.get("pmcid") == "10700001"
```

Note: `read_node` is already imported in `tests/test_extract_run.py`? If not, add `from living_evidence.tools.schema.mdio import read_node`.

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv/bin/python -m pytest tests/test_claims_build.py::test_build_claim_stamps_content_key tests/test_extract_run.py::test_pmcid_stamped_on_study -q`
Expected: FAIL (`Claim` has no `content_key`; pmcid not stamped).

- [ ] **Step 3a: Add `content_key` to the Claim model**

In `src/living_evidence/tools/schema/models.py`, in `class Claim`, after `provenance: Provenance | None = None` add:

```python
    content_key: str | None = None       # stable identity for review-overlay binding
```

- [ ] **Step 3b: Stamp `content_key` in `build_claims`**

In `src/living_evidence/tools/extract/claims.py`:

Change the signature:
```python
def build_claims(study_id: str, drafts: list[dict[str, Any]],
                 fetched: str | None = None, study_key: str | None = None) -> list[Claim]:
```

Add the import at top:
```python
from living_evidence.tools.review.identity import claim_content_key
```

In the loop, after building `outcome`/`intervention`/`comparator` and before constructing `Claim(...)`, compute:
```python
        ckey = claim_content_key(study_key, outcome, intervention, comparator) if study_key else None
```

And in the `Claim(...)` constructor add the field:
```python
            content_key=ckey,
```

- [ ] **Step 3c: Pass `study_key` + stamp `pmcid` in `extract_run.py`**

In `src/living_evidence/tools/pipeline/extract_run.py`:

Add imports:
```python
from living_evidence.tools.review.identity import study_content_key
```

Change `resolve_fulltext` to return the pmcid for PMC hits. Replace its PMC branch body:
```python
    if pmid and fetch is not None:
        kw = {} if sleep is None else {"sleep": sleep}
        try:
            xml, pmcid = pmc.fetch_pmc_xml(pmid, fetch=fetch, api_key=api_key, **kw)
        except pmc.PmcTransientError:
            return None, "pmc_error", None
        if xml:
            (fulltext_dir / f"{study.study_id}.xml").write_bytes(xml)
            text = pmc.jats_to_text(xml)
            if text:
                return text, "pmc", pmcid
    return None, None, None
```
And update its other returns to 3-tuples: `return local, "local", None` and the top `return None, None, None`.

In `run_extract`, update the call site and stamp pmcid:
```python
        text, source, pmcid = resolve_fulltext(study, fulltext_dir, fetch, api_key, sleep=sleep)
        if text is None:
            ...
            continue
        if pmcid and "pmcid" not in study.identifiers:
            study = study.model_copy(update={
                "identifiers": {**study.identifiers, "pmcid": pmcid}})
            write_node(study, study_path)   # persist the pmcid
```
(Place the pmcid stamp right after the `if text is None` block, before `digest`/extract.)

Update the `build_claims` call to pass `study_key`:
```python
        claims = build_claims(study.study_id, drafts, fetched="full-text",
                              study_key=study_content_key(study.identifiers))
```

(`resolve_fulltext` is also called directly in `tests/test_extract_run.py`? It is not — only via `run_extract`. No test calls it directly, so the 3-tuple change is internal.)

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv/bin/python -m pytest tests/test_claims_build.py tests/test_extract_run.py -q`
Expected: PASS (all, including the two new).

- [ ] **Step 5: Commit**

```bash
git add src/living_evidence/tools/schema/models.py src/living_evidence/tools/extract/claims.py src/living_evidence/tools/pipeline/extract_run.py tests/test_claims_build.py tests/test_extract_run.py
git commit -m "review: stamp content_key on claims, pmcid on studies"
```

---

### Task 3: Overlay model — load + apply + stale + rollup

**Files:**
- Create: `src/living_evidence/tools/review/overlay.py`
- Test: `tests/test_review_overlay.py`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_review_overlay.py
from living_evidence.tools.review.overlay import (
    Overlay, apply_to_study, apply_to_claim,
)
from living_evidence.tools.schema.models import (
    Study, Claim, Facet, VenueType, Finding,
)


def _study():
    return Study(study_id="s_1", venue_type=VenueType.peer_reviewed_journal,
                 identifiers={"pmid": "42175743"}, title="News item")


def _claim(ck="ck_abc", val=1.22):
    return Claim(claim_id="c_1", study_id="s_1", frame="PICO",
                 intervention=Facet(label="Tirzepatide"), outcome=Facet(label="thyroid ca"),
                 population=Facet(label="adults"), comparator=Facet(label="placebo"),
                 finding=Finding(effect="OR", value=val, ci=[0.22, 6.8]),
                 content_key=ck)


def test_overlay_from_dict_and_lookup():
    ov = Overlay.from_dict({
        "studies": {"pmid:42175743": {"verdict": "reject", "note": "news"}},
        "claims": {"ck_abc": {"verdict": "flag", "note": "check"}},
    })
    assert ov.study("pmid:42175743")["verdict"] == "reject"
    assert ov.claim("ck_abc")["verdict"] == "flag"
    assert ov.study("pmid:nope") is None


def test_apply_study_reject_excludes():
    ov = Overlay.from_dict({"studies": {"pmid:42175743": {"verdict": "reject", "note": "news"}}})
    s, decision = apply_to_study(_study(), ov)
    assert decision == "reject" and s.lifecycle_status.value == "found"  # excluded marker
    assert s.needs_review is True and "reject" in " ".join(s.review_reasons).lower()


def test_apply_claim_field_correction_overrides_value():
    ov = Overlay.from_dict({"claims": {"ck_abc": {
        "verdict": "approve",
        "field_corrections": {"finding.value": {"value": 2.5, "ci": [0.49, 12.86],
                                                 "note": "per Table 3"}}}}})
    c, decision = apply_to_claim(_claim(), ov)
    assert c.finding.value == 2.5 and c.finding.ci == [0.49, 12.86]
    assert c.needs_review is False
    assert any("human-corrected" in r for r in c.review_reasons)


def test_apply_claim_flag_sets_needs_review():
    ov = Overlay.from_dict({"claims": {"ck_abc": {"verdict": "flag", "note": "verify vs Table 3"}}})
    c, _ = apply_to_claim(_claim(), ov)
    assert c.needs_review is True and "verify vs Table 3" in " ".join(c.review_reasons)


def test_stale_keys_detected():
    ov = Overlay.from_dict({"claims": {"ck_gone": {"verdict": "approve"},
                                       "ck_abc": {"verdict": "flag"}}})
    present = {"ck_abc"}
    assert ov.stale_claim_keys(present) == {"ck_gone"}


def test_rollup_counts():
    ov = Overlay.from_dict({"claims": {
        "ck_a": {"verdict": "approve"},
        "ck_b": {"verdict": "reject"},
        "ck_c": {"verdict": "flag"},
        "ck_d": {"verdict": "approve", "field_corrections": {"finding.value": {"value": 1}}},
    }})
    r = ov.rollup(present_claim_keys={"ck_a", "ck_b", "ck_c", "ck_d"})
    assert r == {"approved": 2, "rejected": 1, "flagged": 1, "corrected": 1, "stale": 0}
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/python -m pytest tests/test_review_overlay.py -q`
Expected: FAIL (`ModuleNotFoundError: ...review.overlay`).

- [ ] **Step 3: Write minimal implementation**

```python
# src/living_evidence/tools/review/overlay.py
"""The human-review overlay: load decisions and apply them on top of pristine,
machine-generated nodes at read time. Re-runs never touch the overlay; it
re-attaches by content identity (see identity.py)."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from living_evidence.tools.review.identity import study_content_key
from living_evidence.tools.schema.models import Claim, Study


class Overlay:
    def __init__(self, studies: dict[str, dict], claims: dict[str, dict]):
        self._studies = studies
        self._claims = claims

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Overlay":
        return cls(dict(data.get("studies") or {}), dict(data.get("claims") or {}))

    @classmethod
    def load(cls, path: str | Path) -> "Overlay":
        p = Path(path)
        if not p.exists():
            return cls({}, {})
        return cls.from_dict(json.loads(p.read_text(encoding="utf-8")))

    def study(self, key: str | None) -> dict | None:
        return self._studies.get(key) if key else None

    def claim(self, key: str | None) -> dict | None:
        return self._claims.get(key) if key else None

    def stale_claim_keys(self, present: set[str]) -> set[str]:
        return set(self._claims) - set(present)

    def rollup(self, present_claim_keys: set[str]) -> dict[str, int]:
        out = {"approved": 0, "rejected": 0, "flagged": 0, "corrected": 0, "stale": 0}
        for k, d in self._claims.items():
            v = d.get("verdict")
            if v == "approve":
                out["approved"] += 1
            elif v == "reject":
                out["rejected"] += 1
            elif v == "flag":
                out["flagged"] += 1
            if d.get("field_corrections"):
                out["corrected"] += 1
        out["stale"] = len(self.stale_claim_keys(present_claim_keys))
        return out


def _set_path(obj, dotted: str, value) -> None:
    # supports one level of nesting, e.g. "finding.value" -> obj.finding.value
    head, _, tail = dotted.partition(".")
    target = getattr(obj, head)
    if tail:
        setattr(target, tail, value)
    else:
        setattr(obj, head, value)


def apply_to_study(study: Study, ov: Overlay) -> tuple[Study, str | None]:
    d = ov.study(study_content_key(study.identifiers))
    if not d:
        return study, None
    verdict = d.get("verdict")
    reasons = list(study.review_reasons)
    needs = study.needs_review
    if verdict == "reject":
        reasons.append(f"human: reject — {d.get('note', '')}".strip())
        needs = True
    elif verdict == "flag":
        reasons.append(f"human: flag — {d.get('note', '')}".strip())
        needs = True
    return study.model_copy(update={"needs_review": needs, "review_reasons": reasons}), verdict


def apply_to_claim(claim: Claim, ov: Overlay) -> tuple[Claim, str | None]:
    d = ov.claim(claim.content_key)
    if not d:
        return claim, None
    updated = claim.model_copy(deep=True)
    reasons = list(updated.review_reasons)
    corrections = d.get("field_corrections") or {}
    for path, corr in corrections.items():
        # corr may carry several keys (value, ci, note); apply the value-bearing ones
        for field in ("value", "ci", "effect", "direction", "label", "code"):
            if field in corr:
                leaf = path if path.endswith(field) else f"{path.rsplit('.', 1)[0]}.{field}" if "." in path else path
                _set_path(updated, path if field == path.rpartition('.')[2] else path, corr[field]) \
                    if False else None
        # simpler: the dotted path targets the primary field; set it to corr["value"]
        if "value" in corr:
            _set_path(updated, path, corr["value"])
        if "ci" in corr and "." in path:
            _set_path(updated, path.rsplit(".", 1)[0] + ".ci", corr["ci"])
        reasons.append(f"human-corrected {path} — {corr.get('note', '')}".strip())
    verdict = d.get("verdict")
    needs = updated.needs_review
    if verdict == "flag":
        reasons.append(f"human: flag — {d.get('note', '')}".strip())
        needs = True
    elif verdict in ("approve", "reject") and corrections:
        needs = False  # human resolved the corrected fields
    elif verdict == "approve":
        needs = False
    return updated.model_copy(update={"needs_review": needs, "review_reasons": reasons}), verdict
```

Note for the implementer: the loop over `("value","ci",...)` above is over-built; keep ONLY the two concrete `if "value"`/`if "ci"` blocks plus the `reasons.append`. Delete the dead `for field in (...)` block (it is a no-op `if False`). The test `test_apply_claim_field_correction_overrides_value` is the contract: `finding.value`→2.5 and `finding.ci`→[0.49,12.86].

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/python -m pytest tests/test_review_overlay.py -q`
Expected: PASS (7 tests).

- [ ] **Step 5: Commit**

```bash
git add src/living_evidence/tools/review/overlay.py tests/test_review_overlay.py
git commit -m "review: overlay load + apply + stale + rollup"
```

---

### Task 4: Reviews merge-import

**Files:**
- Create: `src/living_evidence/tools/review/reviews_io.py`
- Test: `tests/test_review_io.py`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_review_io.py
import json
from living_evidence.tools.review.reviews_io import import_reviews, reviews_path


def test_import_into_empty(tmp_path):
    export = tmp_path / "reviews-export.json"
    export.write_text(json.dumps({"claims": {"ck_a": {"verdict": "approve"}}}))
    out = import_reviews(tmp_path, export, slug="glp1-cancer")
    saved = json.loads(reviews_path(tmp_path, "glp1-cancer").read_text())
    assert saved["claims"]["ck_a"]["verdict"] == "approve"
    assert out["claims"] == 1 and out["studies"] == 0


def test_import_merges_without_clobber(tmp_path):
    rp = reviews_path(tmp_path, "glp1-cancer")
    rp.parent.mkdir(parents=True, exist_ok=True)
    rp.write_text(json.dumps({"claims": {"ck_a": {"verdict": "approve"}},
                              "studies": {"pmid:1": {"verdict": "reject"}}}))
    export = tmp_path / "e.json"
    export.write_text(json.dumps({"claims": {"ck_b": {"verdict": "flag"}}}))
    import_reviews(tmp_path, export, slug="glp1-cancer")
    saved = json.loads(rp.read_text())
    assert set(saved["claims"]) == {"ck_a", "ck_b"}       # merged, not clobbered
    assert saved["studies"]["pmid:1"]["verdict"] == "reject"


def test_reimport_updates_entry(tmp_path):
    export1 = tmp_path / "e1.json"; export1.write_text(json.dumps({"claims": {"ck_a": {"verdict": "flag"}}}))
    export2 = tmp_path / "e2.json"; export2.write_text(json.dumps({"claims": {"ck_a": {"verdict": "approve"}}}))
    import_reviews(tmp_path, export1, slug="glp1-cancer")
    import_reviews(tmp_path, export2, slug="glp1-cancer")
    saved = json.loads(reviews_path(tmp_path, "glp1-cancer").read_text())
    assert saved["claims"]["ck_a"]["verdict"] == "approve"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/python -m pytest tests/test_review_io.py -q`
Expected: FAIL (`ModuleNotFoundError`).

- [ ] **Step 3: Write minimal implementation**

```python
# src/living_evidence/tools/review/reviews_io.py
"""Merge-import a browser-exported reviews file into reviews/<slug>.json. Merges
by content key (re-import updates an entry); never clobbers unrelated entries."""
from __future__ import annotations

import json
from pathlib import Path


def reviews_path(store_dir: str | Path, slug: str) -> Path:
    return Path(store_dir) / "reviews" / f"{slug}.json"


def import_reviews(store_dir: str | Path, export_file: str | Path, slug: str) -> dict:
    incoming = json.loads(Path(export_file).read_text(encoding="utf-8"))
    rp = reviews_path(store_dir, slug)
    rp.parent.mkdir(parents=True, exist_ok=True)
    current = json.loads(rp.read_text(encoding="utf-8")) if rp.exists() else {}
    for section in ("studies", "claims"):
        merged = dict(current.get(section) or {})
        merged.update(incoming.get(section) or {})   # incoming wins on key collision
        current[section] = merged
    rp.write_text(json.dumps(current, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return {"studies": len(incoming.get("studies") or {}),
            "claims": len(incoming.get("claims") or {})}
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/python -m pytest tests/test_review_io.py -q`
Expected: PASS (3 tests).

- [ ] **Step 5: Commit**

```bash
git add src/living_evidence/tools/review/reviews_io.py tests/test_review_io.py
git commit -m "review: merge-import exported reviews file"
```

---

### Task 5: HTML template + data generator

**Files:**
- Create: `src/living_evidence/tools/review/template.html`
- Create: `src/living_evidence/tools/review/generate.py`
- Test: `tests/test_review_generate.py`

- [ ] **Step 1: Create the committed static template**

Create `src/living_evidence/tools/review/template.html` with this EXACT content (the single `__DATA__` token is the only thing `generate.py` replaces):

```html
<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>Living Evidence — Review</title>
<style>
 body{font:14px/1.5 system-ui,sans-serif;margin:0;color:#1a1a1a}
 header{position:sticky;top:0;background:#0f172a;color:#fff;padding:10px 16px;display:flex;gap:16px;align-items:center;flex-wrap:wrap}
 header b{font-size:15px} .counts{opacity:.85} button{cursor:pointer}
 #export{margin-left:auto;background:#22c55e;border:0;color:#06280f;font-weight:700;padding:8px 14px;border-radius:6px}
 .study{border-bottom:1px solid #e5e7eb;padding:10px 16px}
 .study h2{font-size:15px;margin:.2em 0} .links a{margin-right:10px;font-size:12px}
 .claim{display:grid;grid-template-columns:1fr 1fr;gap:12px;border:1px solid #e5e7eb;border-radius:8px;margin:10px 0;padding:10px;background:#fafafa}
 .field{margin:3px 0} .field .q{color:#64748b;font-size:12px;display:block}
 .evidence{background:#fff;border:1px solid #eee;padding:8px;max-height:340px;overflow:auto;white-space:pre-wrap;font-size:13px}
 .verdict{grid-column:1/3;border-top:1px dashed #ddd;padding-top:8px}
 mark{background:#fde68a} input[type=text]{width:60%}
 .flagged{outline:2px solid #f59e0b}
</style></head><body>
<header>
 <b>Review: <span id="slug"></span></b>
 <span class="counts" id="counts"></span>
 <input type="text" id="search" placeholder="search evidence…">
 <button id="export">Export reviews</button>
</header>
<main id="app"></main>
<script id="data" type="application/json">__DATA__</script>
<script>
const DATA = JSON.parse(document.getElementById('data').textContent);
const LS = 'le-review-' + DATA.slug;
const marks = JSON.parse(localStorage.getItem(LS) || '{"studies":{},"claims":{}}');
document.getElementById('slug').textContent = DATA.slug;
function save(){localStorage.setItem(LS, JSON.stringify(marks)); renderCounts();}
function renderCounts(){
  const c = Object.values(marks.claims);
  const n = v => c.filter(x=>x.verdict===v).length;
  document.getElementById('counts').textContent =
    `${DATA.studies.length} studies · ${DATA.studies.reduce((a,s)=>a+s.claims.length,0)} claims · `
    + `✔${n('approve')} �’${n('reject')} ⚑${n('flag')}`;
}
function hl(text, quotes){
  let out = text;
  (quotes||[]).filter(Boolean).forEach(q=>{
    const idx = out.toLowerCase().indexOf(q.toLowerCase().slice(0,40));
    if(idx>=0){const seg=out.substr(idx,q.length); out = out.replace(seg, '<mark>'+seg+'</mark>');}
  });
  return out;
}
function field(label, f){
  if(!f) return '';
  const q = f.quote ? `<span class="q">“${f.quote}”</span>` : '';
  return `<div class="field"><b>${label}:</b> ${f.label ?? ''} ${f.confidence!=null?`(${f.confidence})`:''}${q}</div>`;
}
function render(){
  const app = document.getElementById('app'); app.innerHTML='';
  DATA.studies.forEach(s=>{
    const sm = marks.studies[s.content_key] || {};
    const div = document.createElement('div'); div.className='study';
    div.innerHTML = `<h2>${s.title||''} <small>· ${s.study_type||''}</small></h2>
      <div class="links">${s.links.map(l=>`<a href="${l.url}" target="_blank">${l.label} ↗</a>`).join('')}</div>
      <label>study: <select data-sk="${s.content_key}" class="sv">
        <option value="">—</option><option ${sm.verdict==='approve'?'selected':''}>approve</option>
        <option ${sm.verdict==='reject'?'selected':''}>reject</option></select></label>`;
    s.claims.forEach(c=>{
      const cm = marks.claims[c.content_key] || {};
      const ev = hl(s.fulltext||'(no full text — see source links)', [c.outcome?.quote, c.intervention?.quote, c.finding?.quote]);
      const cl = document.createElement('div'); cl.className='claim'+(cm.verdict==='flag'?' flagged':'');
      cl.innerHTML = `<div>
          ${field('I', c.intervention)}${field('C', c.comparator)}${field('O', c.outcome)}
          <div class="field"><b>Finding:</b> ${c.finding? (c.finding.effect||'')+' '+(c.finding.value??'')+' '+JSON.stringify(c.finding.ci||''):'—'}
            <span class="q">“${c.finding?.quote||''}”</span></div>
        </div>
        <div class="evidence">${ev}</div>
        <div class="verdict">
          verdict:
          <label><input type="radio" name="v_${c.content_key}" value="approve" ${cm.verdict==='approve'?'checked':''}>approve</label>
          <label><input type="radio" name="v_${c.content_key}" value="reject" ${cm.verdict==='reject'?'checked':''}>reject</label>
          <label><input type="radio" name="v_${c.content_key}" value="flag" ${cm.verdict==='flag'?'checked':''}>flag</label>
          &nbsp; correct finding.value: <input type="text" class="fc" data-ck="${c.content_key}" placeholder="e.g. 2.50 ci 0.49-12.86 — note" value="${cm._fc_raw||''}">
          &nbsp; note: <input type="text" class="nt" data-ck="${c.content_key}" value="${cm.note||''}">
        </div>`;
      div.appendChild(cl);
    });
    app.appendChild(div);
  });
  bind();
}
function bind(){
  document.querySelectorAll('input[type=radio]').forEach(r=>r.onchange=e=>{
    const ck=e.target.name.slice(2); marks.claims[ck]=marks.claims[ck]||{}; marks.claims[ck].verdict=e.target.value; save(); render();});
  document.querySelectorAll('.nt').forEach(i=>i.onchange=e=>{
    const ck=e.target.dataset.ck; marks.claims[ck]=marks.claims[ck]||{}; marks.claims[ck].note=e.target.value; save();});
  document.querySelectorAll('.fc').forEach(i=>i.onchange=e=>{
    const ck=e.target.dataset.ck; marks.claims[ck]=marks.claims[ck]||{}; marks.claims[ck]._fc_raw=e.target.value; save();});
  document.querySelectorAll('.sv').forEach(s=>s.onchange=e=>{
    const sk=e.target.dataset.sk; marks.studies[sk]=marks.studies[sk]||{}; marks.studies[sk].verdict=e.target.value||undefined; save();});
}
document.getElementById('search').oninput=e=>{
  const q=e.target.value.toLowerCase();
  document.querySelectorAll('.evidence').forEach(ev=>{ev.parentElement.style.display = !q||ev.textContent.toLowerCase().includes(q)?'':'none';});
};
function buildExport(){
  const out={studies:{},claims:{}};
  for(const [k,v] of Object.entries(marks.studies)) if(v.verdict) out.studies[k]={verdict:v.verdict,note:v.note||''};
  for(const [k,v] of Object.entries(marks.claims)){
    const e={}; if(v.verdict) e.verdict=v.verdict; if(v.note) e.note=v.note;
    if(v._fc_raw && v._fc_raw.trim()) e.field_corrections={'finding.value':{raw:v._fc_raw.trim()}};
    if(Object.keys(e).length) out.claims[k]=e;
  }
  return out;
}
document.getElementById('export').onclick=()=>{
  const blob=new Blob([JSON.stringify(buildExport(),null,2)],{type:'application/json'});
  const a=document.createElement('a'); a.href=URL.createObjectURL(blob); a.download='reviews-'+DATA.slug+'.json'; a.click();
};
render(); renderCounts();
</script></body></html>
```

- [ ] **Step 2: Write the failing test**

```python
# tests/test_review_generate.py
import json
from pathlib import Path
from living_evidence.tools.review.generate import generate_review_html


def _seed_store(tmp_path):
    (tmp_path / "studies").mkdir(); (tmp_path / "claims").mkdir(); (tmp_path / "fulltext").mkdir()
    from living_evidence.tools.schema.mdio import write_node
    from living_evidence.tools.schema.models import Study, Claim, Facet, Finding, VenueType
    s = Study(study_id="s_1", venue_type=VenueType.peer_reviewed_journal,
              identifiers={"pmid": "42164611", "doi": "10.1/x", "pmcid": "13184147"},
              title="Barrett study", study_type="primary")
    write_node(s, tmp_path / "studies" / "s_1.json")
    c = Claim(claim_id="c_1", study_id="s_1", frame="PICO",
              intervention=Facet(label="Liraglutide", quote="liraglutide users"),
              outcome=Facet(label="Esophageal cancer", quote="incident EC"),
              population=Facet(label="adults"), comparator=Facet(label="sleeve gastrectomy"),
              finding=Finding(effect="RR", value=1.0, ci=[0.42, 2.4], quote="RR 1.0"),
              content_key="ck_xyz")
    write_node(c, tmp_path / "claims" / "c_1.json")
    (tmp_path / "fulltext" / "s_1.xml").write_bytes(
        b'<pmc-articleset><article><front><article-meta><article-title>T</article-title>'
        b'<abstract><p>incident EC RR 1.0 observed.</p></abstract></article-meta></front>'
        b'<body><sec><p>Results.</p></sec></body></article></pmc-articleset>')


def test_generate_writes_html_with_embedded_data(tmp_path):
    _seed_store(tmp_path)
    out = generate_review_html(tmp_path, slug="glp1-cancer")
    assert out.name == "review-glp1-cancer.html" and out.exists()
    html = out.read_text(encoding="utf-8")
    assert "__DATA__" not in html                       # placeholder was filled
    start = html.index('<script id="data"')
    payload = html[html.index('>', start) + 1: html.index('</script>', start)]
    data = json.loads(payload)
    assert data["slug"] == "glp1-cancer"
    st = data["studies"][0]
    assert st["content_key"] == "pmid:42164611"
    assert any(l["url"].endswith("42164611/") for l in st["links"])      # PubMed link
    assert any("PMC13184147" in l["url"] for l in st["links"])           # PMC link
    cl = st["claims"][0]
    assert cl["content_key"] == "ck_xyz" and cl["finding"]["value"] == 1.0
    assert "incident EC" in st["fulltext"]               # rendered full text embedded


def test_template_is_static_committed_file():
    tpl = Path("src/living_evidence/tools/review/template.html").read_text()
    assert "__DATA__" in tpl and '<script id="data"' in tpl and "buildExport" in tpl
```

- [ ] **Step 3: Run test to verify it fails**

Run: `.venv/bin/python -m pytest tests/test_review_generate.py -q`
Expected: FAIL (`ModuleNotFoundError: ...review.generate`).

- [ ] **Step 4: Write minimal implementation**

```python
# src/living_evidence/tools/review/generate.py
"""Fill the committed static template with store data -> review-<slug>.html.
NO model involvement: read store, serialize, splice into the __DATA__ token. The
template owns all layout/CSS/JS; this only injects data."""
from __future__ import annotations

import json
from pathlib import Path

from living_evidence.tools.review.identity import study_content_key
from living_evidence.tools.schema.mdio import read_node
from living_evidence.tools.sources import pmc

_TEMPLATE = Path(__file__).with_name("template.html")


def _links(ids: dict) -> list[dict]:
    out = []
    if ids.get("pmid"):
        out.append({"label": "PubMed", "url": f"https://pubmed.ncbi.nlm.nih.gov/{ids['pmid']}/"})
    if ids.get("doi"):
        out.append({"label": "DOI", "url": f"https://doi.org/{ids['doi']}"})
    if ids.get("pmcid"):
        out.append({"label": "PMC full text",
                    "url": f"https://www.ncbi.nlm.nih.gov/pmc/articles/PMC{ids['pmcid']}/"})
        out.append({"label": "PMC PDF",
                    "url": f"https://www.ncbi.nlm.nih.gov/pmc/articles/PMC{ids['pmcid']}/pdf/"})
    return out


def _facet(f) -> dict | None:
    if f is None:
        return None
    return {"label": f.label, "quote": f.quote, "confidence": f.confidence}


def _claim_payload(c) -> dict:
    fn = c.finding
    return {
        "content_key": c.content_key, "claim_id": c.claim_id,
        "intervention": _facet(c.intervention), "comparator": _facet(c.comparator),
        "outcome": _facet(c.outcome),
        "finding": ({"effect": fn.effect, "value": fn.value, "ci": fn.ci, "quote": fn.quote}
                    if fn else None),
        "needs_review": c.needs_review,
    }


def generate_review_html(store_dir: str | Path, slug: str) -> Path:
    store = Path(store_dir)
    claims_by_study: dict[str, list] = {}
    for cf in sorted((store / "claims").glob("c_*.json")):
        c = read_node(cf)
        claims_by_study.setdefault(c.study_id, []).append(c)

    studies = []
    for sf in sorted((store / "studies").glob("s_*.json")):
        s = read_node(sf)
        ft = store / "fulltext" / f"{s.study_id}.xml"
        fulltext = pmc.jats_to_text(ft.read_bytes()) if ft.exists() else (s.body or "")
        studies.append({
            "content_key": study_content_key(s.identifiers), "study_id": s.study_id,
            "title": s.title, "study_type": s.study_type, "links": _links(s.identifiers),
            "fulltext": fulltext,
            "claims": [_claim_payload(c) for c in claims_by_study.get(s.study_id, [])],
        })

    payload = json.dumps({"slug": slug, "studies": studies}, ensure_ascii=False)
    html = _TEMPLATE.read_text(encoding="utf-8").replace("__DATA__", payload)
    out = store / f"review-{slug}.html"
    out.write_text(html, encoding="utf-8")
    return out
```

- [ ] **Step 5: Run test to verify it passes**

Run: `.venv/bin/python -m pytest tests/test_review_generate.py -q`
Expected: PASS (2 tests).

- [ ] **Step 6: Commit**

```bash
git add src/living_evidence/tools/review/template.html src/living_evidence/tools/review/generate.py tests/test_review_generate.py
git commit -m "review: static HTML template + data generator"
```

---

### Task 6: Ledger review phase + record_review + next_action

**Files:**
- Modify: `src/living_evidence/tools/state/ledger.py`
- Test: extend `tests/test_state_ledger.py`

- [ ] **Step 1: Write the failing test**

```python
# append to tests/test_state_ledger.py
def test_record_review_sets_phase_and_next_action():
    from living_evidence.tools.state.ledger import record_review, record_extract, next_action
    s = new_state("store", now=NOW)
    set_protocol(s, _protocol(), now=NOW)
    record_run(s, {"accepted": 3, "queued": 0, "rejected": 0, "total": 3, "trials": 0}, now=NOW2)
    record_extract(s, {"studies_extracted": 3, "claims": 9, "flagged_claims": 0,
                       "needs_fulltext": [], "pmc_errors": []}, now=NOW2)
    record_review(s, {"approved": 5, "rejected": 1, "flagged": 2, "corrected": 1, "stale": 0}, now=NOW2)
    assert s.phases["review"].status == PhaseStatus.done
    assert s.phases["review"].counts == {"approved": 5, "rejected": 1, "flagged": 2,
                                         "corrected": 1, "stale": 0}
    assert any(e.kind == "review" for e in s.lineage)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/python -m pytest tests/test_state_ledger.py::test_record_review_sets_phase_and_next_action -q`
Expected: FAIL (`record_review` undefined).

- [ ] **Step 3: Implement record_review + advance next_action**

In `src/living_evidence/tools/state/ledger.py`, after `record_extract`, add:

```python
def record_review(state: ProjectState, rollup: dict, now: str) -> None:
    """Map a reviews-import rollup onto the review phase."""
    state.phases["review"] = PhaseState(
        status=PhaseStatus.done,
        counts={k: rollup.get(k, 0) for k in
                ("approved", "rejected", "flagged", "corrected", "stale")},
        last_run=now)
    state.lineage.append(LineageEvent(date=now, kind="review", detail=json.dumps(rollup)))
    state.updated = now
```

Then extend `next_action`. Replace the final `return` of `next_action` with:

```python
    if state.phases.get("extract") and state.phases["extract"].status == PhaseStatus.done \
            and (("review" not in state.phases) or state.phases["review"].status != PhaseStatus.done):
        return ("Extract done. Run `review-ui`, open review-<slug>.html, mark claims "
                "against the evidence, then hand back the exported reviews file.")
    if state.phases.get("review") and state.phases["review"].status == PhaseStatus.done:
        return ("Review applied. Re-extract picks up new full text; your reviews "
                "re-attach automatically. Resolve any `stale` entries.")
    return ("Review accepted (studies/), queued (_queue/), rejected (_rejected/); "
            "then run `extract` to build claims.")
```

(Keep the earlier `if state.protocol is None` / `find pending` / `extract blocked` branches unchanged at the top of `next_action`.)

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/python -m pytest tests/test_state_ledger.py -q`
Expected: PASS (all).

- [ ] **Step 5: Commit**

```bash
git add src/living_evidence/tools/state/ledger.py tests/test_state_ledger.py
git commit -m "review: ledger review phase + record_review + next_action"
```

---

### Task 7: CLI — review-ui, reviews import, status rollup

**Files:**
- Modify: `src/living_evidence/tools/schema/cli.py`
- Test: `tests/test_cli_review.py`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_cli_review.py
import json
from living_evidence.tools.schema.cli import main
from living_evidence.tools.schema.mdio import write_node
from living_evidence.tools.schema.models import Study, Claim, Facet, Finding, VenueType


def _seed(store):
    (store / "studies").mkdir(parents=True); (store / "claims").mkdir(); (store / "fulltext").mkdir()
    write_node(Study(study_id="s_1", venue_type=VenueType.peer_reviewed_journal,
                     identifiers={"pmid": "42164611"}, title="t", study_type="primary"),
               store / "studies" / "s_1.json")
    write_node(Claim(claim_id="c_1", study_id="s_1", frame="PICO",
                     intervention=Facet(label="Liraglutide"), outcome=Facet(label="EC"),
                     population=Facet(label="adults"), content_key="ck_xyz",
                     finding=Finding(effect="RR", value=1.0)),
               store / "claims" / "c_1.json")


def test_review_ui_generates_html(tmp_path, capsys):
    store = tmp_path / "store"; _seed(store)
    _run_init(store)
    rc = main(["review-ui", "--store", str(store)])
    assert rc == 0
    assert (store / "review-store.html").exists()


def test_reviews_import_merges_and_records_phase(tmp_path, capsys):
    store = tmp_path / "store"; _seed(store)
    _run_init(store)
    exp = tmp_path / "exp.json"
    exp.write_text(json.dumps({"claims": {"ck_xyz": {"verdict": "approve"}}}))
    rc = main(["reviews", "import", str(exp), "--store", str(store)])
    assert rc == 0
    saved = json.loads((store / "reviews" / "store.json").read_text())
    assert saved["claims"]["ck_xyz"]["verdict"] == "approve"
    state = json.loads((store / "state.json").read_text())
    assert state["phases"]["review"]["status"] == "done"
    assert state["phases"]["review"]["counts"]["approved"] == 1


def _run_init(store):
    main(["init", str(store)])
```

Note: the slug is the store directory's name (here `store`). `review-ui` writes `review-<slug>.html`; `reviews import` writes `reviews/<slug>.json`.

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/python -m pytest tests/test_cli_review.py -q`
Expected: FAIL (unknown command `review-ui`).

- [ ] **Step 3: Add the subcommands + handlers**

In `cli.py` `_build`/argparse section (after the `extract` parser block), add:

```python
    p_reviewui = sub.add_parser("review-ui", help="generate the review HTML for the store")
    p_reviewui.add_argument("--store", required=True)

    p_reviews = sub.add_parser("reviews", help="reviews overlay operations")
    reviews_sub = p_reviews.add_subparsers(dest="reviews_cmd", required=True)
    p_rimport = reviews_sub.add_parser("import", help="merge an exported reviews file")
    p_rimport.add_argument("file")
    p_rimport.add_argument("--store", required=True)
```

After the `extract` command handler, add:

```python
    if args.command == "review-ui":
        from living_evidence.tools.review.generate import generate_review_html
        slug = Path(args.store).name
        out = generate_review_html(args.store, slug=slug)
        print(json.dumps({"html": str(out), "slug": slug}))
        return 0

    if args.command == "reviews" and args.reviews_cmd == "import":
        from living_evidence.tools.review.reviews_io import import_reviews, reviews_path
        from living_evidence.tools.review.overlay import Overlay
        from living_evidence.tools.review.identity import study_content_key
        from living_evidence.tools.schema.mdio import read_node
        from living_evidence.tools.state.io import state_path, load_state, save_state
        from living_evidence.tools.state.ledger import record_review
        slug = Path(args.store).name
        try:
            counts = import_reviews(args.store, args.file, slug=slug)
        except (OSError, json.JSONDecodeError) as exc:
            print(json.dumps({"error": f"cannot import reviews: {exc}"}))
            return 1
        present = set()
        for cf in (Path(args.store) / "claims").glob("c_*.json"):
            present.add(read_node(cf).content_key)
        present.discard(None)
        ov = Overlay.load(reviews_path(args.store, slug))
        rollup = ov.rollup(present)
        if state_path(args.store).exists():
            state = load_state(args.store)
            record_review(state, rollup, now=_now())
            save_state(state, args.store)
        print(json.dumps({"imported": counts, "rollup": rollup}))
        return 0
```

Add a review rollup line to the `status` text renderer: after the `phases:` loop in the `status` text branch, add:

```python
        rv = state.phases.get("review")
        if rv and rv.counts:
            lines.append("review: " + ", ".join(f"{k}={v}" for k, v in rv.counts.items()))
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/python -m pytest tests/test_cli_review.py -q`
Expected: PASS (2 tests).

- [ ] **Step 5: Run the full suite**

Run: `.venv/bin/python -m pytest -q`
Expected: PASS (all — ~215 tests).

- [ ] **Step 6: Commit**

```bash
git add src/living_evidence/tools/schema/cli.py tests/test_cli_review.py
git commit -m "review: CLI review-ui + reviews import + status rollup"
```

---

### Task 8: Skill orchestration (Phase 2 REVIEW)

**Files:**
- Modify: `.claude/skills/living-evidence/SKILL.md` (vault: `/Users/bianjiang/Library/Mobile Documents/iCloud~md~obsidian/Documents/ji0ng.bi0n/.claude/skills/living-evidence/SKILL.md`)

- [ ] **Step 1: Add a Phase 2 — Review section**

After the "Extract and later phases" section, insert:

```markdown
## Phase 2 — Review (human validation of extracted claims)

The user drives this by intent; map keywords to CLI calls and ALWAYS open with the current phase (from `status`).

| User says | Run | Then tell the user |
|---|---|---|
| "review / validate / check the claims / open the UI" | `LE review-ui --store "$STORE"` | "Generated `review-<slug>.html` in the store — open it in a browser, mark claims against the evidence, click Export, and hand me the downloaded `reviews-<slug>.json`." |
| (hands back the exported file, or "import my review") | `LE reviews import <file> --store "$STORE"` | report `imported` + `rollup` (approved/rejected/flagged/corrected/stale); call out any `stale` entries. |
| "where are we / status" | `LE status --store "$STORE" --format text` | show the phase table incl. the `review:` rollup + the `next:` line. |
| "re-extract / re-run" | `LE extract ...` | remind: reviews re-attach automatically by content key; only `stale` entries need attention. |

The overlay lives at `$STORE/reviews/<slug>.json` and is applied at read time — re-find/re-extract never wipe it. `review-ui` regenerates the HTML from the committed template (deterministic; never hand-author it).
```

- [ ] **Step 2: Update the Phase 1 results-review note**

In the existing "Present results for review" section, change the final bullet to point at review-ui:

```markdown
  - To validate extracted claims against source evidence, run Phase 2 — Review (`review-ui`), not ad-hoc reading.
```

- [ ] **Step 3: Commit (vault file is not in the repo — note only)**

The SKILL.md lives in the iCloud vault, outside the git repo. No repo commit; the edit is live immediately. Note in the run log that SKILL.md Phase 2 was added.

---

## Self-Review

**Spec coverage:** architecture (Tasks 1,3,5), content keys (1), overlay schema + apply (3), CLI surface (7), skill orchestration (8), ledger review phase (6), HTML claim-vs-evidence + source links (5), stale detection (3), survival (3 test), testing (every task). `content_key` + `pmcid` stamping (2). All spec sections mapped.

**Placeholder scan:** Task 3's `apply_to_claim` flags a dead `for field in (...)` block — the plan explicitly tells the implementer to delete it and keep the two concrete `if "value"`/`if "ci"` blocks; the test is the contract. No other placeholders.

**Type consistency:** `study_content_key(dict)→str|None`, `claim_content_key(study_key, outcome, intervention, comparator)`, `Overlay.from_dict/load/study/claim/rollup/stale_claim_keys`, `apply_to_study→(Study,verdict)`, `apply_to_claim→(Claim,verdict)`, `import_reviews(store,file,slug)→{studies,claims}`, `reviews_path(store,slug)`, `generate_review_html(store,slug)→Path`, `record_review(state,rollup,now)`. Names consistent across tasks 1→8. `content_key` field added in Task 2 and used in 3,5,7.

**Note on field-correction `raw` parsing:** the HTML exports `field_corrections."finding.value".raw` (a free-text string like "2.50 ci 0.49-12.86 — note") for speed of marking. Task 3's overlay applies structured `{value, ci}`. Reconcile during execution: either (a) parse `raw`→{value,ci,note} in `reviews import` before persisting, or (b) have the UI build structured fields. Pick (a) (keep UI dumb); add a small `parse_correction(raw)` in `reviews_io.py` with its own test (value = first number; ci = the two numbers after "ci"; note = text after "—"). This is the one place the plan defers a detail to execution — implement (a) with a test in Task 4.
