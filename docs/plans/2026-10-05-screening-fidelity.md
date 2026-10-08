# Screening Fidelity Implementation Plan

> **For Claude:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Make the FIND screening code match the published methods text: reviewers are shown and re-assess the design-exclusion policy, and three fidelity gaps are closed (one-reviewer failure discards the other's answer, a rejected record loses its judge output, review flags are dropped for queued studies).

**Architecture:** All changes sit on the existing seams. The *tools* layer owns policy and persistence (`find/relevance.py`, `pipeline/find_digest.py`, `pipeline/rescreen.py`, `sources/design.py`); the *agent* layer (`dual_reviewer_judge.py`, `openrouter_judge.py`) only gains prompt text and a partial-failure/consensus rule. `Relevance` gains one backward-compatible field (`flags`) so the judge can hand review reasons to the pipeline without the pipeline parsing free text.

**Tech Stack:** Python 3.11, pydantic v2, pytest (offline; injected `post` / `FakeGate` / `FakeJudge`).

**Gaps being closed (from the audit):**

| # | Gap | Fixed in |
|---|-----|----------|
| G1 | Reviewers never see the design-exclusion policy; their class is ignored whenever PubMed already classified the study | Tasks 2, 3, 4, 6 |
| G2 | One reviewer `JudgeUnreachable` discards the other reviewer's verdict | Task 5 |
| G3 | Class-based rejection overwrites `Relevance` (judge reason/confidence lost) | Tasks 1, 6, 7 |
| G4 | `_review_flags` runs only for accepted studies; queued studies lose low-confidence / tiebreak / unjudged flags | Task 6 |

## Design decisions (read before starting)

- **D1 – Reviewer class needs consensus to exclude.** A deterministic PubMed class is not overridden by one LLM. A record is rejected on reviewer-assessed class only when *both* reviewers return the same class (or the tiebreaker decided). If they differ, class/design is left unresolved and a review flag is raised. *Trade-off:* for studies PubMed did not classify, a 2-vs-1 style split now yields "class unresolved" instead of silently adopting reviewer A's class (existing behavior). That is intended and matches "unresolved study design → retained and marked for review".
- **D2 – A single surviving reviewer never rejects.** Survivor `relevant=True` → kept as `True`; survivor `relevant=False` → `relevant=None` (unsure, fail-open keep). The survivor's class is *not* used for exclusion (no consensus possible). Both outcomes carry a review flag. The survivor's verdict stays readable in `reason`.
- **D3 – Reviewers are told the policy, but still decide only topical relevance.** The pipeline (not the model) performs the rejection, so "excluded" stays deterministic and auditable. The prompt asks the reviewer to classify by the study's actual design, *not* by whether it is excluded (avoids bias).
- **D4 – `flagged` counter unchanged** (accepted + flagged). No new result key; flags are visible per study via `needs_review` / `review_reasons`.
- **Not doing (YAGNI):** tiebreaker as substitute for a failed reviewer; retry/backoff on reviewer calls; a separate `design_exclusions` config source (reuse `excluded_tiers` that `find`/`refresh` already resolve).

## Prerequisites

- The working tree currently has unrelated uncommitted `skills/literature-search` changes on `lit-search-embase-wos`. Do **not** stage them. Work on a new branch/worktree from `main`: `git switch -c screening-fidelity main` (or use `superpowers:using-git-worktrees`). Every commit below uses explicit `git add <paths>`.
- Append the trailer `Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>` to each commit message.
- Baseline: `pytest -q` — record the pass count before starting.

---

### Task 1: `Relevance.flags` + `mark_excluded` helper (fixes G3 core)

**Files:**
- Modify: `src/living_evidence/tools/schema/models.py:158-164`
- Modify: `src/living_evidence/tools/find/relevance.py` (add helper at end)
- Test: `tests/test_relevance_model.py`

**Step 1: Write the failing tests** (append to `tests/test_relevance_model.py`)

```python
from living_evidence.tools.find.relevance import mark_excluded
from living_evidence.tools.schema.models import Relevance


def test_relevance_flags_default_empty_and_roundtrips():
    assert Relevance().flags == []
    r = Relevance(relevant=True, flags=["single reviewer (reviewer B unreachable)"])
    assert Relevance.model_validate(r.model_dump()).flags == r.flags


def test_mark_excluded_without_prior_keeps_legacy_reason_exactly():
    r = mark_excluded(None, "preclinical_human", "scope")
    assert r.relevant is False
    assert r.reason == "excluded by study class: preclinical_human"
    assert r.judged_against == "scope"


def test_mark_excluded_preserves_judge_output():
    prior = Relevance(relevant=True, confidence=0.9, reason="on topic",
                      judged_against="s", study_class="synthesis",
                      flags=["x"])
    r = mark_excluded(prior, "synthesis", "fallback", via="reviewer-assessed")
    assert r.relevant is False
    assert r.confidence == 0.9
    assert r.study_class == "synthesis" and r.flags == ["x"]
    assert r.judged_against == "s"                      # prior label wins
    assert r.reason.startswith("excluded by study class: synthesis (reviewer-assessed)")
    assert "relevant" in r.reason and "on topic" in r.reason and "0.9" in r.reason


def test_mark_excluded_empty_prior_is_treated_as_no_prior():
    r = mark_excluded(Relevance(), "non_research", "s")
    assert r.reason == "excluded by study class: non_research"
```

**Step 2: Run to verify failure**

Run: `pytest tests/test_relevance_model.py -v`
Expected: FAIL — `ImportError: cannot import name 'mark_excluded'`.

**Step 3: Implement**

`models.py` — add to `Relevance` (confirm `Field` is already imported at the top of the file; add it to the pydantic import if not):

```python
    flags: list[str] = Field(default_factory=list)  # review reasons raised by the judge (single reviewer, class disagreement)
```

`find/relevance.py` — append:

```python
def mark_excluded(prior: Relevance | None, matched: str, scope_label: str,
                  via: str | None = None) -> Relevance:
    """Relevance for a design-class rejection that KEEPS whatever the judge said.

    Without a prior verdict the reason is exactly the legacy
    ``excluded by study class: <matched>`` (tests/consumers match on it). With a
    prior verdict, its relevance/confidence/reason are appended to the reason and
    its confidence, class, design and flags are preserved, so the audit trail
    survives the rejection.
    """
    reason = f"excluded by study class: {matched}"
    if via:
        reason += f" ({via})"
    if prior is None or (prior.relevant is None and not prior.reason):
        return Relevance(relevant=False, reason=reason, judged_against=scope_label)
    word = {True: "relevant", False: "irrelevant", None: "unjudged"}[prior.relevant]
    reason += f" | judge: {word}"
    if prior.confidence is not None:
        reason += f" ({prior.confidence})"
    if prior.reason:
        reason += f": {prior.reason}"
    return prior.model_copy(update={
        "relevant": False,
        "reason": reason,
        "judged_against": prior.judged_against or scope_label,
    })
```

**Step 4: Run to verify pass**

Run: `pytest tests/test_relevance_model.py -v` → PASS.

**Step 5: Commit**

```bash
git add src/living_evidence/tools/schema/models.py src/living_evidence/tools/find/relevance.py tests/test_relevance_model.py
git commit -m "feat(find): Relevance.flags and mark_excluded preserving judge output"
```

---

### Task 2: Design-exclusion policy in the screening protocol and reviewer prompt (G1, D3)

**Files:**
- Modify: `src/living_evidence/tools/find/relevance.py:19-77` (`ScreeningProtocol`)
- Modify: `src/living_evidence/agent/openrouter_judge.py:20-34` (`_SYSTEM`)
- Test: `tests/test_relevance_judge.py` (render) and `tests/test_openrouter_judge.py` (prompt)

**Step 1: Write the failing tests**

`tests/test_relevance_judge.py` (append):

```python
from living_evidence.tools.find.relevance import ScreeningProtocol


def test_render_includes_design_exclusion_policy_sorted():
    p = ScreeningProtocol(research_question="RQ",
                          design_exclusions=["synthesis", "interventional"])
    out = p.render()
    assert "Design-exclusion policy" in out
    assert out.index("- interventional") < out.index("- synthesis")


def test_render_omits_policy_block_when_empty():
    assert "Design-exclusion policy" not in ScreeningProtocol(research_question="RQ").render()
```

`tests/test_openrouter_judge.py` (append):

```python
def test_prompt_carries_design_exclusion_policy_and_classification_rule():
    from living_evidence.tools.find.relevance import ScreeningProtocol
    captured = {}

    def fake_post(url, headers, body):
        captured["body"] = json.loads(body)
        return _completion('{"relevant": true, "confidence": 0.9, "reason": "ok"}')

    proto = ScreeningProtocol(research_question="RQ", design_exclusions=["synthesis"])
    OpenRouterRelevanceJudge("k", "m", post=fake_post).judge("q", proto, "t", "a")
    system = captured["body"]["messages"][0]["content"]
    user = captured["body"]["messages"][1]["content"]
    assert "Design-exclusion policy" in user and "- synthesis" in user
    assert "design-exclusion policy" in system.lower()
    assert "not by whether" in system          # D3: classify by actual design
```

**Step 2:** Run both files. Expected: FAIL (`design_exclusions` unknown field / missing text).

**Step 3: Implement**

`ScreeningProtocol` — add field and render block (after the exclusion-criteria block, before scope summary):

```python
    design_exclusions: list[str] = Field(default_factory=list)
```
```python
        if self.design_exclusions:
            parts.append(
                "Design-exclusion policy (study classes/designs screened out by the "
                "pipeline after your classification):\n"
                + "\n".join(f"- {d}" for d in sorted(self.design_exclusions))
            )
```

`_SYSTEM` — replace the sentence `"Also classify the study design. "` with:

```python
    "Also classify the study design, and reassess it against the protocol's "
    "design-exclusion policy when one is given: assign study_class/study_design "
    "by the study's actual design, not by whether that design is excluded "
    "(the pipeline applies the exclusion; do not set relevant=false merely "
    "because of design). "
```

**Step 4:** Run both test files → PASS. Also `pytest tests/test_relevance_studytype.py tests/test_dual_reviewer_judge.py -q` (prompt change must not break them).

**Step 5: Commit**

```bash
git add src/living_evidence/tools/find/relevance.py src/living_evidence/agent/openrouter_judge.py tests/test_relevance_judge.py tests/test_openrouter_judge.py
git commit -m "feat(judge): show reviewers the design-exclusion policy"
```

---

### Task 3: `run_find_digest` injects the active exclusions into the protocol (G1)

One chokepoint covers `find` (cli.py:487), `refresh` (cli.py:791) and the webapp (`routes/stages.py:148`) — none of them need editing.

**Files:**
- Modify: `src/living_evidence/tools/pipeline/find_digest.py` (top of `run_find_digest`)
- Test: `tests/test_find_digest_rwd.py`

**Step 1: Write the failing test** (append)

```python
def test_judge_receives_active_design_exclusions(tmp_path):
    from living_evidence.tools.find.relevance import ScreeningProtocol
    from living_evidence.tools.schema.models import Relevance
    seen = []

    class Spy:
        def judge(self, query, scope, title, abstract):
            seen.append(scope)
            return Relevance(relevant=True, confidence=1.0, reason="x", judged_against="s")

    rec = SourceRecord(source="pubmed", venue_type="peer-reviewed-journal", pmid="1",
                       doi="10.1/a", title="Some cohort study", year=2026,
                       abstract="a", pub_types=["Journal Article"])
    gate = FakeGate({"pmid:1": {"status": "verified", "title": "Some cohort study", "year": 2026}})
    for scope in ("plain scope", None,
                  ScreeningProtocol(research_question="RQ", scope_string="sc")):
        seen.clear()
        run_find_digest([rec], [], gate=gate, store_dir=tmp_path, judge=Spy(),
                        query="the query", scope=scope, excluded_tiers={"synthesis", "interventional"})
        assert isinstance(seen[0], ScreeningProtocol)
        assert seen[0].design_exclusions == ["interventional", "synthesis"]
    # label (judged_against) is unchanged by the injection
    assert seen[0].label == "sc"


def test_no_exclusions_leaves_scope_untouched(tmp_path):
    seen = []

    class Spy:
        def judge(self, query, scope, title, abstract):
            seen.append(scope)
            from living_evidence.tools.schema.models import Relevance
            return Relevance(relevant=True, confidence=1.0, reason="x", judged_against="s")

    rec = SourceRecord(source="pubmed", venue_type="peer-reviewed-journal", pmid="2",
                       doi="10.1/b", title="Other cohort study", year=2026,
                       abstract="a", pub_types=["Journal Article"])
    run_find_digest([rec], [], gate=FakeGate({}), store_dir=tmp_path, judge=Spy(),
                    query="q", scope="plain", excluded_tiers=set())
    assert seen[0] == "plain"
```

**Step 2:** `pytest tests/test_find_digest_rwd.py -v` → FAIL (scope passed through unchanged).

**Step 3: Implement** — in `run_find_digest`, directly after `excluded = ...`:

```python
    # Tell the reviewers which designs the pipeline will screen out, so they
    # re-assess design against the live policy (the pipeline still does the
    # rejection). With no scope at all, the query itself becomes the scope
    # summary — identical to the old fallback label.
    if judge is not None and excluded:
        proto = coerce_protocol(scope) or ScreeningProtocol(scope_string=query)
        scope = proto.model_copy(update={"design_exclusions": sorted(excluded)})
```

(`scope_label` is computed *before* this line from the original `scope`, so `judged_against` is unchanged. Keep the line order.)

**Step 4:** Run the file → PASS; then `pytest tests/test_find_digest*.py tests/test_p1_6_exit.py tests/test_p1_7_exit.py -q`. If any existing test asserted the raw `scope` object the judge received, update it to compare `coerce_protocol(scope).label`.

**Step 5: Commit**

```bash
git add src/living_evidence/tools/pipeline/find_digest.py tests/test_find_digest_rwd.py
git commit -m "feat(find): pass active design exclusions to the relevance judge"
```

---

### Task 4: Reviewer class consensus in the dual judge (G1, D1)

**Files:**
- Modify: `src/living_evidence/agent/dual_reviewer_judge.py:41-49` (the agreement branch)
- Test: `tests/test_dual_reviewer_judge.py`

**Step 1: Tests.** Replace `test_agreement_forwards_study_class_from_adopted_reviewer` (it asserts the old A-wins behavior) with:

```python
def test_agreement_with_class_consensus_forwards_class():
    post = _router({
        A: (True, 0.9, "a-yes", "observational", "cohort"),
        B: (True, 0.8, "b-yes", "observational", "cohort"),
    })
    v = _judge(post).judge("q", "scope", "title", "abs")
    assert (v.study_class, v.study_design, v.flags) == ("observational", "cohort", [])


def test_class_disagreement_leaves_class_unresolved_and_flags():
    post = _router({
        A: (True, 0.9, "a-yes", "preclinical_human", "cohort"),
        B: (True, 0.8, "b-yes", "observational", "case_control"),
    })
    v = _judge(post).judge("q", "scope", "title", "abs")
    assert v.relevant is True
    assert v.study_class is None and v.study_design is None
    assert any("study class" in f for f in v.flags)


def test_one_reviewer_abstaining_on_class_defers_to_the_other():
    post = _router({A: (True, 0.9, "a", None, None), B: (True, 0.9, "b", "synthesis", "meta_analysis")})
    v = _judge(post).judge("q", "scope", "t", "a")
    assert v.study_class == "synthesis" and v.study_design == "meta_analysis" and v.flags == []


def test_same_class_different_design_flags_design_only():
    post = _router({A: (True, 0.9, "a", "synthesis", "narrative_review"),
                    B: (True, 0.9, "b", "synthesis", "systematic_review")})
    v = _judge(post).judge("q", "scope", "t", "a")
    assert v.study_class == "synthesis" and v.study_design is None
    assert any("study design" in f for f in v.flags)
```

**Step 2:** `pytest tests/test_dual_reviewer_judge.py -v` → FAIL on the new tests.

**Step 3: Implement.** Add above the class:

```python
def _consensus_class(va: Relevance, vb: Relevance) -> tuple[str | None, str | None, list[str]]:
    """Class/design both reviewers agree on. A reviewer that returned none
    abstains (the other's value stands). A real disagreement leaves the field
    unresolved and raises a review flag instead of letting one model decide."""
    flags: list[str] = []
    ca, cb = va.study_class, vb.study_class
    if ca and cb and ca != cb:
        flags.append(f"reviewers disagree on study class ({ca} vs {cb})")
        return None, None, flags
    cls = ca or cb
    da, db = va.study_design, vb.study_design
    if da and db and da != db:
        flags.append(f"reviewers disagree on study design ({da} vs {db})")
        return cls, None, flags
    return cls, da or db, flags
```

Agreement branch becomes:

```python
        if va.relevant == vb.relevant:
            cls, design, flags = _consensus_class(va, vb)
            return Relevance(
                relevant=va.relevant,
                confidence=_avg_confidence(va.confidence, vb.confidence),
                reason=f"A({va.confidence}): {va.reason} | B({vb.confidence}): {vb.reason}",
                judged_against=target,
                study_class=cls, study_design=design, flags=flags,
            )
```

The tiebreak branch is unchanged (the tiebreaker's class stands). Update the module docstring to mention consensus.

**Step 4:** Run the file → PASS. Then `pytest tests/test_find_digest_ontology.py tests/test_relevance_studytype.py -q`.

**Step 5: Commit**

```bash
git add src/living_evidence/agent/dual_reviewer_judge.py tests/test_dual_reviewer_judge.py
git commit -m "feat(judge): require reviewer consensus for class/design"
```

---

### Task 5: One reviewer failing no longer discards the other's answer (G2, D2)

**Files:**
- Modify: `src/living_evidence/agent/dual_reviewer_judge.py` (`judge`, new `_single`)
- Test: `tests/test_dual_reviewer_judge.py`

**Step 1: Tests.** Replace `test_reviewer_unreachable_propagates` with:

```python
def _router_failing(failing_model, verdicts):
    ok = _router(verdicts)

    def post(url, headers, body):
        if json.loads(body)["model"] == failing_model:
            raise OSError("down")
        return ok(url, headers, body)
    return post


def test_one_reviewer_down_survivor_relevant_is_kept_and_flagged():
    post = _router_failing(B, {A: (True, 0.9, "a-yes", "observational", "cohort")})
    v = _judge(post).judge("q", "scope", "t", "a")
    assert v.relevant is True and v.confidence == 0.9
    assert "a-yes" in v.reason and "reviewer B unreachable" in v.reason
    assert any("single reviewer" in f and "B" in f for f in v.flags)
    assert v.study_class is None          # no consensus possible (D2)


def test_one_reviewer_down_survivor_irrelevant_becomes_unsure_not_reject():
    post = _router_failing(A, {B: (False, 0.95, "b-no")})
    v = _judge(post).judge("q", "scope", "t", "a")
    assert v.relevant is None             # fail-open: one reviewer never rejects
    assert "b-no" in v.reason and "verdict=False" in v.reason
    assert any("reviewer A" in f for f in v.flags)


def test_one_reviewer_down_does_not_call_tiebreaker():
    calls = []
    inner = _router_failing(B, {A: (True, 0.9, "a")})

    def post(url, headers, body):
        calls.append(json.loads(body)["model"])
        return inner(url, headers, body)
    _judge(post).judge("q", "scope", "t", "a")
    assert TB not in calls


def test_both_reviewers_down_still_raises():
    def post(url, headers, body):
        raise OSError("down")
    with pytest.raises(JudgeUnreachable):
        _judge(post).judge("q", "scope", "t", "a")
```

**Step 2:** Run → FAIL (first three raise `JudgeUnreachable`).

**Step 3: Implement.** In `judge()`, replace the two direct calls with:

```python
        va, ea = self._try(self._a, query, scope, title, abstract)
        vb, eb = self._try(self._b, query, scope, title, abstract)
        if va is None and vb is None:
            raise JudgeUnreachable(f"both reviewers unreachable: A: {ea}; B: {eb}")
        if va is None or vb is None:
            survivor, missing, err = (vb, "A", ea) if va is None else (va, "B", eb)
            return self._single(survivor, missing, err, target)
```

Add to the class:

```python
    @staticmethod
    def _try(judge, query, scope, title, abstract):
        try:
            return judge.judge(query, scope, title, abstract), None
        except JudgeUnreachable as exc:
            return None, str(exc)

    @staticmethod
    def _single(v: Relevance, missing: str, err: str | None, target: str) -> Relevance:
        """Only one reviewer answered. Keep their verdict readable but never let
        it reject on its own: relevant stays True, a False becomes None (unsure).
        Class/design are withheld — exclusion requires reviewer consensus (D1)."""
        return Relevance(
            relevant=True if v.relevant else None,
            confidence=v.confidence,
            reason=(f"SINGLE-REVIEWER({v.confidence}): {v.reason} "
                    f"[reviewer {missing} unreachable: {err}; verdict={v.relevant}; "
                    f"class={v.study_class}/{v.study_design}]"),
            judged_against=target,
            flags=[f"single reviewer (reviewer {missing} unreachable)"],
        )
```

Import `JudgeUnreachable` from `living_evidence.tools.find.relevance`. Update the class docstring (it currently says any reviewer `JudgeUnreachable` propagates).

**Step 4:** Run → PASS. Then `pytest tests/test_p1_7_exit.py -q`.

**Step 5: Commit**

```bash
git add src/living_evidence/agent/dual_reviewer_judge.py tests/test_dual_reviewer_judge.py
git commit -m "fix(judge): a single reviewer outage no longer discards the other's verdict"
```

---

### Task 6: Pipeline — reviewer-class exclusion, preserved judge output, flags on every study (G1, G3, G4)

**Files:**
- Modify: `src/living_evidence/tools/sources/design.py` (add `excluded_match`)
- Modify: `src/living_evidence/tools/pipeline/find_digest.py:35-58` (`_review_flags`) and `:109-182` (loop)
- Test: `tests/test_find_digest_ontology.py` (reuse its `SourceRecord`/`FakeGate` imports) — new tests below; if easier, create `tests/test_find_digest_fidelity.py` with the same imports as `test_find_digest_rwd.py`.

**Step 1: Write the failing tests** (`tests/test_find_digest_fidelity.py`)

```python
from living_evidence.tools.digest.gate import FakeGate
from living_evidence.tools.find.relevance import FakeJudge
from living_evidence.tools.pipeline.find_digest import run_find_digest
from living_evidence.tools.schema.mdio import read_md
from living_evidence.tools.schema.models import Relevance
from living_evidence.tools.sources.records import SourceRecord


def _rec(pmid, title, pub_types=("Journal Article",)):
    return SourceRecord(source="pubmed", venue_type="peer-reviewed-journal", pmid=pmid,
                        doi=f"10.1/{pmid}", title=title, year=2026, abstract="abs",
                        pub_types=list(pub_types))


def _ok_gate(pmid, title):
    return FakeGate({f"pmid:{pmid}": {"status": "verified", "title": title, "year": 2026}})


def _only(path):
    return [read_md(p) for p in path.glob("s_*.json")]


def test_reviewer_class_rejects_even_when_pubmed_classified(tmp_path):
    t = "A case report of semaglutide"            # Layer 1 -> observational/case_report
    judge = FakeJudge({t: Relevance(relevant=True, confidence=0.9, reason="on topic",
                                    judged_against="s", study_class="synthesis")})
    res = run_find_digest([_rec("1", t, ["Case Reports"])], [], gate=_ok_gate("1", t),
                          store_dir=tmp_path, judge=judge, query="q", scope="s",
                          excluded_tiers={"synthesis"})
    assert res["rejected"] == 1 and res["accepted"] == 0
    rej = _only(tmp_path / "_rejected")[0]
    assert rej.study_class == "observational"      # deterministic class is not overwritten
    assert "synthesis" in rej.relevance.reason and "reviewer-assessed" in rej.relevance.reason


def test_rejection_preserves_judge_output(tmp_path):
    t = "Preclinical thing"
    judge = FakeJudge({t: Relevance(relevant=True, confidence=0.77, reason="topical",
                                    judged_against="s", study_class="preclinical_animal")})
    run_find_digest([_rec("2", t)], [], gate=_ok_gate("2", t), store_dir=tmp_path,
                    judge=judge, query="q", scope="s", excluded_tiers={"preclinical_animal"})
    rej = _only(tmp_path / "_rejected")[0]
    assert rej.relevance.relevant is False
    assert rej.relevance.confidence == 0.77
    assert "topical" in rej.relevance.reason
    assert rej.relevance.reason.startswith("excluded by study class: preclinical_animal")


def test_layer1_rejection_keeps_exact_legacy_reason(tmp_path):
    t = "A randomized trial of X"
    res = run_find_digest([_rec("3", t, ["Randomized Controlled Trial"])], [],
                          gate=_ok_gate("3", t), store_dir=tmp_path,
                          judge=None, query="q", scope="s", excluded_tiers={"interventional"})
    assert res["rejected"] == 1
    assert _only(tmp_path / "_rejected")[0].relevance.reason == "excluded by study class: interventional"


def test_queued_study_keeps_review_flags(tmp_path):
    t = "Low confidence cohort"
    judge = FakeJudge({t: Relevance(relevant=True, confidence=0.5, reason="meh",
                                    judged_against="s", study_class="observational")})
    res = run_find_digest([_rec("4", t)], [], gate=FakeGate({}),      # unverifiable -> queue
                          store_dir=tmp_path, judge=judge, query="q", scope="s",
                          excluded_tiers=set())
    assert res["queued"] == 1
    q = _only(tmp_path / "_queue")[0]
    assert q.needs_review is True
    assert any("low confidence" in r for r in q.review_reasons)


def test_judge_flags_reach_review_reasons(tmp_path):
    t = "Single reviewer cohort"
    judge = FakeJudge({t: Relevance(relevant=True, confidence=0.95, reason="ok",
                                    judged_against="s", study_class="observational",
                                    flags=["single reviewer (reviewer B unreachable)"])})
    run_find_digest([_rec("5", t)], [], gate=_ok_gate("5", t), store_dir=tmp_path,
                    judge=judge, query="q", scope="s", excluded_tiers=set())
    s = _only(tmp_path / "studies")[0]
    assert "single reviewer (reviewer B unreachable)" in s.review_reasons


def test_no_duplicate_review_reasons(tmp_path):
    t = "Unresolved class cohort"
    judge = FakeJudge({t: Relevance(relevant=True, confidence=0.5, reason="meh", judged_against="s")})
    run_find_digest([_rec("6", t)], [], gate=_ok_gate("6", t), store_dir=tmp_path,
                    judge=judge, query="q", scope="s", excluded_tiers=set())
    s = _only(tmp_path / "studies")[0]
    assert len(s.review_reasons) == len(set(s.review_reasons))
```

**Step 2:** `pytest tests/test_find_digest_fidelity.py -v` → FAIL (reviewer class ignored; reason overwritten; queue unflagged; flags not surfaced).

**Step 3: Implement**

(a) `sources/design.py` — one shared matcher (class is checked before design, as today):

```python
def excluded_match(study_class: "str | None", study_design: "str | None",
                   excluded: "set[str]") -> "str | None":
    """The class or design token that puts a study in the excluded set, else None."""
    if study_class is not None and study_class in excluded:
        return study_class
    if study_design is not None and study_design in excluded:
        return study_design
    return None
```

(b) `find_digest.py`: import `excluded_match` and `mark_excluded`; add `reasons.extend(f for f in rel.flags if f not in reasons)` inside the `if rel is not None:` block of `_review_flags`.

(c) Replace the Layer-1 block:

```python
        matched = excluded_match(study.study_class, study.study_design, excluded)
        if matched:
            study = study.model_copy(update={"relevance": mark_excluded(None, matched, scope_label)})
            _place(study, rejected_dir, (studies_dir, queue_dir))
            rejected += 1
            continue
```

(d) Replace the post-judge exclusion block (after the Layer-2 backstop `study = study.model_copy(update=upd)`):

```python
            # Reject on the stored class/design (Layer 1, or adopted from the judge) or on
            # the reviewers' consensus class. The stored class is never overwritten by it.
            matched = excluded_match(study.study_class, study.study_design, excluded)
            via = None
            if not matched:
                matched = excluded_match(verdict.study_class, verdict.study_design, excluded)
                if matched:
                    via = ("reviewer-assessed"
                           + (f"; deterministic class: {study.study_class}" if study.study_class else ""))
            if matched:
                study = study.model_copy(update={"relevance": mark_excluded(
                    verdict, matched, scope_label, via=via)})
                _place(study, rejected_dir, (studies_dir, queue_dir))
                rejected += 1
                continue
```

(e) Replace the tail of the loop (flags for both buckets):

```python
        digested, body = digest(study, abstract=abstract, full_text=None)
        gated, accept = gate_study(digested, gate)
        reasons = _review_flags(gated, review_min_confidence)
        # Merge with pre-gate reasons already on the study (e.g. the unresolved-class flag).
        all_reasons = [*gated.review_reasons, *(r for r in reasons if r not in gated.review_reasons)]
        if all_reasons:
            gated = gated.model_copy(update={"needs_review": True, "review_reasons": all_reasons})
        if accept:
            if reasons:
                flagged += 1
            _place(gated, studies_dir, (queue_dir, rejected_dir), body=body)
            accepted += 1
        else:
            _place(gated, queue_dir, (studies_dir, rejected_dir), body=body)
            queued += 1
```

Update the `run_find_digest` and `_review_flags` docstrings (flags apply to accepted *and* queued; reviewer-assessed class can reject).

**Step 4:** Run `pytest tests/test_find_digest_fidelity.py -v` → PASS, then the whole find family: `pytest tests/test_find_digest*.py tests/test_p1_6_exit.py tests/test_p1_7_exit.py tests/test_rescreen_stored.py -q`. Existing assertions on `rejected.relevance.reason == "unrelated"` are unaffected (that is `relevant=False` from the judge, not a class rejection).

**Step 5: Commit**

```bash
git add src/living_evidence/tools/sources/design.py src/living_evidence/tools/pipeline/find_digest.py tests/test_find_digest_fidelity.py
git commit -m "fix(find): reviewer-class exclusion, keep judge output on reject, flag queued studies"
```

---

### Task 7: `rescreen` preserves the prior verdict (G3)

**Files:**
- Modify: `src/living_evidence/tools/pipeline/rescreen.py:23-30, 82-88`
- Test: `tests/test_rescreen_stored.py`

**Step 1: Test** (append; mirror the fixture helpers already used at lines ~40-56 of that file to create a stored study with a prior `Relevance`)

```python
def test_rescreen_preserves_prior_judge_verdict(tmp_path):
    # Build a stored study in studies/ with study_class="preclinical_human" and
    # relevance=Relevance(relevant=True, confidence=0.88, reason="topical", judged_against="s")
    # using the same helper as the neighbouring tests, then:
    res = rescreen_store(tmp_path, {"preclinical_human"}, scope_label="lbl")
    rej = read_node(tmp_path / "_rejected" / f"{sid}.json")
    assert rej.relevance.relevant is False
    assert rej.relevance.confidence == 0.88
    assert rej.relevance.reason.startswith("excluded by study class: preclinical_human")
    assert "topical" in rej.relevance.reason
```

The two existing exact-equality tests (lines 56, 79) must stay green — those fixtures have no prior verdict, so `mark_excluded` returns the legacy string unchanged.

**Step 2:** Run → FAIL (prior verdict overwritten).

**Step 3: Implement** — import `excluded_match`, `mark_excluded`; make `_excluded_match` delegate (`return excluded_match(study.study_class, study.study_design, excluded)`) so any existing import of it keeps working; replace the `Relevance(...)` construction with `"relevance": mark_excluded(study.relevance, matched, scope_label)`; drop the now-unused `Relevance` import if nothing else uses it.

**Step 4:** `pytest tests/test_rescreen_stored.py -v` → PASS.

**Step 5: Commit**

```bash
git add src/living_evidence/tools/pipeline/rescreen.py tests/test_rescreen_stored.py
git commit -m "fix(rescreen): keep the prior judge verdict when ejecting a study"
```

---

### Task 8: Full verification and docs

**Step 1:** `pytest -q` — compare to the baseline from Prerequisites. Expected: only the intentionally replaced tests changed; no other regressions. Investigate any test that asserted the raw `scope` object or the A-wins class behavior and update it to the new contract (do not loosen new assertions).

**Step 2:** Confirm the webapp surfaces flags on queued studies: `src/living_evidence/webapp/templates/stages/find.html:67` renders `p.needs_review` and `routes/stages.py:69` builds `p` per study. Check that the loop feeding it includes `_queue/` studies; if it only reads `studies/`, add the queue to that view (separate small commit + test in `tests/webapp/`) — otherwise nothing to do.

**Step 3:** Docs. In `docs/specs/` add a short dated note `2026-10-05-screening-fidelity.md` recording D1–D4 and the "not doing" list. In `CLAUDE.md`, correct the line "The pipeline refuses to run if the gate is unreachable" to: "`find` refuses to run if `citation_verify_cmd` is unset; an unreachable gate at run time queues each study (fail-closed)." (This was a doc/code discrepancy found in the audit.)

**Step 4: Commit**

```bash
git add docs/specs/2026-10-05-screening-fidelity.md CLAUDE.md
git commit -m "docs: record screening-fidelity decisions; correct gate-unreachable note"
```

---

## Methods-text check after implementation

| Methods sentence | Now true because |
|---|---|
| "Reviewers also reassess the study against the prespecified design-exclusion policy." | Tasks 2–4: policy is in the prompt; reviewer consensus class can reject (Task 6) |
| "Records … classified as belonging to an excluded design category are rejected." | Task 6 (d) |
| "If a reviewer is unavailable … the record is not automatically discarded." | Task 5 keeps the survivor's answer and never rejects on it |
| "…retained, marked as requiring review, and passed to citation verification." | Task 6 (e): flags recorded for accepted and queued studies; judge-raised flags surfaced |

Suggested wording tweak for the methods text (still accurate to code): "The frozen screening protocol" → "the versioned screening protocol"; the NCT step remains effectively inert for `find` (identifiers carry only PMID/DOI) — either drop "NCT" from the sentence or open a separate ticket to populate `identifiers["nct"]`.


---

## Execution addendum (2026-10-08)

Deviations from the plan as executed (spec note: `docs/specs/2026-10-05-screening-fidelity.md`):

- **Base branch.** Work branched from `lit-search-embase-wos`, not `main`, because the screening code lived on that branch. It runs in a separate worktree (`screening-fidelity`), so the main checkout's unrelated uncommitted changes were never touched.
- **Audit trail added after the plan was written.** The code gained a frozen screening input (+ sha256), a per-run screening ledger, `decision_trace`, `screening_method` and `screened_at`. Tasks 5-7 were adapted to preserve `decision_trace`, `screening_method`, `screened_at`, `backend`, `model` and `prompt_version` rather than overwrite them.
- **Task 5.** The judge uses `_try` / `_single` helpers and writes a combined, role-labelled `decision_trace` (reviewer A / reviewer B / tiebreaker / single survivor).
- **Task 6.** Class-based rejections set `screening_method` (`design_rule`, `judge_class_rule`) and `screened_at`, and use `via="reviewer-assessed[; deterministic class: X]"` in `mark_excluded`.
- **Task 7.** `rescreen` stamps `screening_method="rescreen_class_rule"` with a fresh `screened_at`. `mark_excluded`'s "no prior" rule was widened: a prior verdict with no content at all (no reason, confidence, trace, flags, class, design, backend, model or prompt_version) counts as no prior.
- **Cleanup commit `b6b3b23`.** Tightened assertions, a `scope=""` fallback, and a single `now` per rescreen run.
- **Task 8 (added).** Queued studies now show their review flags on the Find page (`feat(webapp): show review flags on queued studies in Find`), plus the docs in this commit.
- **Final test count.** 1034 passed before Task 8, plus 1 new test for the Find-page flag chip = 1035 passed (`-m "not smoke"`).
- **Task 9 (final-review fixes).** The whole-branch review found that a reviewer returning no class (including a malformed one, which `openrouter_judge` maps to `None`) counted as abstaining, so the other model alone could exclude a record, contradicting D1.
  - `Relevance.unconfirmed_fields` records `study_class` / `study_design` values supplied by only one reviewer (default `[]` = trusted, so old stored studies and non-dual judges behave as before). The dual judge sets it, and a tiebreaker value is confirmed only if it matches a reviewer's.
  - `run_find_digest` never adopts or excludes on an unconfirmed field; if it would have excluded, the study is kept with a "supplied by one reviewer only" review reason (accepted and queued alike).
  - `rescreen` now also tests the reviewer-agreed class stored on `relevance` (skipping unconfirmed fields).
  - `PROMPT_VERSION` bumped to `screening-v2` (the system prompt changed in `ca1dd7d`); the one live-value assertion in `tests/test_openrouter_judge.py` was updated.
  - Task 10 fix: the "supplied by one reviewer only" flag now runs after the off-topic (`relevant is False`) rejection, so rejected studies are no longer persisted with `needs_review` and a "kept for review" reason.
