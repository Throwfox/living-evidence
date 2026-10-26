"""Cluster canonical questions that answer essentially the same question.

Builds an undirected graph (edge iff pairwise total distance <= threshold) and
returns connected components (single-linkage, transitive). Task 4 enriches each
cluster with a per-cluster finding comparison.
"""
from __future__ import annotations

from collections import defaultdict, deque
from pathlib import Path

from living_evidence.tools.claims.curation import active_claim_paths

from living_evidence.tools.mismatch.compute import build_distance_map
from living_evidence.tools.schema.mdio import read_node
from living_evidence.tools.schema.models import CanonicalQuestion  # noqa: F401  (read_node returns it)

# Max outcome-axis distance for two questions to be allowed into the same cluster.
# Outcome is the defining facet of a clinical question: two questions that differ
# only on outcome are NOT "the same question" even if their averaged total distance
# falls under `threshold`. 0.25 == same outcome (0.0) or 1-hop in the vocab hierarchy.
# A tuning knob.
_OUTCOME_CAP = 0.25

# Substrings (effect type, lowercased) whose null point is 0.0 (absolute / additive
# measures). Everything else is treated as a ratio measure with null point 1.0.
_DIFF_TOKENS = ("difference", "diff", " md", "rd", "beta", "change")


def _direction_from_finding(effect, value, ci) -> str | None:
    """Derive a sign-only direction from the numbers, ignoring free text.

    Returns "increase" | "decrease" | "none" | None (None = indeterminate).
    Null point is 0.0 for difference/additive measures (md/rd/beta/change), else
    1.0 for ratio measures (HR/RR/OR/IRR/SHR/...). A CI that spans or touches the
    null is "none". CI wins over the point value; if neither is usable -> None.
    """
    eff = (effect or "").lower()
    # If no effect type is provided, we cannot determine the null point or whether
    # the value is an effect estimate vs a raw count. Return indeterminate.
    if not eff:
        return None
    null = 0.0 if any(tok in eff for tok in _DIFF_TOKENS) else 1.0
    if (isinstance(ci, (list, tuple)) and len(ci) == 2
            and ci[0] is not None and ci[1] is not None):
        lo, hi = sorted(ci)
        if hi < null:
            return "decrease"
        if lo > null:
            return "increase"
        return "none"
    if value is not None:
        if value < null:
            return "decrease"
        if value > null:
            return "increase"
        return "none"
    return None


def _agreement(directions: list) -> dict:
    """Bucket DERIVED directions (increase/decrease/none; None -> unknown) and
    decide a verdict. conflicting iff both increase AND decrease present;
    concordant iff <=1 distinct signed direction and zero unknown; else mixed."""
    counts = {"increase": 0, "decrease": 0, "none": 0, "unknown": 0}
    for d in directions:
        if d in ("increase", "decrease", "none"):
            counts[d] += 1
        else:
            counts["unknown"] += 1
    nonnull = {d for d in directions if d in ("increase", "decrease", "none")}
    if counts["increase"] and counts["decrease"]:
        verdict = "conflicting"
    elif len(nonnull) <= 1 and counts["unknown"] == 0:
        verdict = "concordant"
    else:
        verdict = "mixed"
    return {"verdict": verdict, "directions": counts}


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
    # Edge iff averaged total within threshold AND the outcome axis is within
    # _OUTCOME_CAP. An uncoded outcome (axes["outcome"] is None) FAILS the gate:
    # never cluster on an unknown outcome.
    edges = []
    for p in dmap["pairs"]:
        if p["total"] is None or p["total"] > threshold:
            continue
        outcome_distance = p["axes"].get("outcome")
        if outcome_distance is None or outcome_distance > _OUTCOME_CAP:
            continue
        edges.append((p["q_a"], p["q_b"]))
    comps = _components(question_ids, edges)
    clusters = [{"cluster_id": i, "question_ids": sorted(c), "size": len(c)}
                for i, c in enumerate(sorted(comps, key=lambda c: sorted(c)))]
    questions_by_id = {q.question_id: q for q in
                       (read_node(p) for p in (store / "canonical_question").glob("q_*.json"))}
    claims_by_id = {c.claim_id: c for c in
                    (read_node(p) for p in active_claim_paths(store))}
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
        agg = _agreement([_direction_from_finding(r["effect"], r["value"], r["ci"])
                          for r in rows])
        agg["n_studies"] = len(seen_studies)
        agg["n_claims"] = len(rows)
        cl["comparison"] = rows
        cl["agreement"] = agg
    return {"clusters": clusters, "threshold": threshold}
