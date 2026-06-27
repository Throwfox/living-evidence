# Mismatch Map + Question Clusters (Tier 1 data layer) — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Compute a deterministic pairwise translational-distance map across canonical questions, cluster questions that answer essentially the same question, and per cluster compare the contributing studies' findings — exposed as a `mismatch/map.json` artifact + a `mismatch` CLI command + ledger phase. (Tier 2 dashboard is a separate later plan.)

**Architecture:** New package `tools/mismatch/`. `compute.py` = per-axis hierarchy-graded facet distance (via the vocab broader/narrower graph) + Khoury study-system distance + `build_distance_map`. `cluster.py` = connected-components clustering at a distance threshold + per-cluster finding comparison + agreement summary. CLI `mismatch` runs both, writes the artifact, records a ledger phase.

**Tech Stack:** Python 3, pydantic v2, pytest. Repo `~/workspace/living-evidence`, venv `.venv`. Spec: `docs/specs/2026-06-18-mismatch-map-and-question-clusters.md`. Workflow: solo commits to master.

## Global Constraints

- Deterministic (no LLM). Distances and clusters are pure functions of the stored nodes + vocab.
- Reuse existing interfaces: `CanonicalQuestion` (`question_id`, `key` = `QuestionKey{population,intervention,comparator,outcome,study_system}`, `answered_by`, `status`, `label`), `Claim.finding` (a `Finding` with `effect`/`value`/`ci`/`direction` — confirm exact field names against `schema/models.py` before use), `Claim.study_id`, `Study.study_type`/`title`, `Vocab.load`/`.entries` (each `VocabEntry` has `broader`/`narrower`), `read_node` (`tools/schema/mdio`), ledger `PHASES`/`PhaseState`/`PhaseStatus`/`LineageEvent`/`record_*` (`tools/state/ledger.py`), CLI subparser+dispatch (`tools/schema/cli.py`, mirror the just-added `canonicalize` command).
- Hierarchy graph is undirected and built from BOTH directions: an entry's `broader`/`narrower` AND any entry that references it. BFS capped at depth 2.
- Distance scale: same=0.0, 1 hop=0.25, 2 hops=0.5, unrelated(>2 or no path)=1.0, either uncoded=unknown (excluded from total + flagged).
- `total = mean(available axis distances)` over the 5 axes (skip unknown facet axes; study_system always available). Equal weights.
- Clustering = connected components (single-linkage, transitive) on edges with `total ≤ threshold` (default 0.25, configurable).
- Fail-soft: a question with uncoded facets / a claim with no finding still appears, with flags; never crash.
- New artifact path: `<store>/mismatch/map.json`. New ledger phase `"mismatch"` after `"aggregate"` in `PHASES`.

---

### Task 1: facet-distance + Khoury primitives (`compute.py`)

**Files:**
- Create: `src/living_evidence/tools/mismatch/__init__.py` (empty)
- Create: `src/living_evidence/tools/mismatch/compute.py`
- Test: `tests/test_mismatch_distance.py` (create)

**Interfaces:**
- Consumes: `Vocab`/`VocabEntry` (`tools/normalize/vocab`).
- Produces: `_KHOURY: dict[str,int]`; `_adjacency(vocab) -> dict[str, set[str]]`; `_hops(a, b, adj) -> int | None` (0/1/2 or None; assumes a,b non-None); `facet_distance(a: str|None, b: str|None, adj) -> tuple[float|None, str|None]` returning `(distance, flag)` where distance is `None` when either code is None (flag `"unknown"`); `khoury_tier(study_type: str|None) -> int`; `khoury_distance(t_a: int, t_b: int) -> float`.

- [ ] **Step 1: Write the failing test**

