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
from living_evidence.tools.mismatch.effect_measures import assess_effect_direction
from living_evidence.tools.schema.mdio import read_node
from living_evidence.tools.schema.models import CanonicalQuestion  # noqa: F401  (read_node returns it)

# Max outcome-axis distance for two questions to be allowed into the same cluster.
# Outcome is the defining facet of a clinical question: two questions that differ
# only on outcome are NOT "the same question" even if their averaged total distance
# falls under `threshold`. 0.25 == same outcome (0.0) or 1-hop in the vocab hierarchy.
# A tuning knob.
_OUTCOME_CAP = 0.25

def _direction_from_finding(effect, value, ci) -> str | None:
    """Backward-compatible direction accessor for controlled assessment."""
    direction = assess_effect_direction(effect, value, ci)["direction"]
    return None if direction == "unknown" else direction


def _agreement(directions: list) -> dict:
    """Bucket derived directions, retaining uncertain and unknown results, and
    decide a verdict. conflicting iff both increase AND decrease present;
    concordant iff <=1 distinct signed direction and zero unknown; else mixed."""
    counts = {"increase": 0, "decrease": 0, "none": 0,
              "uncertain": 0, "unknown": 0}
    for d in directions:
        if d in ("increase", "decrease", "none", "uncertain"):
            counts[d] += 1
        else:
            counts["unknown"] += 1
    nonnull = {d for d in directions if d in ("increase", "decrease", "none")}
    if counts["increase"] and counts["decrease"]:
        verdict = "conflicting"
    elif (len(nonnull) <= 1 and counts["unknown"] == 0
          and counts["uncertain"] == 0):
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
    questions_by_id = {q.question_id: q for q in
                       (read_node(p) for p in (store / "canonical_question").glob("q_*.json"))}
    question_ids = sorted(qid for qid, q in questions_by_id.items()
                          if q.formal_synthesis_eligible)
    excluded_questions = [{
        "question_id": qid,
        "reasons": q.formal_synthesis_exclusions,
        "completeness_status": q.completeness_status,
        "code_validation_status": q.code_validation_status,
    } for qid, q in sorted(questions_by_id.items())
        if not q.formal_synthesis_eligible]
    dmap = build_distance_map(store, vocab_root=vocab_root, formal_only=True)
    # Edge iff averaged total within threshold AND the outcome axis is within
    # _OUTCOME_CAP. An uncoded outcome (axes["outcome"] is None) FAILS the gate:
    # never cluster on an unknown outcome.
    edges = []
    for p in dmap["pairs"]:
        if p["q_a"] not in question_ids or p["q_b"] not in question_ids:
            continue
        if not p.get("comparable", True):
            continue
        if p["total"] is None or p["total"] > threshold:
            continue
        outcome_distance = p["axes"].get("outcome")
        if outcome_distance is None or outcome_distance > _OUTCOME_CAP:
            continue
        edges.append((p["q_a"], p["q_b"]))
    comps = _components(question_ids, edges)
    clusters = [{"cluster_id": i, "question_ids": sorted(c), "size": len(c)}
                for i, c in enumerate(sorted(comps, key=lambda c: sorted(c)))]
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
                direction_assessment = assess_effect_direction(
                    f.effect if f else None, f.value if f else None,
                    f.ci if f else None)
                rows.append({
                    "claim_id": c.claim_id, "study_id": c.study_id,
                    "study_title": s.title if s else None,
                    "question_id": qid, "study_type": s.study_type if s else None,
                    "effect": f.effect if f else None,
                    "value": f.value if f else None,
                    "ci": list(f.ci) if (f and f.ci) else None,
                    "direction": f.direction if f else None,
                    "derived_direction": direction_assessment["direction"],
                    "direction_assessment": direction_assessment,
                    "code_status": c.code_status})
        agg = _agreement([r["derived_direction"] for r in rows])
        agg["n_studies"] = len(seen_studies)
        agg["n_claims"] = len(rows)
        cl["comparison"] = rows
        cl["agreement"] = agg
    return {"clusters": clusters, "threshold": threshold,
            "excluded_questions": excluded_questions,
            "eligible_questions": len(question_ids)}
