"""Aggregate coded claims into CanonicalQuestion nodes (the dashboard grain).

Groups claims by their facet codes into QuestionKey -> CanonicalQuestion, one
node per distinct (population, intervention, comparator, outcome, study_system).
Uncoded-outcome claims are skipped (not aggregatable). A question is 'validated'
iff every contributing claim is code_status='validated'. Optional hierarchical
roll-up emits a coarser question per outcome 'broader' code, unioning the claims
of its 'narrower' codes (distinct codes stay distinct; this is an added view).
"""
from __future__ import annotations

import hashlib
from collections import defaultdict
from pathlib import Path

from living_evidence.tools.claims.role import include_claim
from living_evidence.tools.normalize.vocab import Vocab
from living_evidence.tools.schema.mdio import read_node, write_node
from living_evidence.tools.schema.models import CanonicalQuestion, QuestionKey, StudySystem


def _qid(pop, intv, comp, outcome, system) -> str:
    seed = "|".join([pop or "", intv or "", comp or "", outcome or "", system])
    return "q_" + hashlib.sha1(seed.encode()).hexdigest()[:12]


def build_canonical_questions(store_dir, vocab_root: Path | None = None,
                              hierarchical: bool = False,
                              roles: set[str] | None = None) -> dict:
    """`roles` (from `--outcomes`) filters which claims aggregate into questions:
    None keeps every claim; a role set keeps only claims whose derived
    `claim_role` is in it (e.g. focus on primary+secondary, drop subgroups).
    Downstream mismatch/dashboard read the questions written here, so the focus
    propagates without needing its own flag."""
    store = Path(store_dir)
    out_dir = store / "canonical_question"
    out_dir.mkdir(parents=True, exist_ok=True)

    study_system: dict[str, str] = {}
    for sf in (store / "studies").glob("s_*.json"):
        s = read_node(sf)
        study_system[s.study_id] = (s.study_system.value if s.study_system else "human")

    # group: key tuple -> claim_ids. Per-question validity is recomputed in
    # _write from claim_validated (the union of contributing claims), so no
    # group-level validated flag is tracked here.
    groups: dict[tuple, list[str]] = defaultdict(list)
    outcome_codes_seen: dict[str, set[str]] = defaultdict(set)  # outcome_code -> claim_ids
    claim_validated: dict[str, bool] = {}  # claim_id -> code_status == "validated"
    written_ids: set[str] = set()

    for cf in sorted((store / "claims").glob("c_*.json")):
        c = read_node(cf)
        if not include_claim(c, roles):
            continue
        ocode = c.outcome.code if c.outcome else None
        if not ocode:
            continue
        system = study_system.get(c.study_id, "human")
        pop = c.population.code if c.population else None
        intv = c.intervention.code if c.intervention else None
        comp = c.comparator.code if c.comparator else None
        key = (pop, intv, comp, ocode, system)
        groups[key].append(c.claim_id)
        claim_validated[c.claim_id] = (c.code_status == "validated")
        outcome_codes_seen[ocode].add(c.claim_id)

    def _write(key, claim_ids) -> bool:
        """Write a CanonicalQuestion; status derives from the union of its
        contributing claim_ids (validated iff every one is code_status validated).
        Returns the resolved validated bool."""
        pop, intv, comp, ocode, system = key
        ids = sorted(set(claim_ids))
        validated = all(claim_validated.get(cid, False) for cid in ids)
        qid = _qid(pop, intv, comp, ocode, system)
        q = CanonicalQuestion(
            question_id=qid,
            key=QuestionKey(population=pop, intervention=intv, comparator=comp,
                            outcome=ocode, study_system=StudySystem(system)),
            label=f"{intv or '?'} vs {comp or '?'} → {ocode} in {pop or '?'} [{system}]",
            status="validated" if validated else "provisional",
            answered_by=ids)
        write_node(q, out_dir / f"{qid}.json")
        written_ids.add(qid)
        return validated

    written = provisional = 0
    for key, claim_ids in groups.items():
        if not _write(key, claim_ids):
            provisional += 1
        written += 1

    if hierarchical:
        outcomes_vocab = Vocab.load("outcomes", root=vocab_root)
        # for each existing group, also emit a broader-outcome question unioning narrower claims
        broadened: dict[tuple, list[str]] = defaultdict(list)
        for key, claim_ids in groups.items():
            pop, intv, comp, ocode, system = key
            entry = outcomes_vocab.entries.get(ocode)
            broaders = entry.broader if entry else []
            # include the broader code's own claims + this narrower group's claims
            for bcode in broaders:
                bkey = (pop, intv, comp, bcode, system)
                broadened[bkey].extend(claim_ids)
                broadened[bkey].extend(outcome_codes_seen.get(bcode, set()))
        for bkey, claim_ids in broadened.items():
            _write(bkey, claim_ids)

    # Clean rebuild: remove any q_*.json files not written this run.
    for qf in out_dir.glob("q_*.json"):
        if qf.stem not in written_ids:
            qf.unlink()

    return {"questions": written, "provisional": provisional, "hierarchical": hierarchical}