```python
from living_evidence.tools.mismatch.compute import (
    _adjacency, _hops, facet_distance, khoury_tier, khoury_distance, _KHOURY,
)
from living_evidence.tools.normalize.vocab import Vocab


def _vocab(tmp_path):
    (tmp_path / "interventions.json").write_text(
        '[{"code":"glp1-ra","label":"GLP-1 RA","narrower":["tirzepatide","semaglutide"]},'
        '{"code":"tirzepatide","label":"Tirzepatide","broader":["glp1-ra"]},'
        '{"code":"semaglutide","label":"Semaglutide","broader":["glp1-ra"]},'
        '{"code":"metformin","label":"Metformin"}]', encoding="utf-8")
    return Vocab.load("interventions", root=tmp_path)


def test_hops_and_distance(tmp_path):
    adj = _adjacency(_vocab(tmp_path))
    assert _hops("glp1-ra", "glp1-ra", adj) == 0
    assert _hops("tirzepatide", "glp1-ra", adj) == 1          # child->parent
    assert _hops("tirzepatide", "semaglutide", adj) == 2      # siblings via glp1-ra
    assert _hops("tirzepatide", "metformin", adj) is None     # unrelated
    assert facet_distance("glp1-ra", "glp1-ra", adj) == (0.0, None)
    assert facet_distance("tirzepatide", "glp1-ra", adj) == (0.25, None)
    assert facet_distance("tirzepatide", "semaglutide", adj) == (0.5, None)
    assert facet_distance("tirzepatide", "metformin", adj) == (1.0, None)
    d, flag = facet_distance(None, "glp1-ra", adj)
    assert d is None and flag == "unknown"


def test_khoury(tmp_path):
    assert khoury_tier("rct") == 2
    assert khoury_tier("primary") == 3
    assert khoury_tier(None) == 3
    assert khoury_distance(2, 3) == 0.25
    assert khoury_distance(3, 3) == 0.0
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/python -m pytest tests/test_mismatch_distance.py -v`
Expected: FAIL (module not found).

- [ ] **Step 3: Implement the primitives + package init**

Create `src/living_evidence/tools/mismatch/__init__.py` empty.

Create `src/living_evidence/tools/mismatch/compute.py`:

```python
"""Deterministic translational-distance primitives for the mismatch map.

Pure functions: hierarchy-graded facet distance (via the vocab broader/narrower
graph) and Khoury T0-T4 study-system distance. No LLM. The graph is undirected
and built from both directions; BFS is capped at depth 2 (same=0, 1 hop=0.25,
2 hops=0.5, unrelated=1.0, uncoded=unknown).
"""
from __future__ import annotations

from collections import defaultdict, deque

from living_evidence.tools.normalize.vocab import Vocab

# Khoury T0-T4 translational spectrum (RWD-centric v1; a tuning knob).
_KHOURY = {
    "rct": 2, "primary": 3, "case_report": 2,
    "synthesis": 4, "narrative_review": 4, "editorial": 4,
}
_KHOURY_DEFAULT = 3  # unknown/None -> observational default

_HOP_DISTANCE = {0: 0.0, 1: 0.25, 2: 0.5}


def _adjacency(vocab: Vocab) -> dict:
    """Undirected hierarchy graph: code -> set of neighbor codes, from each
    entry's broader/narrower AND any entry that references it."""
    adj: dict[str, set] = defaultdict(set)
    for code, e in vocab.entries.items():
        for nbr in list(e.broader) + list(e.narrower):
            adj[code].add(nbr)
            adj[nbr].add(code)
    return adj


def _hops(a: str, b: str, adj: dict) -> int | None:
    """Shortest undirected path length between a and b, capped at 2; None if a
    and b are not connected within 2 hops. Assumes a, b are non-None codes."""
    if a == b:
        return 0
    seen = {a}
    frontier = deque([(a, 0)])
    while frontier:
        node, d = frontier.popleft()
        if d >= 2:
            continue
        for nbr in adj.get(node, ()):  # adj is a defaultdict; use .get to avoid mutating
            if nbr == b:
                return d + 1
            if nbr not in seen:
                seen.add(nbr)
                frontier.append((nbr, d + 1))
    return None


def facet_distance(a: str | None, b: str | None, adj: dict):
    """Return (distance, flag). distance is None + flag 'unknown' if either code
    is None; else a float in {0.0,0.25,0.5,1.0} and flag None."""
    if not a or not b:
        return None, "unknown"
    h = _hops(a, b, adj)
    return (_HOP_DISTANCE.get(h, 1.0) if h is not None else 1.0), None


def khoury_tier(study_type: str | None) -> int:
    return _KHOURY.get(study_type or "", _KHOURY_DEFAULT)


def khoury_distance(t_a: int, t_b: int) -> float:
    return abs(t_a - t_b) / 4.0
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/python -m pytest tests/test_mismatch_distance.py -v`
Expected: PASS (2 passed).

- [ ] **Step 5: Commit**

```bash
git add src/living_evidence/tools/mismatch/__init__.py src/living_evidence/tools/mismatch/compute.py tests/test_mismatch_distance.py
git commit -m "feat(mismatch): hierarchy-graded facet distance + Khoury primitives"
```

---

### Task 2: `build_distance_map` — pairwise question distances

