"""The synthesis step: questions, and the one estimate each study gives to each.

Reads the active claims with their standard codes (`standard_codes/`) and
estimate labels (`estimate_labels/`), places every finding in a question or a
bin, decides each ratio's direction, expresses it as index drug versus
comparator, and picks one estimate per study and question. Writes
`synthesis/synthesis.json`, which is all the dashboard's synthesis view needs.
Calls no model.
"""
from __future__ import annotations

import hashlib
import json
import os
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from living_evidence.tools.claims.curation import active_claim_paths
from living_evidence.tools.schema.mdio import read_node
from living_evidence.tools.synthesis.codes import read_codes
from living_evidence.tools.synthesis.direction import (
    DirectionInput, decide_direction, express_as_index, stated_orientation,
)
from living_evidence.tools.synthesis.grouping import BINS, Grouper, Placement
from living_evidence.tools.synthesis.labels import read_label, read_study_label
from living_evidence.tools.synthesis.measures import (
    RATIO_FAMILIES, is_subdistribution, measure_family,
)
from living_evidence.tools.synthesis.primary import Candidate, choose_primary
from living_evidence.tools.synthesis.profile import Profile
from living_evidence.tools.synthesis.vocabulary import Vocabulary

SYNTHESIS_FILE = Path("synthesis") / "synthesis.json"
_OUTCOME_TYPES = {
    "new": "new cancer", "cancer_death": "cancer death",
    "after_diagnosis:all_cause_death": "after diagnosis: death from any cause",
    "after_diagnosis:cancer_death": "after diagnosis: cancer death",
    "after_diagnosis:recurrence": "after diagnosis: recurrence or progression",
    "after_diagnosis:other": "after diagnosis: other outcomes",
}


