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
import re
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from living_evidence.tools.claims.curation import active_claim_paths
from living_evidence.tools.file_memory import content_digest
from living_evidence.tools.review.terms import (
    decisions_digest, read_term_decisions, with_term_decisions)
from living_evidence.tools.schema.mdio import read_node
from living_evidence.tools.synthesis.codes import CODES_DIR, read_codes
from living_evidence.tools.synthesis.direction import (
    DirectionInput, decide_direction, express_as_index, stated_orientation, wording_orientation,
)
from living_evidence.tools.synthesis.grouping import (
    BINS, DRUG_NOT_SPECIFIED, GROUPING_RULES, SEVERAL_DRUGS, Grouper, Placement,
)
from living_evidence.tools.synthesis.label_run import label_is_current
from living_evidence.tools.synthesis.labels import LABELS_DIR, read_label, read_study_label
from living_evidence.tools.synthesis.measures import (
    RATIO_FAMILIES, invert_ratio, is_subdistribution, is_unadjusted, measure_family,
)
from living_evidence.tools.synthesis.primary import Candidate, choose_primary
from living_evidence.tools.synthesis.profile import Profile
from living_evidence.tools.synthesis.vocabulary import Vocabulary

SYNTHESIS_FILE = Path("synthesis") / "synthesis.json"


_TABLE = re.compile(r"\b(Table\s+(?:[A-Z]?\d+[A-Za-z]?|[IVX]+))\b", re.IGNORECASE)


def _source(claim) -> tuple[str | None, str | None]:
    """(section, table) the finding's number was quoted from, when known."""
    span = next((item for item in (claim.evidence or []) if item.field == "finding"), None)
    section = None
    if span is not None and span.section:
        lines = [line.strip().lstrip("#").strip() for line in span.section.splitlines()]
        section = next((line for line in reversed(lines) if line), None)
    table = None
    for text in (section, span.quote if span else None,
                 claim.finding.quote if claim.finding else None):
        match = _TABLE.search(text or "")
        if match:
            table = "Table" + re.sub(r"\s+", " ", match.group(1))[5:]   # keeps "Table IV" as is
            break
    return section, table


class NothingCoded(ValueError):
    """No finding has standard codes that match its present labels."""