**Files:**
- Modify: `src/living_evidence/tools/mismatch/compute.py`
- Test: `tests/test_mismatch_map.py` (create)

**Interfaces:**
- Consumes: `read_node` (`tools/schema/mdio`), `CanonicalQuestion`/`Claim`/`Study`, `Vocab.load`, the Task-1 primitives.
- Produces: `build_distance_map(store_dir, vocab_root=None) -> {"pairs": [...]}`. Each pair: `{"q_a","q_b","axes":{population,intervention,comparator,outcome,study_system},"total",flags}`. Helper `_question_khoury(q, claims_by_id, studies_by_id) -> int` (mode of contributing studies' Khoury tiers; ties → lowest).

- [ ] **Step 1: Write the failing test**

```python
import json
from pathlib import Path
from living_evidence.tools.mismatch.compute import build_distance_map
from living_evidence.tools.schema.mdio import write_node
from living_evidence.tools.schema.models import (
    CanonicalQuestion, QuestionKey, StudySystem, Claim, Facet, Study, VenueType,
)


def _store(tmp_path):
    for d in ("studies", "claims", "canonical_question"):
        (tmp_path / d).mkdir()
    vroot = tmp_path / "vocab"; vroot.mkdir()
    (vroot / "interventions.json").write_text(
        '[{"code":"glp1-ra","label":"g","narrower":["tirzepatide"]},'
        '{"code":"tirzepatide","label":"t","broader":["glp1-ra"]}]', encoding="utf-8")
    for d in ("outcomes", "populations", "comparators"):
        (vroot / f"{d}.json").write_text("[]", encoding="utf-8")
    write_node(Study(study_id="s_1", venue_type=VenueType.peer_reviewed_journal,
                     study_type="primary", title="S1"), tmp_path / "studies" / "s_1.json")
    return tmp_path, vroot


def _q(qid, intv):
    return CanonicalQuestion(question_id=qid,
        key=QuestionKey(population="t2d", intervention=intv, comparator="non-user",
                        outcome="MACE", study_system=StudySystem("human")),
        label=qid, status="validated", answered_by=["c_1"])


def test_pairwise_distance(tmp_path):
    store, vroot = _store(tmp_path)
    write_node(Claim(claim_id="c_1", study_id="s_1", frame="PICO",
                     intervention=Facet(label="i"), outcome=Facet(label="o"),
                     population=Facet(label="p")), store / "claims" / "c_1.json")
    write_node(_q("q_a", "glp1-ra"), store / "canonical_question" / "q_a.json")
    write_node(_q("q_b", "tirzepatide"), store / "canonical_question" / "q_b.json")
    res = build_distance_map(store, vocab_root=vroot)
    assert len(res["pairs"]) == 1
    pair = res["pairs"][0]
    assert pair["axes"]["intervention"] == 0.25     # glp1-ra vs tirzepatide, 1 hop
    assert pair["axes"]["population"] == 0.0
    assert pair["axes"]["study_system"] == 0.0      # both 'primary' -> T3
    # total = mean(0,0.25,0,0,0) over 5 axes
    assert abs(pair["total"] - 0.05) < 1e-9
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/python -m pytest tests/test_mismatch_map.py -v`
Expected: FAIL (`build_distance_map` not defined).

- [ ] **Step 3: Implement `build_distance_map`**

Add to `compute.py` (imports at top: `from itertools import combinations`, `from pathlib import Path`, `from living_evidence.tools.schema.mdio import read_node`):

```python
_FACET_DIM = {"population": "populations", "intervention": "interventions",
              "comparator": "comparators", "outcome": "outcomes"}


def _question_khoury(q, claims_by_id, studies_by_id) -> int:
    tiers = []
    for cid in q.answered_by:
        c = claims_by_id.get(cid)
        if c is None:
            continue
        s = studies_by_id.get(c.study_id)
        tiers.append(khoury_tier(s.study_type if s else None))
    if not tiers:
        return _KHOURY_DEFAULT
    # mode; ties -> lowest tier
    counts = {}
    for t in tiers:
        counts[t] = counts.get(t, 0) + 1
    best = max(counts.values())
    return min(t for t, n in counts.items() if n == best)


def build_distance_map(store_dir, vocab_root=None) -> dict:
    store = Path(store_dir)
    questions = [read_node(p) for p in sorted((store / "canonical_question").glob("q_*.json"))]
    claims_by_id = {c.claim_id: c for c in
                    (read_node(p) for p in (store / "claims").glob("c_*.json"))}
    studies_by_id = {s.study_id: s for s in
                     (read_node(p) for p in (store / "studies").glob("s_*.json"))}
    adj = {dim: _adjacency(Vocab.load(vdim, root=vocab_root))
           for dim, vdim in _FACET_DIM.items()}
    khoury = {q.question_id: _question_khoury(q, claims_by_id, studies_by_id) for q in questions}

    pairs = []
    for qa, qb in combinations(questions, 2):
        axes = {}
        flags = []
        avail = []
        for facet, dim in _FACET_DIM.items():
            ca = getattr(qa.key, facet)
            cb = getattr(qb.key, facet)
            d, flag = facet_distance(ca, cb, adj[dim])
            if flag == "unknown":
                axes[facet] = None
                flags.append(f"{facet}: uncoded")
            else:
                axes[facet] = d
                avail.append(d)
        ss = khoury_distance(khoury[qa.question_id], khoury[qb.question_id])
        axes["study_system"] = ss
        avail.append(ss)
        if ss > 0:
            flags.append("cross study-system")
        total = round(sum(avail) / len(avail), 6) if avail else None
        pairs.append({"q_a": qa.question_id, "q_b": qb.question_id,
                      "axes": axes, "total": total, "flags": flags})
    return {"pairs": pairs}
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/python -m pytest tests/test_mismatch_map.py -v`
Expected: PASS (1 passed).

- [ ] **Step 5: Commit**

```bash
git add src/living_evidence/tools/mismatch/compute.py tests/test_mismatch_map.py
git commit -m "feat(mismatch): build_distance_map (pairwise question distances + Khoury)"
```

---

### Task 3: `build_clusters` — connected components

**Files:**
- Create: `src/living_evidence/tools/mismatch/cluster.py`
- Test: `tests/test_mismatch_cluster.py` (create)

**Interfaces:**
- Consumes: `build_distance_map` (Task 2), `read_node`, `CanonicalQuestion`.
- Produces: `build_clusters(store_dir, threshold=0.25, vocab_root=None) -> {"clusters":[...], "threshold":float}`. Each cluster (before Task 4's comparison enrichment): `{"cluster_id": int, "question_ids": [sorted], "size": int}`. Singletons included. Helper `_components(question_ids, edges) -> list[list[str]]`.

- [ ] **Step 1: Write the failing test**

```python
from pathlib import Path
from living_evidence.tools.mismatch.cluster import build_clusters, _components


def test_components_transitive():
    qs = ["a", "b", "c", "d"]
    edges = [("a", "b"), ("b", "c")]   # a-b-c linked; d alone
    comps = _components(qs, edges)
    comps = sorted([sorted(c) for c in comps])
    assert comps == [["a", "b", "c"], ["d"]]


def _setup_two_close(tmp_path):
    # reuse the Task-2 store builder pattern inline
    from living_evidence.tools.schema.mdio import write_node
    from living_evidence.tools.schema.models import (
        CanonicalQuestion, QuestionKey, StudySystem, Claim, Facet, Study, VenueType)
    for d in ("studies", "claims", "canonical_question"):
        (tmp_path / d).mkdir()
    vroot = tmp_path / "vocab"; vroot.mkdir()
    (vroot / "interventions.json").write_text(
        '[{"code":"glp1-ra","label":"g","narrower":["tirzepatide"]},'
        '{"code":"tirzepatide","label":"t","broader":["glp1-ra"]}]', encoding="utf-8")
    for d in ("outcomes", "populations", "comparators"):
        (vroot / f"{d}.json").write_text("[]", encoding="utf-8")
    write_node(Study(study_id="s_1", venue_type=VenueType.peer_reviewed_journal,
                     study_type="primary", title="S1"), tmp_path / "studies" / "s_1.json")
    write_node(Claim(claim_id="c_1", study_id="s_1", frame="PICO",
                     intervention=Facet(label="i"), outcome=Facet(label="o"),
                     population=Facet(label="p")), tmp_path / "claims" / "c_1.json")
    def q(qid, intv):
        return CanonicalQuestion(question_id=qid,
            key=QuestionKey(population="t2d", intervention=intv, comparator="non-user",
                            outcome="MACE", study_system=StudySystem("human")),
            label=qid, status="validated", answered_by=["c_1"])
    write_node(q("q_a", "glp1-ra"), tmp_path / "canonical_question" / "q_a.json")
    write_node(q("q_b", "tirzepatide"), tmp_path / "canonical_question" / "q_b.json")
    return tmp_path, vroot


def test_threshold_merges_close_questions(tmp_path):
    store, vroot = _setup_two_close(tmp_path)
    # total distance between q_a/q_b is 0.05 (only intervention 0.25/5) -> within 0.25
    near = build_clusters(store, threshold=0.25, vocab_root=vroot)
    assert len(near["clusters"]) == 1
    assert sorted(near["clusters"][0]["question_ids"]) == ["q_a", "q_b"]
    # an impossibly tight threshold keeps them separate
    far = build_clusters(store, threshold=0.0, vocab_root=vroot)
    assert len(far["clusters"]) == 2
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/python -m pytest tests/test_mismatch_cluster.py -v`
Expected: FAIL (module not found).

- [ ] **Step 3: Implement `cluster.py`**

```python
"""Cluster canonical questions that answer essentially the same question.

Builds an undirected graph (edge iff pairwise total distance <= threshold) and
returns connected components (single-linkage, transitive). Task 4 enriches each
cluster with a per-cluster finding comparison.
"""
from __future__ import annotations

from collections import defaultdict, deque
from pathlib import Path

from living_evidence.tools.mismatch.compute import build_distance_map
from living_evidence.tools.schema.mdio import read_node


def _components(nodes, edges) -> list:
    adj = defaultdict(set)
    for a, b in edges:
        adj[a].add(b)
        adj[b].add(a)
    seen = set()
    comps = []
    for n in nodes:
        if n in seen:
            continue
        comp = []
        q = deque([n]); seen.add(n)
        while q:
            x = q.popleft(); comp.append(x)
            for nbr in adj[x]:
                if nbr not in seen:
                    seen.add(nbr); q.append(nbr)
        comps.append(comp)
    return comps


def build_clusters(store_dir, threshold: float = 0.25, vocab_root=None) -> dict:
    store = Path(store_dir)
    question_ids = [p.stem for p in sorted((store / "canonical_question").glob("q_*.json"))]
    dmap = build_distance_map(store, vocab_root=vocab_root)
    edges = [(p["q_a"], p["q_b"]) for p in dmap["pairs"]
             if p["total"] is not None and p["total"] <= threshold]
    comps = _components(question_ids, edges)
    clusters = [{"cluster_id": i, "question_ids": sorted(c), "size": len(c)}
                for i, c in enumerate(sorted(comps, key=lambda c: sorted(c)))]
    return {"clusters": clusters, "threshold": threshold}
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/python -m pytest tests/test_mismatch_cluster.py -v`
Expected: PASS (2 passed).

- [ ] **Step 5: Commit**

```bash
git add src/living_evidence/tools/mismatch/cluster.py tests/test_mismatch_cluster.py
git commit -m "feat(mismatch): build_clusters (connected components at distance threshold)"
```

---

### Task 4: per-cluster result comparison + agreement

**Files:**
- Modify: `src/living_evidence/tools/mismatch/cluster.py`
- Test: `tests/test_mismatch_compare.py` (create)

**Interfaces:**
- Consumes: `Claim.finding` (confirm `Finding` field names: `effect`, `value`, `ci`, `direction` — open `schema/models.py` and match exactly; if a field differs, adapt + note), `Study.title`/`study_type`, `read_node`.
- Produces: `build_clusters(...)` clusters each gain `comparison: [rows]` and `agreement: {...}`. Row = `{claim_id, study_id, study_title, question_id, study_type, effect, value, ci, direction, code_status}`. `agreement = {"verdict": "concordant|conflicting|mixed", "n_studies", "n_claims", "directions": {...}}`.

- [ ] **Step 1: Write the failing test**

```python
from pathlib import Path
from living_evidence.tools.mismatch.cluster import build_clusters, _agreement


def test_agreement_logic():
    assert _agreement(["protective", "protective"])["verdict"] == "concordant"
    assert _agreement(["protective", "harmful"])["verdict"] == "conflicting"
    assert _agreement(["protective", None])["verdict"] in ("mixed", "concordant")
    assert _agreement(["none", "none"])["verdict"] == "concordant"
    out = _agreement(["protective", "harmful", "none"])
    assert out["verdict"] == "conflicting"
    assert out["directions"]["protective"] == 1 and out["directions"]["harmful"] == 1


def test_cluster_comparison_rows(tmp_path):
    from living_evidence.tools.schema.mdio import write_node
    from living_evidence.tools.schema.models import (
        CanonicalQuestion, QuestionKey, StudySystem, Claim, Facet, Finding, Study, VenueType)
    for d in ("studies", "claims", "canonical_question"):
        (tmp_path / d).mkdir()
    vroot = tmp_path / "vocab"; vroot.mkdir()
    for d in ("outcomes", "populations", "comparators", "interventions"):
        (vroot / f"{d}.json").write_text("[]", encoding="utf-8")
    write_node(Study(study_id="s_1", venue_type=VenueType.peer_reviewed_journal,
                     study_type="primary", title="Study One"), tmp_path / "studies" / "s_1.json")
    write_node(Claim(claim_id="c_1", study_id="s_1", frame="PICO",
                     intervention=Facet(label="i", code="glp1-ra"),
                     outcome=Facet(label="o", code="MACE"),
                     population=Facet(label="p", code="t2d"),
                     finding=Finding(effect="HR", value=0.85, ci=[0.70, 1.03], direction="protective")),
               tmp_path / "claims" / "c_1.json")
    write_node(CanonicalQuestion(question_id="q_a",
        key=QuestionKey(population="t2d", intervention="glp1-ra", comparator="non-user",
                        outcome="MACE", study_system=StudySystem("human")),
        label="q_a", status="validated", answered_by=["c_1"]),
        tmp_path / "canonical_question" / "q_a.json")
    res = build_clusters(tmp_path, threshold=0.25, vocab_root=vroot)
    cl = res["clusters"][0]
    assert cl["comparison"][0]["study_title"] == "Study One"
    assert cl["comparison"][0]["value"] == 0.85
    assert cl["comparison"][0]["direction"] == "protective"
    assert cl["agreement"]["verdict"] == "concordant"
    assert cl["agreement"]["n_studies"] == 1
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/python -m pytest tests/test_mismatch_compare.py -v`
Expected: FAIL (`_agreement` not defined / clusters lack `comparison`).

- [ ] **Step 3: Implement comparison + agreement**

Confirm the `Finding` field names in `schema/models.py` first. Then add to `cluster.py`:

```python
from living_evidence.tools.schema.models import CanonicalQuestion  # noqa: F401  (read_node returns it)


def _agreement(directions: list) -> dict:
    counts = {"protective": 0, "harmful": 0, "none": 0, "unknown": 0}
    for d in directions:
        if d in ("protective", "harmful", "none"):
            counts[d] += 1
        else:
            counts["unknown"] += 1
    nonnull = [d for d in directions if d in ("protective", "harmful", "none")]
    if counts["protective"] and counts["harmful"]:
        verdict = "conflicting"
    elif len(set(nonnull)) <= 1 and counts["unknown"] == 0:
        verdict = "concordant"
    else:
        verdict = "mixed"
    return {"verdict": verdict, "directions": counts}
```

In `build_clusters`, after computing `clusters`, enrich each with comparison + agreement (load questions/claims/studies once):

```python
    questions_by_id = {q.question_id: q for q in
                       (read_node(p) for p in (store / "canonical_question").glob("q_*.json"))}
    claims_by_id = {c.claim_id: c for c in
                    (read_node(p) for p in (store / "claims").glob("c_*.json"))}
    studies_by_id = {s.study_id: s for s in
                     (read_node(p) for p in (store / "studies").glob("s_*.json"))}
    for cl in clusters:
        rows = []
        seen_studies = set()
        for qid in cl["question_ids"]:
            q = questions_by_id.get(qid)
            if q is None:
                continue
            for cid in q.answered_by:
                c = claims_by_id.get(cid)
                if c is None:
                    continue
                s = studies_by_id.get(c.study_id)
                seen_studies.add(c.study_id)
                f = c.finding
                rows.append({
                    "claim_id": c.claim_id, "study_id": c.study_id,
                    "study_title": s.title if s else None,
                    "question_id": qid, "study_type": s.study_type if s else None,
                    "effect": f.effect if f else None,
                    "value": f.value if f else None,
                    "ci": list(f.ci) if (f and f.ci) else None,
                    "direction": f.direction if f else None,
                    "code_status": c.code_status})
        agg = _agreement([r["direction"] for r in rows])
        agg["n_studies"] = len(seen_studies)
        agg["n_claims"] = len(rows)
        cl["comparison"] = rows
        cl["agreement"] = agg
```

> If `Finding` uses different attribute names (e.g. `point_estimate` instead of `value`), match the real names and note the mapping in your report. Keep the OUTPUT row keys exactly `effect/value/ci/direction` (the dashboard contract).

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/python -m pytest tests/test_mismatch_compare.py -v`
Expected: PASS (2 passed).

- [ ] **Step 5: Commit**

```bash
git add src/living_evidence/tools/mismatch/cluster.py tests/test_mismatch_compare.py
git commit -m "feat(mismatch): per-cluster finding comparison + agreement verdict"
```

---

### Task 5: CLI `mismatch` + ledger phase + artifact

**Files:**
- Modify: `src/living_evidence/tools/state/ledger.py`
- Modify: `src/living_evidence/tools/schema/cli.py`
- Test: `tests/test_ledger_mismatch.py` (create)

**Interfaces:**
- Consumes: `build_clusters` (Task 3/4), `build_distance_map` (Task 2).
- Produces: `record_mismatch(state, result, now)`; `"mismatch"` appended to `PHASES`; CLI `mismatch --store [--threshold]` that writes `<store>/mismatch/map.json` (`{pairs, clusters, threshold}`) and prints `{pairs, clusters, conflicting_clusters}`.

- [ ] **Step 1: Write the failing test**

```python
from living_evidence.tools.state.ledger import new_state, record_mismatch, PHASES

NOW = "2026-06-18T00:00:00+00:00"


def test_mismatch_phase_recorded():
    assert "mismatch" in PHASES
    s = new_state("store", now=NOW)
    record_mismatch(s, {"pairs": 6, "clusters": 3, "conflicting_clusters": 1}, now=NOW)
    assert s.phases["mismatch"].counts["clusters"] == 3
    assert any(e.kind == "mismatch" for e in s.lineage)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/python -m pytest tests/test_ledger_mismatch.py -v`
Expected: FAIL (`record_mismatch` / `"mismatch"` not in PHASES).

- [ ] **Step 3: Implement ledger phase + CLI command**

In `ledger.py`: append `"mismatch"` to the `PHASES` tuple (after `"aggregate"`). Add (mirror `record_aggregate`):

```python
def record_mismatch(state: ProjectState, result: dict, now: str) -> None:
    """Map a mismatch-map build result onto the mismatch phase."""
    state.phases["mismatch"] = PhaseState(
        status=PhaseStatus.done,
        counts={k: int(result.get(k, 0)) for k in ("pairs", "clusters", "conflicting_clusters")},
        last_run=now)
    state.lineage.append(LineageEvent(date=now, kind="mismatch", detail=json.dumps(result)))
    state.updated = now
```

In `cli.py`, add the subparser (after `canonicalize`):

```python
    p_mm = sub.add_parser("mismatch", help="compute question distance map + same-question clusters")
    p_mm.add_argument("--store", required=True)
    p_mm.add_argument("--threshold", type=float, default=0.25)
```

And the dispatch (mirror the `canonicalize` dispatch — match the real `state_path`/`load_state`/`save_state`/`_now` names):

```python
    if args.command == "mismatch":
        import json as _json
        from living_evidence.tools.mismatch.compute import build_distance_map
        from living_evidence.tools.mismatch.cluster import build_clusters
        from living_evidence.tools.state.io import state_path, load_state, save_state
        from living_evidence.tools.state.ledger import record_mismatch
        dmap = build_distance_map(args.store)
        clus = build_clusters(args.store, threshold=args.threshold)
        out = {"pairs": dmap["pairs"], "clusters": clus["clusters"], "threshold": clus["threshold"]}
        mm_dir = Path(args.store) / "mismatch"; mm_dir.mkdir(parents=True, exist_ok=True)
        (mm_dir / "map.json").write_text(_json.dumps(out, indent=2, ensure_ascii=False) + "\n",
                                         encoding="utf-8")
        conflicting = sum(1 for c in clus["clusters"]
                          if c.get("agreement", {}).get("verdict") == "conflicting")
        result = {"pairs": len(dmap["pairs"]), "clusters": len(clus["clusters"]),
                  "conflicting_clusters": conflicting}
        if state_path(args.store).exists():
            state = load_state(args.store)
            record_mismatch(state, result, now=_now())
            save_state(state, args.store)
        print(json.dumps(result))
        return 0
```

> Confirm `json` is already imported at module scope in cli.py (the dispatch uses `json.dumps`); the local `import json as _json` avoids any shadowing — adjust to the file's convention if it already has a module-level `json`.

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/python -m pytest tests/test_ledger_mismatch.py -v`
Expected: PASS. Also `.venv/bin/python -m living_evidence.tools.schema.cli mismatch --help` prints usage.

- [ ] **Step 5: Commit**

```bash
git add src/living_evidence/tools/state/ledger.py src/living_evidence/tools/schema/cli.py tests/test_ledger_mismatch.py
git commit -m "feat(mismatch): mismatch CLI + ledger phase + map.json artifact"
```

---

### Task 6: fail-soft + full-suite gate

**Files:**
- Test: `tests/test_mismatch_failsoft.py` (create)

- [ ] **Step 1: Write the fail-soft test**

A question with uncoded facets and a claim with no finding must still appear, with flags, and not crash.

```python
from pathlib import Path
from living_evidence.tools.mismatch.compute import build_distance_map
from living_evidence.tools.mismatch.cluster import build_clusters
from living_evidence.tools.schema.mdio import write_node
from living_evidence.tools.schema.models import (
    CanonicalQuestion, QuestionKey, StudySystem, Claim, Facet, Study, VenueType)


def _bare(tmp_path):
    for d in ("studies", "claims", "canonical_question"):
        (tmp_path / d).mkdir()
    vroot = tmp_path / "vocab"; vroot.mkdir()
    for d in ("outcomes", "populations", "comparators", "interventions"):
        (vroot / f"{d}.json").write_text("[]", encoding="utf-8")
    write_node(Study(study_id="s_1", venue_type=VenueType.peer_reviewed_journal,
                     study_type="primary", title="S"), tmp_path / "studies" / "s_1.json")
    write_node(Claim(claim_id="c_1", study_id="s_1", frame="PICO",
                     intervention=Facet(label="i"), outcome=Facet(label="o"),
                     population=Facet(label="p")), tmp_path / "claims" / "c_1.json")
    return tmp_path, vroot


def test_uncoded_questions_flag_not_crash(tmp_path):
    store, vroot = _bare(tmp_path)
    for qid in ("q_a", "q_b"):
        write_node(CanonicalQuestion(question_id=qid,
            key=QuestionKey(population=None, intervention=None, comparator=None,
                            outcome=None, study_system=StudySystem("human")),
            label=qid, status="provisional", answered_by=["c_1"]),
            store / "canonical_question" / f"{qid}.json")
    dmap = build_distance_map(store, vocab_root=vroot)
    pair = dmap["pairs"][0]
    assert pair["axes"]["population"] is None
    assert any("uncoded" in f for f in pair["flags"])
    # study_system axis still present, total computed from it alone
    assert pair["axes"]["study_system"] == 0.0
    clus = build_clusters(store, threshold=0.25, vocab_root=vroot)
    cl = clus["clusters"][0]
    assert cl["comparison"][0]["value"] is None          # no finding -> null, no crash
    assert cl["agreement"]["verdict"] in ("concordant", "mixed", "conflicting")
```

- [ ] **Step 2: Run it**

Run: `.venv/bin/python -m pytest tests/test_mismatch_failsoft.py -v`
Expected: PASS. If it crashes on None codes / missing finding, fix the producer (compute/cluster) to guard, not the test.

- [ ] **Step 3: Run the FULL suite**

Run: `.venv/bin/python -m pytest -q`
Expected: PASS — prior tests + the new mismatch tests, zero failures.

- [ ] **Step 4: Commit**

```bash
git add tests/test_mismatch_failsoft.py
git commit -m "test(mismatch): fail-soft on uncoded questions + missing findings"
```

---

## Self-Review

**1. Spec coverage:**
- §1.1 pairwise distance map (hierarchy-graded axes + Khoury + total + flags) → Tasks 1-2. ✓
- §1.2 clustering (connected components at threshold) → Task 3. ✓
- §1.3 result comparison + agreement → Task 4. ✓
- §1.4 CLI + ledger phase + map.json artifact → Task 5. ✓
- §1.5 schema touch-points (reuse only, no required change) → respected (no schema task). ✓
- Fail-soft → Task 6. ✓
- Tier 2 dashboard → out of scope (separate plan). ✓

**2. Placeholder scan:** Task 4/5 carry "confirm the real Finding field names / state-io names" notes — necessary (environment-specific symbol names) with the OUTPUT contract fully fixed (row keys, artifact shape). Acceptable per prior plans.

**3. Type consistency:** `facet_distance -> (float|None, flag)`, `_hops -> int|None`, `build_distance_map -> {"pairs":[...]}`, `build_clusters -> {"clusters":[...], "threshold"}` with each cluster gaining `comparison`/`agreement` in Task 4, `record_mismatch`, `"mismatch"` in PHASES — consistent across tasks. The `_FACET_DIM` map matches the canonical-coding `_FACET_DIMENSION`.

## Execution Handoff

Offer Subagent-Driven (recommended) vs Inline.
