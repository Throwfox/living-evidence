"""The coding step: give every active claim its standard-vocabulary codes.

Labels are coded, not findings: each distinct (facet, label) is sent to the
coder once and the result is shared by every claim that uses it. Three kinds of
label never reach a model: negative-control outcomes, the profile's composite
outcomes, and two cases filled from context (a non-use arm that names no drug
takes the other arm's drug; a population named only by drug use takes the
study's usual population).

Writes one file per claim to `standard_codes/`.
"""
from __future__ import annotations

import re
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from pathlib import Path
from typing import Any

from living_evidence.tools.claims.curation import active_claim_paths
from living_evidence.tools.cost.prices import PriceTable, price_table, token_cost
from living_evidence.tools.schema.mdio import read_node
from living_evidence.tools.synthesis.codes import CodedFacet, StandardCodes, write_codes
from living_evidence.tools.synthesis.profile import Profile, resolve
from living_evidence.tools.synthesis.vocabulary import Vocabulary

FACETS = ("population", "intervention", "comparator", "outcome")
# For the dry-run estimate: (prompt, completion) tokens per call and how often
# the two reviewers are expected to differ. The real cost is metered.
_SPLIT_TOKENS, _PICK_TOKENS, _JUDGE_TOKENS = (1150, 150), (700, 80), (1150, 80)
_JUDGE_RATE = 0.15
_HIGH_FACTOR = 1.5
# A study's population is inherited when at least this share of its coded
# claims have the same one.
_DOMINANT_SHARE = 2 / 3


def _rule(profile: Profile, vocabulary: Vocabulary, facet: str, label: str) -> CodedFacet | None:
    """Labels decided by rule: negative controls and the profile's composites."""
    if facet != "outcome":
        return None
    if re.search(profile.outcomes.negative_control_pattern, label, re.IGNORECASE):
        return CodedFacet(label=label, negative_control=True, status="coded", source="rule")
    for composite in profile.outcomes.composites:
        if (any(re.search(p, label, re.IGNORECASE) for p in composite.patterns) and
                not any(re.search(n, label, re.IGNORECASE) for n in composite.not_patterns)):
            anchors = resolve(vocabulary, profile.outcomes.death
                              if composite.kind == "cancer_death" else profile.outcomes.scope)
            return CodedFacet(label=label, concept_ids=anchors[:1], concept_type="composite",
                              composite=composite.key, status="coded", source="rule")
    return None


def _labels(claims: list) -> list[tuple[str, str]]:
    seen: dict[tuple[str, str], None] = {}
    for claim in claims:
        for facet in FACETS:
            value = getattr(claim, facet)
            if value is not None and value.label.strip():
                seen[(facet, value.label)] = None
    return list(seen)


def plan_codes(store_dir: str | Path, coder, profile: Profile, vocabulary: Vocabulary, *,
               prices: PriceTable | None = None) -> dict[str, Any]:
    """Dry run: how many labels would go to the models and roughly what it costs.
    Reads only; calls no model."""
    prices = price_table(None) if prices is None else prices
    claims = [read_node(path) for path in active_claim_paths(store_dir)]
    labels = _labels(claims)
    by_rule = [key for key in labels if _rule(profile, vocabulary, *key) is not None]
    for_models = [key for key in labels if key not in set(by_rule)]
    already = [key for key in for_models if coder.split_is_cached(*key)]
    to_code = len(for_models) - len(already)
    expected = 0.0
    unpriced: set[str] = set()
    for model, calls, tokens in (
            (coder.model_a, to_code, _SPLIT_TOKENS), (coder.model_b, to_code, _SPLIT_TOKENS),
            (coder.model_a, to_code, _PICK_TOKENS), (coder.model_b, to_code, _PICK_TOKENS),
            (coder.judge_model, to_code * _JUDGE_RATE, _JUDGE_TOKENS)):
        if not calls:
            continue
        cost = token_cost(model, tokens[0] * calls, tokens[1] * calls, prices)
        if cost is None:
            unpriced.add(str(model))
        else:
            expected += cost
    report: dict[str, Any] = {
        "dry_run": True, "claims": len(claims), "distinct_labels": len(labels),
        "decided_by_rule": len(by_rule), "already_coded": len(already), "to_code": to_code,
        "planned_calls": {"split": 2 * to_code, "pick": 2 * to_code,
                          "judge_estimated": round(to_code * _JUDGE_RATE)},
        "estimated_cost_usd": {"expected": round(expected, 4),
                               "high": round(expected * _HIGH_FACTOR, 4)},
    }
    if unpriced:
        report["unpriced_models"] = sorted(unpriced)
    return report


def _facet(label: str, code) -> CodedFacet:
    coded = code.status == "coded"
    return CodedFacet(label=label, concept_ids=list(code.concept_ids) if coded else [],
                      negated=code.negated, concept_type=code.concept_type,
                      status="coded" if coded else "uncoded", source="label",
                      coder_status=code.status)