def _studies(store: Path) -> dict[str, dict[str, Any]]:
    info: dict[str, dict[str, Any]] = {}
    for path in sorted((store / "studies").glob("s_*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        study_id = str(data.get("study_id") or path.stem)
        info[study_id] = {"study_id": study_id, "title": data.get("title"),
                          "year": data.get("year"),
                          "pmid": (data.get("identifiers") or {}).get("pmid")}
    return info


def _arm_pair(placement: Placement) -> frozenset[str] | None:
    if placement.intervention is None or placement.comparator is None:
        return None
    if "not_coded" in (placement.intervention.kind, placement.comparator.kind):
        return None
    return frozenset((placement.intervention.key, placement.comparator.key))


def _study_reference_class(store: Path, study_id: str,
                           label_to_class: dict[str, str]) -> str | None:
    """The class of the study's reference group, when its record names exactly one."""
    record = read_study_label(store, study_id)
    if record is None:
        return None
    labels = list(record.stated_references) or (
        [record.model_reference] if record.model_reference else [])
    classes = {label_to_class.get(label) for label in labels}
    return classes.pop() if len(classes) == 1 and None not in classes else None


def run_synthesis(store_dir: str | Path, profile: Profile,
                  vocabulary: Vocabulary, *, vocabulary_release: str | None = None) -> dict[str, Any]:
    store = Path(store_dir)
    grouper = Grouper(profile, vocabulary)
    studies = _studies(store)
    claims = [read_node(path) for path in active_claim_paths(store)]

    placements: dict[str, Placement] = {}
    for claim in claims:
        codes = read_codes(store, claim.claim_id)
        placements[claim.claim_id] = grouper.place(codes) if codes else Placement("not_coded")

    # What each study compares, and which class each of its arm labels belongs to.
    pairs: dict[str, set] = defaultdict(set)
    label_to_class: dict[str, dict[str, str]] = defaultdict(dict)
    sources: dict[str, Counter] = defaultdict(Counter)
    for claim in claims:
        placement = placements[claim.claim_id]
        if claim.rwe is not None and claim.rwe.data_source_name:
            sources[claim.study_id][claim.rwe.data_source_name] += 1
        if placement.intervention is not None:
            label_to_class[claim.study_id][claim.intervention.label] = placement.intervention.key
        if placement.comparator is not None and claim.comparator is not None:
            label_to_class[claim.study_id][claim.comparator.label] = placement.comparator.key
        is_ratio = claim.finding is not None and measure_family(claim.finding.effect) != "other"
        pair = _arm_pair(placement)
        if is_ratio and pair is not None:
            pairs[claim.study_id].add(pair)
    reference_class = {study_id: _study_reference_class(store, study_id, label_to_class[study_id])
                       for study_id in pairs}

    estimates: dict[str, dict[str, Any]] = {}
    bins: dict[str, list[str]] = {name: [] for name in (*BINS, "direction_unknown")}
    by_question: dict[tuple, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
    for claim in claims:
        placement = placements[claim.claim_id]
        finding = claim.finding
        numeric = finding is not None and finding.value is not None
        family = measure_family(finding.effect) if numeric else None
        label = read_label(store, claim.claim_id)
        record: dict[str, Any] = {
            "claim_id": claim.claim_id, "study_id": claim.study_id,
            "numeric": numeric, "family": family,
            "subdistribution": bool(numeric and is_subdistribution(finding.effect)),
            "reported": ({"effect": finding.effect, "value": finding.value, "interval": finding.ci}
                         if numeric else None),
            "in_words": (finding.direction if finding is not None and not numeric else None),
            "quote": finding.quote if finding is not None else None,
            "labels": {
                "population": claim.population.label, "intervention": claim.intervention.label,
                "comparator": claim.comparator.label if claim.comparator else None,
                "outcome": claim.outcome.label},
            "analysis": ({"analysis_type": label.analysis_type, "adjustment": label.adjustment,
                          "population_scope": label.population_scope,
                          "author_primary": label.author_primary,
                          "in_abstract": label.in_abstract, "reviewed": label.reviewed}
                         if label else None),
            "single_drug": placement.single_drug, "at_question_level": placement.at_question_level,
            "index_drug": None, "comparator_drug": None, "specific_outcome": None,
            "value": None, "interval": None, "inverted": None,
            "direction_source": None, "direction_reason": None, "bin": placement.bin,
        }
        if placement.outcome is not None:
            record["specific_outcome"] = placement.outcome.specific_label
        if placement.bin is not None:
            bins[placement.bin].append(claim.claim_id)
            estimates[claim.claim_id] = record
            continue

        index, other = ((placement.comparator, placement.intervention)
                        if placement.index_is_comparator
                        else (placement.intervention, placement.comparator))
        record["index_drug"], record["comparator_drug"] = index.specific_label, other.specific_label
        by_question[placement.question][claim.study_id].append(claim.claim_id)
        if numeric and family in RATIO_FAMILIES:
            statement = claim.estimate_attributes.comparison_direction
            reference = reference_class.get(claim.study_id)
            direction = decide_direction(DirectionInput(
                stated=stated_orientation(statement, claim.intervention.label,
                                          claim.comparator.label),
                label=label.orientation if label else None,
                states_comparison=bool((statement or "").strip()),
                has_comparator=True,
                intervention_is_index=placement.intervention.is_index,
                comparator_is_index=placement.comparator.is_index,
                study_single_comparison=len(pairs[claim.study_id]) == 1,
                study_reference_is_comparator=(
                    None if reference is None or reference not in (
                        placement.intervention.key, placement.comparator.key)
                    else reference == placement.comparator.key)))
            record["direction_source"], record["direction_reason"] = (
                direction.source, direction.reason)
            if direction.invert is None:
                bins["direction_unknown"].append(claim.claim_id)
            else:
                value, interval, problem = express_as_index(
                    finding.value, finding.ci, direction.invert)
                if problem:
                    record["direction_source"], record["direction_reason"] = "unknown", problem
                    bins["direction_unknown"].append(claim.claim_id)
                else:
                    record.update(value=value, interval=interval, inverted=direction.invert)
        estimates[claim.claim_id] = record

    labels = _labels(profile, placements)
    questions = []
    for key in sorted(by_question):
        population, index_class, comparator_class, outcome, outcome_type = key
        rows = []
        for study_id in sorted(by_question[key]):
            claim_ids = sorted(by_question[key][study_id])
            comparable = [c for c in claim_ids if estimates[c]["value"] is not None]
            pick = choose_primary([_candidate(estimates[c], read_label(store, c))
                                   for c in comparable])
            rows.append({
                **studies.get(study_id, {"study_id": study_id}),
                "data_source": (sources[study_id].most_common(1)[0][0]
                                if sources[study_id] else None),
                "primary": pick.claim_id if pick else None,
                "decided_by": pick.decided_by if pick else None,
                "single_drug_estimate": bool(pick and pick.single_drug_estimate),
                "secondary": [c for c in comparable if not pick or c != pick.claim_id],
                "other_measures": [c for c in claim_ids if estimates[c]["numeric"]
                                   and estimates[c]["family"] not in RATIO_FAMILIES],
                "direction_unknown": [c for c in claim_ids if estimates[c]["numeric"]
                                      and estimates[c]["family"] in RATIO_FAMILIES
                                      and estimates[c]["value"] is None],
                "in_words": [c for c in claim_ids if not estimates[c]["numeric"]],
            })
        questions.append({
            "id": "q_" + hashlib.sha256("|".join(key).encode("utf-8")).hexdigest()[:10],
            "key": {"population": population, "index_class": index_class,
                    "comparator_class": comparator_class, "outcome": outcome,
                    "outcome_type": outcome_type},
            "label": (f"{labels['population'].get(population, population)}: "
                      f"{labels['class'].get(index_class, index_class)} vs "
                      f"{labels['class'].get(comparator_class, comparator_class)}, "
                      f"{labels['outcome'].get(outcome, outcome)} "
                      f"({_OUTCOME_TYPES.get(outcome_type, outcome_type)})"),
            "n_studies": len(rows),
            "n_with_ratio": sum(row["primary"] is not None for row in rows),
            "studies": rows,
        })

    in_questions = sum(len(ids) for per_study in by_question.values() for ids in per_study.values())
    result = {
        "generated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "profile": {"name": profile.name, "title": profile.title, "index": profile.index.label,
                    "rollups": [r.model_dump() for r in profile.drugs.rollups]},
        "vocabulary_release": vocabulary_release,
        "labels": {**labels, "outcome_type": _OUTCOME_TYPES},
        "composites": {c.key: {"definition": c.definition, "per_study": c.per_study,
                               "reviewed": c.reviewed} for c in profile.outcomes.composites},
        "questions": questions,
        "estimates": estimates,
        "bins": {name: sorted(ids) for name, ids in bins.items()},
        "counts": {
            "findings": len(claims),
            "studies": len({c.study_id for c in claims}),
            "in_questions": in_questions,
            "questions": len(questions),
            "multi_study_questions": sum(q["n_studies"] > 1 for q in questions),
            "questions_with_two_ratios": sum(q["n_with_ratio"] > 1 for q in questions),
            "binned": {name: len(ids) for name, ids in bins.items()},
            "direction": dict(Counter(e["direction_source"] for e in estimates.values()
                                      if e["direction_source"])),
        },
    }
    target = store / SYNTHESIS_FILE
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")
    tmp.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, target)
    return result


def _candidate(estimate: dict[str, Any], label) -> Candidate:
    return Candidate(
        claim_id=estimate["claim_id"],
        at_question_level=estimate["at_question_level"], single_drug=estimate["single_drug"],
        analysis_type=label.analysis_type if label else "unclear",
        population_scope=label.population_scope if label else "unclear",
        adjustment=label.adjustment if label else "unclear",
        author_primary=label.author_primary if label else None,
        in_abstract=label.in_abstract if label else None,
        position=label.position if label else None)


def _labels(profile: Profile, placements: dict[str, Placement]) -> dict[str, dict[str, str]]:
    """Display names for every key that appears in a question."""
    population = {g.key: g.label for g in (*profile.populations, profile.population_other)}
    classes: dict[str, str] = {}
    outcomes: dict[str, str] = {}
    for placement in placements.values():
        for arm in (placement.intervention, placement.comparator):
            if arm is not None:
                classes[arm.key] = arm.label
        if placement.outcome is not None:
            outcomes[placement.outcome.key] = placement.outcome.label
    return {"population": population, "class": classes, "outcome": outcomes}