# Questions at four levels of detail: drug class or single drug, by outcome group
# or specific outcome. The first is the default view. By single drug, findings of
# the class as a whole and of several index drugs have questions of their own.
LEVELS = ("class|group", "drug|group", "class|specific", "drug|specific")
_OUTCOME_TYPES = {
    "new": "new cancer", "cancer_death": "cancer death",
    "composite": "combined with other outcomes",
    "composite_death": "death, several causes combined",
    "benign_or_malignant": "benign and malignant together",
    "after_diagnosis:all_cause_death": "after diagnosis: death from any cause",
    "after_diagnosis:progression_or_death": "after diagnosis: progression or death",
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


def _clear_references(claims: list, placements: dict[str, Placement],
                      labels: dict[str, Any]) -> dict[tuple[str, frozenset], set[str]]:
    """(study, comparison) -> the reference groups of its ratios whose own wording is clear."""
    found: dict[tuple[str, frozenset], set[str]] = defaultdict(set)
    for claim in claims:
        placement, label = placements[claim.claim_id], labels.get(claim.claim_id)
        pair = _arm_pair(placement)
        if (pair is None or len(pair) != 2 or claim.finding is None or claim.finding.value is None
                or measure_family(claim.finding.effect) == "other"):
            continue
        orientation, _ = wording_orientation(
            stated_orientation(claim.estimate_attributes.comparison_direction,
                               claim.intervention.label, claim.comparator.label),
            label.orientation if label else None)
        if orientation:
            found[claim.study_id, pair].add(
                (placement.comparator if orientation == "as_listed" else placement.intervention).key)
    return found


def input_fingerprints(store_dir: str | Path) -> dict[str, str]:
    """One digest per kind of input the synthesis is built from: the active
    findings, their codes and their labels, the rules that group them, and what a
    person decided about terms. Content only, so copying or
    importing a store, which rewrites every file, changes none of them."""
    root = str(Path(store_dir))
    start = len(root) + 1

    def digest(paths) -> str:
        total = hashlib.sha256()
        for path in sorted(map(str, paths)):       # all under `root`, so sorted as below it
            try:
                content = content_digest(path)
            except OSError:
                continue
            total.update(path[start:].encode("utf-8") + b"\0")
            total.update(content)
        return total.hexdigest()

    store, decisions = Path(store_dir), read_term_decisions(store_dir)
    return {"findings": digest(active_claim_paths(store)),
            "codes": digest((store / CODES_DIR).glob("*.json")),
            "labels": digest((store / LABELS_DIR).rglob("*.json")),
            "rules": GROUPING_RULES,
            # Named only when there are any, so earlier question groups stay current.
            **({"decisions": decisions_digest(decisions)} if decisions else {})}


def run_synthesis(store_dir: str | Path, profile: Profile,
                  vocabulary: Vocabulary, *, vocabulary_release: str | None = None) -> dict[str, Any]:
    store = Path(store_dir)
    inputs = input_fingerprints(store)
    grouper = Grouper(profile, vocabulary)
    studies = _studies(store)
    claims = [read_node(path) for path in active_claim_paths(store)]

    decisions = read_term_decisions(store)
    placements: dict[str, Placement] = {}
    stale_codes = coded = 0
    for claim in claims:
        codes = read_codes(store, claim.claim_id)
        if codes is not None and not _codes_match(codes, claim):
            stale_codes += 1              # coded for labels the claim no longer has
            codes = None
        codes = with_term_decisions(codes, decisions)
        placements[claim.claim_id] = (
            grouper.place(codes, claim.population.quote) if codes else Placement("not_coded"))
        coded += codes is not None
    if not coded:
        raise NothingCoded(
            "no finding has standard terms yet (or they were made for wording it no longer has): "
            "run `standardize-terms` first; `standardize-terms --dry-run` shows what it would cost")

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

    fresh: dict[str, Any] = {}
    stale_labels = 0
    for claim in claims:
        label = read_label(store, claim.claim_id)
        if label is not None and not label_is_current(label, claim):
            stale_labels += 1             # made for an earlier version of this finding
            label = None
        if label is not None and claim.finding is not None and is_unadjusted(claim.finding.effect):
            label = label.model_copy(update={"adjustment": "unadjusted"})     # its name says so
        fresh[claim.claim_id] = label
    clear = _clear_references(claims, placements, fresh)

    estimates: dict[str, dict[str, Any]] = {}
    bins: dict[str, list[str]] = {name: [] for name in (*BINS, "direction_unknown",
                                                        "invalid_value")}
    placed: list[tuple[str, str, Placement]] = []
    for claim in claims:
        placement = placements[claim.claim_id]
        finding = claim.finding
        numeric = finding is not None and finding.value is not None
        family = measure_family(finding.effect) if numeric else None
        label = fresh[claim.claim_id]
        record: dict[str, Any] = {
            "claim_id": claim.claim_id, "study_id": claim.study_id,
            "numeric": numeric, "family": family,
            "subdistribution": bool(numeric and is_subdistribution(finding.effect)),
            "reported": ({"effect": finding.effect, "value": finding.value, "interval": finding.ci}
                         if numeric else None),
            "in_words": (finding.direction if finding is not None and not numeric else None),
            "quote": finding.quote if finding is not None else None,
            "section": None, "table": None, "source_quote": None,
            "pmid": studies.get(claim.study_id, {}).get("pmid"),
            "labels": {
                "population": claim.population.label, "intervention": claim.intervention.label,
                "comparator": claim.comparator.label if claim.comparator else None,
                "outcome": claim.outcome.label},
            "analysis": ({"analysis_type": label.analysis_type, "adjustment": label.adjustment,
                          "population_scope": label.population_scope,
                          "author_primary": label.author_primary,
                          "in_abstract": label.in_abstract, "reviewed": label.reviewed}
                         if label else None),
            "population_basis": placement.population_basis,
            "single_drug": placement.single_drug, "at_question_level": placement.at_question_level,
            "index_drug": None, "comparator_drug": None, "specific_outcome": None,
            "value": None, "interval": None, "inverted": None, "invalid_value": False,
            "direction_source": None, "direction_reason": None, "bin": placement.bin,
        }
        record["section"], record["table"] = _source(claim)
        span = next((item for item in (claim.evidence or []) if item.field == "finding"), None)
        record["source_quote"] = span.quote if span is not None else None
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
        placed.append((claim.claim_id, claim.study_id, placement))
        if numeric and family in RATIO_FAMILIES and invert_ratio(finding.value, finding.ci)[0] is None:
            # Zero or below cannot be a ratio, whichever way round it was reported.
            record["invalid_value"] = True
            bins["invalid_value"].append(claim.claim_id)
        elif numeric and family in RATIO_FAMILIES:
            statement = claim.estimate_attributes.comparison_direction
            reference = reference_class.get(claim.study_id)
            others = clear.get((claim.study_id, _arm_pair(placement)), set())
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
                    else reference == placement.comparator.key),
                others_reference_is_comparator=(
                    placement.comparator.key in others if len(others) == 1 else None)))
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
    outcome_types = {**_OUTCOME_TYPES, **profile.outcomes.type_labels}
    labels["outcome_type"] = outcome_types
    context = _Context(estimates, fresh, studies, sources, labels)
    levels = {level: _questions(level, placed, context) for level in LEVELS}
    questions = levels[LEVELS[0]]

    in_questions = len(placed)
    result = {
        "generated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "profile": {"name": profile.name, "title": profile.title, "index": profile.index.label,
                    "rollups": [r.model_dump() for r in profile.drugs.rollups]},
        "vocabulary_release": vocabulary_release,
        "inputs": inputs,
        "labels": {**labels, "bins": ({"benign_or_precursor": profile.outcomes.near_scope_label}
                                      if profile.outcomes.near_scope_label else {})},
        "composites": _composites(profile, labels["outcome"]),
        "questions": questions,
        "levels": levels,
        "estimates": estimates,
        "bins": {name: sorted(ids) for name, ids in bins.items()},
        "counts": {
            "findings": len(claims),
            "studies": len({c.study_id for c in claims}),
            "in_questions": in_questions,
            "questions": len(questions),
            "multi_study_questions": sum(q["n_studies"] > 1 for q in questions),
            # Two studies with the same kind of ratio: HR, RR, OR and IRR are never compared.
            "questions_with_two_ratios": sum(any(n > 1 for n in q["by_family"].values())
                                             for q in questions),
            "stale_codes": stale_codes, "stale_labels": stale_labels,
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


def _composites(profile: Profile, outcomes: dict[str, str]) -> dict[str, dict[str, Any]]:
    """What the reader is told about each outcome that groups several."""
    notes = {c.key: {"definition": c.definition, "per_study": c.per_study, "reviewed": c.reviewed}
             for c in profile.outcomes.composites}
    for key in outcomes:
        if key.startswith(("composite:", "benign_or_malignant:")):
            notes[key] = {"definition": "What is counted besides the outcome named here differs "
                                        "between studies; each study's own wording is shown.",
                          "per_study": {}, "reviewed": True, "own_wording": True}
    return notes


def _codes_match(codes, claim) -> bool:
    """True when the codes were made for the labels the claim has now."""
    for coded, facet in ((codes.population, claim.population),
                         (codes.intervention, claim.intervention),
                         (codes.comparator, claim.comparator), (codes.outcome, claim.outcome)):
        if (coded is None) != (facet is None):
            return False
        if coded is not None and coded.label != facet.label:
            return False
    return True


class _Context:
    """What every level of questions is built from."""

    def __init__(self, estimates, labels_by_claim, studies, sources, names):
        self.estimates, self.labels_by_claim = estimates, labels_by_claim
        self.studies, self.sources, self.names = studies, sources, names


def _question_key(placement: Placement, level: str) -> tuple[tuple, bool, bool, bool]:
    """(question key, estimate at the question's own level, narrower by drug,
    narrower by outcome) for one placed finding at one level of detail."""
    drugs, outcomes = level.split("|")
    population, index_key, other_key, outcome_key, outcome_type = placement.question
    index, other = ((placement.comparator, placement.intervention) if placement.index_is_comparator
                    else (placement.intervention, placement.comparator))
    narrower_drug = bool(index.specific or other.specific)
    narrower_outcome = placement.outcome.specific is not None
    if drugs == "drug":
        index_key = (f"drug:{index.drug}" if index.drug else
                     {"several": SEVERAL_DRUGS, "unspecified": DRUG_NOT_SPECIFIED}.get(
                         index.exposure, index_key))
        other_key = f"drug:{other.drug}" if other.drug else other_key
        narrower_drug = False
    if outcomes == "specific":
        if narrower_outcome:
            outcome_key = f"concept:{placement.outcome.specific}"
        narrower_outcome = False
    return ((population, index_key, other_key, outcome_key, outcome_type),
            not (narrower_drug or narrower_outcome), narrower_drug, narrower_outcome)


def _questions(level: str, placed: list[tuple[str, str, Placement]],
               ctx: _Context) -> list[dict[str, Any]]:
    """The questions at one level: per study, one pick for each kind of ratio."""
    estimates = ctx.estimates
    by_question: dict[tuple, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
    scope: dict[str, tuple[bool, bool, bool]] = {}
    for claim_id, study_id, placement in placed:
        key, at_level, narrower_drug, narrower_outcome = _question_key(placement, level)
        by_question[key][study_id].append(claim_id)
        scope[claim_id] = (at_level, narrower_drug, narrower_outcome)
    names = ctx.names
    questions = []
    for key in sorted(by_question):
        population, index_class, comparator_class, outcome, outcome_type = key
        rows = []
        for study_id in sorted(by_question[key]):
            claim_ids = sorted(by_question[key][study_id])
            picks = []
            for family in RATIO_FAMILIES:
                comparable = [c for c in claim_ids if estimates[c]["value"] is not None
                              and estimates[c]["family"] == family]
                if not comparable:
                    continue
                pick = choose_primary([
                    _candidate(estimates[c], ctx.labels_by_claim.get(c), *scope[c][:2])
                    for c in comparable])
                picks.append({
                    "family": family, "primary": pick.claim_id, "decided_by": pick.decided_by,
                    "single_drug_estimate": pick.single_drug_estimate,
                    "narrower_outcome": (estimates[pick.claim_id]["specific_outcome"]
                                         if scope[pick.claim_id][2] else None),
                    "secondary": [c for c in comparable if c != pick.claim_id],
                })
            rows.append({
                **ctx.studies.get(study_id, {"study_id": study_id}),
                "data_source": (ctx.sources[study_id].most_common(1)[0][0]
                                if ctx.sources[study_id] else None),
                "picks": picks,
                "other_measures": [c for c in claim_ids if estimates[c]["numeric"]
                                   and estimates[c]["family"] not in RATIO_FAMILIES],
                "direction_unknown": [c for c in claim_ids if estimates[c]["numeric"]
                                      and estimates[c]["family"] in RATIO_FAMILIES
                                      and estimates[c]["value"] is None
                                      and not estimates[c]["invalid_value"]],
                "invalid_value": [c for c in claim_ids if estimates[c]["invalid_value"]],
                "in_words": [c for c in claim_ids if not estimates[c]["numeric"]],
            })
        by_family = Counter(pick["family"] for row in rows for pick in row["picks"])
        seed = "|".join(key) if level == LEVELS[0] else level + "|" + "|".join(key)
        questions.append({
            "id": "q_" + hashlib.sha256(seed.encode("utf-8")).hexdigest()[:10],
            "key": {"population": population, "index_class": index_class,
                    "comparator_class": comparator_class, "outcome": outcome,
                    "outcome_type": outcome_type},
            "label": (f"{names['population'].get(population, population)}: "
                      f"{names['class'].get(index_class, index_class)} vs "
                      f"{names['class'].get(comparator_class, comparator_class)}, "
                      f"{names['outcome'].get(outcome, outcome)} "
                      f"({names['outcome_type'].get(outcome_type, outcome_type)})"),
            "n_studies": len(rows),
            "n_with_ratio": sum(bool(row["picks"]) for row in rows),
            "by_family": {family: by_family[family] for family in RATIO_FAMILIES
                          if by_family[family]},
            "studies": rows,
        })
    return questions


def _candidate(estimate: dict[str, Any], label, at_question_level: bool,
               single_drug: bool) -> Candidate:
    return Candidate(
        claim_id=estimate["claim_id"],
        at_question_level=at_question_level, single_drug=single_drug,
        analysis_type=label.analysis_type if label else "unclear",
        population_scope=label.population_scope if label else "unclear",
        adjustment=label.adjustment if label else "unclear",
        author_primary=label.author_primary if label else None,
        in_abstract=label.in_abstract if label else None,
        position=label.position if label else None)


def _labels(profile: Profile, placements: dict[str, Placement]) -> dict[str, dict[str, str]]:
    """Display names for every key that appears in a question."""
    population = {g.key: g.label for g in (*profile.populations, profile.population_other)}
    population["not_coded"] = "Not coded"
    classes = {DRUG_NOT_SPECIFIED: f"{profile.index.label}, drug not specified",
               SEVERAL_DRUGS: f"Several {profile.index.label}s combined"}
    outcomes: dict[str, str] = {}
    for placement in placements.values():
        for arm in (placement.intervention, placement.comparator):
            if arm is not None:
                classes[arm.key] = arm.label
                if arm.drug:
                    classes[f"drug:{arm.drug}"] = arm.drug
        if placement.outcome is not None:
            outcomes[placement.outcome.key] = placement.outcome.label
            if placement.outcome.specific is not None:
                outcomes[f"concept:{placement.outcome.specific}"] = (
                    placement.outcome.specific_label or str(placement.outcome.specific))
    return {"population": population, "class": classes, "outcome": outcomes}