def run_codes(store_dir: str | Path, coder, profile: Profile, vocabulary: Vocabulary, *,
              vocabulary_release: str | None = None, workers: int = 1,
              on_progress=None) -> dict[str, Any]:
    store = Path(store_dir)
    claims = [read_node(path) for path in active_claim_paths(store)]
    labels = _labels(claims)

    coded: dict[tuple[str, str], CodedFacet] = {}
    for_models: list[tuple[str, str]] = []
    for key in labels:
        decided = _rule(profile, vocabulary, *key)
        if decided is not None:
            coded[key] = decided
        else:
            for_models.append(key)

    failed: list[list[str]] = []
    disagreed: list[list[str]] = []
    errors: list[list[str]] = []
    statuses: Counter[str] = Counter()

    def code_one(key: tuple[str, str]):
        # One label that cannot be coded must not stop the others. A cost stop is
        # not an Exception, so it still ends the run.
        try:
            return key, coder.code(*key), None
        except Exception as exc:
            return key, None, f"{type(exc).__name__}: {exc}"

    # A cost stop raised in a worker surfaces here, from the iterator.
    with ThreadPoolExecutor(max_workers=max(1, int(workers))) as pool:
        # Each task runs in a copy of this context, so a meter set for this run
        # (a web run's budget) also meters the calls made on the worker threads.
        jobs = [(copy_context(), key) for key in for_models]     # copied here, not in the worker
        tasks = pool.map(lambda job: job[0].run(code_one, job[1]), jobs)
        for done, (key, code, error) in enumerate(tasks, 1):
            if on_progress is not None:
                on_progress({"phase": "code", "i": done, "n": len(for_models), "item": key[1][:60]})
            if code is None:
                errors.append([*key, error])
                code_status = "failed"
                coded[key] = CodedFacet(label=key[1], coder_status="failed")
            else:
                code_status = code.status
                coded[key] = _facet(key[1], code)
            statuses[code_status] += 1
            if code_status == "failed":
                failed.append(list(key))
            elif code_status == "disagreed":
                disagreed.append(list(key))

    def facet_for(claim, name: str) -> CodedFacet | None:
        value = getattr(claim, name)
        if value is None:
            return None
        if not value.label.strip():
            return CodedFacet(label=value.label)
        return coded[(name, value.label)].model_copy()

    drafts: dict[str, dict[str, CodedFacet | None]] = {
        claim.claim_id: {name: facet_for(claim, name) for name in FACETS} for claim in claims}

    # A non-use arm that names no drug is the absence of the other arm's drug.
    for facets in drafts.values():
        comparator, intervention = facets["comparator"], facets["intervention"]
        if (comparator is not None and not comparator.concept_ids and
                comparator.concept_type == "non_use" and intervention.concept_ids):
            facets["comparator"] = comparator.model_copy(update={
                "concept_ids": list(intervention.concept_ids), "negated": True,
                "status": "coded", "source": "context"})

    # A population named only by drug use takes the study's usual population.
    by_study: dict[str, Counter] = {}
    for claim in claims:
        population = drafts[claim.claim_id]["population"]
        if population.concept_ids and not population.negated:
            by_study.setdefault(claim.study_id, Counter())[tuple(population.concept_ids)] += 1
    inherited = 0
    for claim in claims:
        population = drafts[claim.claim_id]["population"]
        usual = by_study.get(claim.study_id)
        # Only a label that names no condition is filled in; one the models could
        # not code stays uncoded, so the failure shows.
        if (population.concept_ids or population.status == "coded" or not usual
                or population.coder_status != "unspecified"):
            continue
        concept_ids, count = usual.most_common(1)[0]
        if count / sum(usual.values()) >= _DOMINANT_SHARE:
            drafts[claim.claim_id]["population"] = population.model_copy(update={
                "concept_ids": list(concept_ids), "status": "coded", "source": "study"})
            inherited += 1

    fully = 0
    for claim in claims:
        facets = drafts[claim.claim_id]
        write_codes(store, StandardCodes(
            claim_id=claim.claim_id, study_id=claim.study_id,
            population=facets["population"], intervention=facets["intervention"],
            comparator=facets["comparator"], outcome=facets["outcome"],
            vocabulary_release=vocabulary_release,
            coder={"model_a": getattr(coder, "model_a", None),
                   "model_b": getattr(coder, "model_b", None),
                   "judge_model": getattr(coder, "judge_model", None)}))
        fully += all(facet is None or facet.status == "coded" for facet in facets.values())

    return {
        "claims": len(claims), "claims_fully_coded": fully,
        "distinct_labels": len(labels), "decided_by_rule": len(labels) - len(for_models),
        "label_results": dict(statuses), "labels_failed": sorted(failed),
        "labels_disagreed": sorted(disagreed), "label_errors": sorted(errors),
        "populations_inherited_from_study": inherited,
    }
