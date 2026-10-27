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
from collections import Counter, defaultdict
from pathlib import Path

from living_evidence.tools.claims.role import include_claim
from living_evidence.tools.claims.curation import active_claim_paths
from living_evidence.tools.claims.hierarchy import pooling_signature
from living_evidence.tools.claim_policy import disposition_counts, synthesis_route
from living_evidence.tools.audit import write_artifact
from living_evidence.tools.normalize.vocab import Vocab
from living_evidence.tools.schema.mdio import read_node, write_node
from living_evidence.tools.schema.models import CanonicalQuestion, QuestionKey, StudySystem
from living_evidence.tools.review.overlay import Overlay
from living_evidence.tools.review.project import project_corrections
from living_evidence.tools.review.reviews_io import reviews_path


def _qid(pop, intv, comp, outcome, system) -> str:
    seed = "|".join([pop or "", intv or "", comp or "", outcome or "", system])
    return "q_" + hashlib.sha1(seed.encode()).hexdigest()[:12]


def build_canonical_questions(store_dir, vocab_root: Path | None = None,
                              hierarchical: bool = False,
                              roles: set[str] | None = None, *,
                              allow_incomplete: bool = False,
                              override_reason: str | None = None) -> dict:
    """`roles` (from `--outcomes`) filters which claims aggregate into questions:
    None keeps every claim; a role set keeps only claims whose derived
    `claim_role` is in it (e.g. focus on primary+secondary, drop subgroups).
    Downstream mismatch/dashboard read the questions written here, so the focus
    propagates without needing its own flag."""
    store = Path(store_dir)
    project_corrections(store)
    from living_evidence.tools.normalize.resilience import require_normalization_completion
    completion = require_normalization_completion(
        store, allow_incomplete=allow_incomplete, override_reason=override_reason)
    overlay = Overlay.load(reviews_path(store, store.name))
    out_dir = store / "canonical_question"
    out_dir.mkdir(parents=True, exist_ok=True)

    study_system: dict[str, str] = {}
    for sf in (store / "studies").glob("s_*.json"):
        s = read_node(sf)
        study_system[s.study_id] = (s.study_system.value if s.study_system else "human")

    # group: key tuple -> claim_ids. Per-question validity is recomputed in
    # _write from claim_validated (the union of contributing claims), so no
    # group-level validated flag is tracked here.
    groups: dict[tuple, dict[str, object]] = defaultdict(
        lambda: {"quantitative": [], "narrative": [],
                 "quantitative_groups": defaultdict(list)})
    outcome_codes_seen: dict[str, dict[str, set[str]]] = defaultdict(
        lambda: {"quantitative": set(), "narrative": set()})
    claim_validated: dict[str, bool] = {}  # claim_id -> code_status == "validated"
    written_ids: set[str] = set()
    exclusion_counts: Counter[str] = Counter()
    considered_claims = []

    for cf in active_claim_paths(store):
        c = read_node(cf)
        if not include_claim(c, roles):
            continue
        considered_claims.append(c)
        review = overlay.claim_decision(c) or {}
        route, route_reason = synthesis_route(c, human_verdict=review.get("verdict"))
        if route is None:
            exclusion_counts[route_reason] += 1
            continue
        # An explicit incomplete-normalization override permits a partial
        # synthesis; it never permits missing required PICO codes to collapse
        # into a shared `None` key.  Exclude those Claims visibly instead.
        required_missing = []
        for name in ("population", "intervention", "outcome"):
            facet = getattr(c, name)
            if facet is None or not facet.code:
                required_missing.append(name)
        comparator = c.comparator
        if (comparator is not None and comparator.label
                and comparator.label.strip().casefold() not in {"", "(unspecified)"}
                and not comparator.code):
            required_missing.append("comparator")
        if required_missing:
            exclusion_counts["normalization:required_pico_not_coded"] += 1
            continue
        ocode = c.outcome.code if c.outcome else None
        if not ocode:
            exclusion_counts["normalization:uncoded_outcome"] += 1
            continue
        system = study_system.get(c.study_id, "human")
        pop = c.population.code if c.population else None
        intv = c.intervention.code if c.intervention else None
        comp = c.comparator.code if c.comparator else None
        key = (pop, intv, comp, ocode, system)
        groups[key][route].append(c.claim_id)
        if route == "quantitative":
            groups[key]["quantitative_groups"][pooling_signature(c)].append(c.claim_id)
        claim_validated[c.claim_id] = (c.code_status == "validated")
        outcome_codes_seen[ocode][route].add(c.claim_id)

    def _write(key, routed_claim_ids) -> bool:
        """Write a CanonicalQuestion; status derives from the union of its
        contributing claim_ids (validated iff every one is code_status validated).
        Returns the resolved validated bool."""
        pop, intv, comp, ocode, system = key
        quantitative_ids = sorted(set(routed_claim_ids["quantitative"]))
        narrative_ids = sorted(set(routed_claim_ids["narrative"]))
        ids = quantitative_ids + narrative_ids
        validated = bool(ids) and all(claim_validated.get(cid, False) for cid in ids)
        qid = _qid(pop, intv, comp, ocode, system)
        quantitative_groups = {
            signature: sorted(set(claim_ids))
            for signature, claim_ids in routed_claim_ids.get(
                "quantitative_groups", {}).items()
        }
        missing_axes = [name for name, code in (
            ("population", pop), ("intervention", intv),
            ("comparator", comp), ("outcome", ocode),
        ) if not code]
        formal_exclusions = [
            f"canonical:missing_{name}_code" for name in missing_axes]
        if not validated:
            formal_exclusions.append("canonical:provisional_code")
        q = CanonicalQuestion(
            question_id=qid,
            key=QuestionKey(population=pop, intervention=intv, comparator=comp,
                            outcome=ocode, study_system=StudySystem(system)),
            label=f"{intv or '?'} vs {comp or '?'} → {ocode} in {pop or '?'} [{system}]",
            estimand_signature=(next(iter(quantitative_groups))
                                if len(quantitative_groups) == 1 else None),
            quantitative_groups=quantitative_groups,
            status="validated" if validated else "provisional",
            code_validation_status="validated" if validated else "provisional",
            completeness_status="incomplete" if missing_axes else "complete",
            formal_synthesis_eligible=not formal_exclusions,
            formal_synthesis_exclusions=formal_exclusions,
            answered_by=quantitative_ids,
            narrative_answered_by=narrative_ids)
        write_node(q, out_dir / f"{qid}.json")
        written_ids.add(qid)
        return validated

    written = provisional = 0
    for key, routed_claim_ids in groups.items():
        if not _write(key, routed_claim_ids):
            provisional += 1
        written += 1

    if hierarchical:
        outcomes_vocab = Vocab.load("outcomes", root=vocab_root)
        # for each existing group, also emit a broader-outcome question unioning narrower claims
        broadened: dict[tuple, dict[str, object]] = defaultdict(
            lambda: {"quantitative": [], "narrative": [],
                     "quantitative_groups": defaultdict(list)})
        for key, routed_claim_ids in groups.items():
            pop, intv, comp, ocode, system = key
            entry = outcomes_vocab.entries.get(ocode)
            broaders = entry.broader if entry else []
            # include the broader code's own claims + this narrower group's claims
            for bcode in broaders:
                bkey = (pop, intv, comp, bcode, system)
                for route in ("quantitative", "narrative"):
                    broadened[bkey][route].extend(routed_claim_ids[route])
                    broadened[bkey][route].extend(
                        outcome_codes_seen.get(bcode, {}).get(route, set()))
                for signature, ids in routed_claim_ids.get(
                        "quantitative_groups", {}).items():
                    broadened[bkey]["quantitative_groups"][signature].extend(ids)
                # Direct broader claims retain their own compatibility groups.
                direct = groups.get(bkey, {})
                for signature, ids in direct.get("quantitative_groups", {}).items():
                    broadened[bkey]["quantitative_groups"][signature].extend(ids)
        for bkey, routed_claim_ids in broadened.items():
            _write(bkey, routed_claim_ids)

    # Clean rebuild: remove any q_*.json files not written this run.
    for qf in out_dir.glob("q_*.json"):
        if qf.stem not in written_ids:
            qf.unlink()

    included_quantitative = sum(len(x["quantitative"]) for x in groups.values())
    included_narrative = sum(len(x["narrative"]) for x in groups.values())
    written_questions = [read_node(p) for p in out_dir.glob("q_*.json")]
    formal_eligible_questions = sum(
        bool(q.formal_synthesis_eligible) for q in written_questions)
    incomplete_questions = sum(
        q.completeness_status == "incomplete" for q in written_questions)
    result = {"questions": written, "provisional": provisional, "hierarchical": hierarchical,
            "formal_synthesis_eligible_questions": formal_eligible_questions,
            "formal_synthesis_ineligible_questions": len(written_questions) - formal_eligible_questions,
            "incomplete_questions": incomplete_questions,
            "included_quantitative_claims": included_quantitative,
            "included_narrative_claims": included_narrative,
            "excluded_claims": sum(exclusion_counts.values()),
            "exclusion_counts": dict(exclusion_counts),
            "claim_dispositions": disposition_counts(considered_claims)}
    if completion.get("override"):
        result["normalization_override"] = completion["override"]
        result["watermark"] = completion["override"]["watermark"]
        result["normalization_exclusions"] = exclusion_counts.get(
            "normalization:required_pico_not_coded", 0)
    write_artifact(store / "formal-synthesis-status.json", {
        "normalization_run_id": completion.get("run_id"),
        "incomplete": bool(completion.get("override")),
        "watermark": (completion.get("override") or {}).get("watermark"),
        "override": completion.get("override"),
        "normalization_not_ready_claims": exclusion_counts.get(
            "normalization:required_pico_not_coded", 0),
        "canonical_questions": len(written_questions),
        "formal_synthesis_eligible_questions": formal_eligible_questions,
        "formal_synthesis_ineligible_questions": len(written_questions) - formal_eligible_questions,
        "incomplete_questions": incomplete_questions,
        "excluded_claims": result["excluded_claims"],
        "exclusion_counts": result["exclusion_counts"],
    })
    return result
