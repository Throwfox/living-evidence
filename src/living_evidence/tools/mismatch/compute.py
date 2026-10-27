"""Deterministic translational-distance primitives for the mismatch map.

Pure functions: hierarchy-graded facet distance (via the vocab broader/narrower
graph) and Khoury T0-T4 study-system distance. No LLM. The graph is undirected
and built from both directions; BFS is capped at depth 2 (same=0, 1 hop=0.25,
2 hops=0.5, unrelated=1.0, uncoded=unknown).
"""
from __future__ import annotations

from collections import defaultdict, deque
from itertools import combinations
from pathlib import Path

from living_evidence.tools.claims.curation import active_claim_paths

from living_evidence.tools.normalize.vocab import Vocab
from living_evidence.tools.schema.mdio import read_node

# Khoury T0-T4 translational spectrum, keyed on study_class (RWD-centric v1).
_KHOURY = {
    "preclinical_animal": 0, "basic_invitro": 0,
    "preclinical_human": 1, "interventional": 2,
    "observational": 3, "non_research": 4, "synthesis": 4,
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


def khoury_tier(study_class: str | None) -> int:
    return _KHOURY.get(study_class or "", _KHOURY_DEFAULT)


def khoury_distance(t_a: int, t_b: int) -> float:
    return abs(t_a - t_b) / 4.0


_FACET_DIM = {"population": "populations", "intervention": "interventions",
              "comparator": "comparators", "outcome": "outcomes"}


def _question_khoury(q, claims_by_id, studies_by_id) -> int:
    tiers = []
    for cid in q.answered_by:
        c = claims_by_id.get(cid)
        if c is None:
            continue
        s = studies_by_id.get(c.study_id)
        tiers.append(khoury_tier(s.study_class if s else None))
    if not tiers:
        return _KHOURY_DEFAULT
    # mode; ties -> lowest tier
    counts = {}
    for t in tiers:
        counts[t] = counts.get(t, 0) + 1
    best = max(counts.values())
    return min(t for t, n in counts.items() if n == best)


def build_distance_map(store_dir, vocab_root=None, *, formal_only: bool = False) -> dict:
    store = Path(store_dir)
    questions = [read_node(p) for p in sorted((store / "canonical_question").glob("q_*.json"))]
    if formal_only:
        questions = [q for q in questions if q.formal_synthesis_eligible]
    claims_by_id = {c.claim_id: c for c in
                    (read_node(p) for p in active_claim_paths(store))}
    studies_by_id = {s.study_id: s for s in
                     (read_node(p) for p in (store / "studies").glob("s_*.json"))}
    vocabs = {vdim: Vocab.load(vdim, root=vocab_root) for dim, vdim in _FACET_DIM.items()}
    adj = {vdim: _adjacency(vocabs[vdim]) for dim, vdim in _FACET_DIM.items()}
    khoury = {q.question_id: _question_khoury(q, claims_by_id, studies_by_id) for q in questions}

    pairs = []
    for qa, qb in combinations(questions, 2):
        axes = {}
        flags = []
        avail = []
        incomparability_reasons = []
        for facet, dim in _FACET_DIM.items():
            ca = getattr(qa.key, facet)
            cb = getattr(qb.key, facet)
            d, flag = facet_distance(ca, cb, adj[dim])
            if flag == "unknown":
                axes[facet] = None
                flags.append(f"{facet}: uncoded")
                incomparability_reasons.append(f"{facet}: required axis unknown")
            else:
                axes[facet] = d
                avail.append(d)
            # Surfaced-only: note when either code is an existing provisional
            # (unvalidated) vocab entry. None/absent codes never trigger this.
            entries = vocabs[dim].entries
            if any((e := entries.get(c)) is not None and e.status != "validated"
                   for c in (ca, cb)):
                flags.append(f"{facet}: provisional code")
        ss = khoury_distance(khoury[qa.question_id], khoury[qb.question_id])
        axes["study_system"] = ss
        avail.append(ss)
        if ss > 0:
            flags.append("cross study-system")
        comparable = not incomparability_reasons
        # Missing required PICO axes cannot be compensated by averaging across
        # the axes that happen to be present.
        total = (round(sum(avail) / len(avail), 6)
                 if comparable and avail else None)
        pairs.append({"q_a": qa.question_id, "q_b": qb.question_id,
                      "axes": axes, "total": total, "flags": flags,
                      "comparable": comparable,
                      "incomparability_reasons": incomparability_reasons})
    return {"pairs": pairs, "formal_only": formal_only,
            "questions": len(questions),
            "comparable_pairs": sum(bool(p["comparable"]) for p in pairs),
            "incomparable_pairs": sum(not p["comparable"] for p in pairs)}
