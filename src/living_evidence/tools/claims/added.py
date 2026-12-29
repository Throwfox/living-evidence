"""Findings a person adds because the extraction missed them.

Such a finding is saved like any other, marked `added_by_hand`, and goes through the same
later steps. It must carry its source passage: the sentence of the abstract or of the stored
full text it was read from, which has to stand there and to print its numbers. What was
added is also kept with the other review decisions in reviews/<slug>.json, under the study's
PMID or DOI, so extracting the study again does not lose it.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from living_evidence.tools.claims.curation import active_claims_dir
from living_evidence.tools.file_memory import shared_node
from living_evidence.tools.schema.mdio import read_node, write_node

SECTION = "added_findings"
MEASURES = {"HR": "Hazard ratio", "OR": "Odds ratio", "RR": "Risk ratio", "IRR": "Rate ratio",
            "SHR": "Subdistribution hazard ratio", "Risk difference": "Risk difference",
            "Rate difference": "Rate difference", "Mean difference": "Mean difference"}
MIN_PASSAGE, MAX_PASSAGE = 25, 1500
_LABELS = {"outcome": "Say which outcome this is.", "intervention": "Say which drug was studied.",
           "comparator": "Say what it was compared with.", "population": "Say which population this is."}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _records(store: Path) -> dict[str, dict]:
    from living_evidence.tools.review.abstract import _read
    try:
        found = _read(store).get(SECTION)
    except (OSError, ValueError):
        return {}
    return dict(found) if isinstance(found, dict) else {}


def _study(store: Path, study_id: str):
    path = store / "studies" / f"{study_id}.json"
    if "/" in study_id or not path.is_file():
        raise ValueError(f"no such study in this project: {study_id}")
    return read_node(path)


def _heading_before(text: str, at: int) -> str | None:
    from living_evidence.tools.extract.chunks import text_blocks
    sections = [block.section for block in text_blocks(text) if block.start_char <= at]
    return (sections[-1] or "").lstrip("# ").strip("* ") or None if sections else None


def find_passage(store_dir, study, passage: str | None) -> dict[str, Any]:
    """Where a passage stands: in the title, the abstract or the stored full text, with the
    words as they are there. ValueError when it stands in none of them."""
    from living_evidence.tools.extract.chunks import source_quote_matches
    from living_evidence.tools.pipeline.extract_run import local_fulltext
    passage = " ".join((passage or "").split()).strip("“”\"")
    if not passage:
        raise ValueError("A finding added by hand needs its source passage: the sentence of the abstract or "
                         "the full text that gives the number.")
    if len(passage) < MIN_PASSAGE:
        raise ValueError("Give the whole sentence of the abstract or the full text, not only the number.")
    if len(passage) > MAX_PASSAGE:
        raise ValueError(f"The passage is too long. Give only the sentence with the number (at most {MAX_PASSAGE:,} characters).")
    full = local_fulltext(Path(store_dir) / "fulltext", study.study_id, study=study)
    for place, text in (("title", study.title), ("abstract", study.body), ("full text", full)):
        if text and (found := source_quote_matches(text, passage)):
            start, end = found[-1] if place == "full text" else found[0]
            return {"place": place, "passage": text[start:end], "start": start, "end": end,
                    "section": _heading_before(text, start) if place == "full text" else place.capitalize(),
                    "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest()}
    raise ValueError("This passage is not in the abstract or the stored full text of this study. Copy the sentence "
                     "exactly as it stands there.")


def _prints(passage: str, value: float) -> bool:
    from living_evidence.tools.fidelity.numbers import same_number
    tokens = re.findall(r"(?<![\w.])[-−–]?(?:\d+(?:[.·]\d+)?|[.·]\d+)", re.sub(r"(?<=[\d%])\s*[-–−]\s*(?=[\d.·])", " ", passage))
    printed = [re.sub(r"^(-?)\.", r"\g<1>0.", re.sub(r"^[−–]", "-", token).replace("·", ".")) for token in tokens]
    # A bound printed after a dash loses its sign above; its size is what must be there.
    return any(same_number(token, v, percent="%" in passage) for token in printed for v in (value, abs(value)))


def _checked(fields: dict[str, Any]) -> dict[str, Any]:
    """The fields as they are saved. ValueError, in words, for the first that cannot be."""
    from living_evidence.tools.mismatch.effect_measures import resolve_effect_measure
    out = {name: " ".join(str(fields.get(name) or "").split()) or None for name in
           ("effect", *_LABELS, "time_frame", "analysis", "data_source", "adjustment", "note")}
    for name, message in _LABELS.items():
        if not out[name]:
            raise ValueError(message)
    measure = resolve_effect_measure(out["effect"])
    if measure is None or measure.scale not in ("ratio", "difference"):
        raise ValueError(f"Choose the measure: {', '.join(MEASURES)}.")
    numbers = {}
    for name in ("value", "low", "high"):
        number = fields.get(name)
        try:
            numbers[name] = None if number in (None, "") else float(number)
        except (TypeError, ValueError):
            raise ValueError(f"“{number}” is not a number.") from None
    if numbers["value"] is None or not math.isfinite(numbers["value"]):
        raise ValueError("Give the value of the result.")
    if (numbers["low"] is None) != (numbers["high"] is None):
        raise ValueError("Give both ends of the interval, or neither.")
    if measure.scale == "ratio" and any(n is not None and n <= 0 for n in numbers.values()):
        raise ValueError("A ratio and its interval are above 0.")
    if numbers["low"] is not None and not numbers["low"] <= numbers["value"] <= numbers["high"]:
        raise ValueError("The value must lie between the two ends of its interval.")
    return {**out, **numbers}


def _agreed(claims: list) -> dict[str, Any]:
    """The study's own details that all its extracted findings give in the same words."""
    from living_evidence.tools.schema.models import RWEMethods
    blocks = [c.rwe.model_dump() for c in claims if c.rwe is not None and c.added_by_hand is None]
    names = ("data_source_name", "data_source_region", "study_period", "comparator_type", "design_features",
             "confounding_adjustment_method", "analytic_method", "confounders")
    return {name: blocks[0][name] for name in names if name in RWEMethods.model_fields and blocks
            and blocks[0][name] and all(b[name] == blocks[0][name] for b in blocks)}


def _build(study, entry: dict[str, Any], claims: list, claim_id: str):
    """The finding a record describes."""
    from living_evidence.tools.claim_policy import assess_claim_content_parts
    from living_evidence.tools.claims.hierarchy import attach_hierarchy
    from living_evidence.tools.extract.claims import _default_frame
    from living_evidence.tools.review.identity import claim_content_key
    from living_evidence.tools.schema.models import (
        AddedByHand, Claim, ClaimRelevance, EstimateAttributes, EvidenceSpan, Facet, Finding, Provenance, RWEMethods)
    facets = {name: Facet(label=entry[name], confidence=1.0) for name in _LABELS}
    finding = Finding(effect=entry["effect"], value=entry["value"], quote=entry["passage"],
                      ci=None if entry["low"] is None else [entry["low"], entry["high"]])
    details = _agreed(claims)
    details.update({name: entry[key] for name, key in (("data_source_name", "data_source"),
                                                       ("confounding_adjustment_method", "adjustment")) if entry.get(key)})
    claim = Claim(
        claim_id=claim_id, study_id=study.study_id, frame=_default_frame(study.study_type), **facets, finding=finding,
        estimate_attributes=EstimateAttributes(
            analysis_id=entry.get("analysis"), time_frame=entry.get("time_frame"), outcome_measure=entry["effect"],
            comparison_direction=f"{entry['intervention']} vs {entry['comparator']}"),
        rwe=RWEMethods(**details) if details else None,
        provenance=Provenance(fetched="full-text" if entry["place"] == "full text" else "abstract"),
        content_key=claim_content_key(entry["study"], facets["outcome"], facets["intervention"], facets["comparator"],
                                      facets["population"]),
        relevance=ClaimRelevance(disposition="protocol_specific", reason="added by hand", method="human",
                                 decided_at=entry["at"], human_adjudicated=True),
        content_assessment=assess_claim_content_parts(
            population=facets["population"], intervention=facets["intervention"], outcome=facets["outcome"], finding=finding),
        evidence=[EvidenceSpan(field="finding", quote=entry["passage"], chunk_id="added-by-hand", section=entry.get("section"),
                               document_sha256=entry["sha256"], start_char=entry["start"], end_char=entry["end"], valid=True)],
        added_by_hand=AddedByHand(at=entry["at"], place=entry["place"], note=entry.get("note")))
    return attach_hierarchy(claim, study_key=entry["study"])


def _of_study(store: Path, study_id: str) -> list:
    """The findings of a study: those in use and those set aside as repeats."""
    from living_evidence.tools.claims.repeats_store import set_aside_claims
    from living_evidence.tools.fidelity.run import claims_by_study
    return [*claims_by_study(store).get(study_id, []), *set_aside_claims(store, study_id)]


def add_finding(store_dir, study_id: str, *, passage: str | None, now: str | None = None, **fields) -> dict[str, Any]:
    """Save one finding by hand. `fields`: effect, value, low, high, outcome, intervention,
    comparator, population, and if known time_frame, analysis, data_source, adjustment, note.
    The ratio is the intervention relative to the comparator."""
    from living_evidence.tools.claims.repeats import compare
    from living_evidence.tools.claims.repeats_store import _relink
    from living_evidence.tools.fidelity.run import refresh_studies
    from living_evidence.tools.review.abstract import review_key
    from living_evidence.tools.review.screening import _save
    store = Path(store_dir)
    if active_claims_dir(store) != store / "claims":
        raise ValueError("this project works from a curated set of findings; none can be added to it")
    study = _study(store, study_id)
    found = find_passage(store, study, passage)
    entry = _checked(fields)
    for name in ("value", "low", "high"):
        if entry[name] is not None and not _prints(found["passage"], entry[name]):
            raise ValueError(f"The passage does not print {entry[name]:g}. Check the number, or give the sentence that has it.")
    entry = {"study": review_key(study), "title": study.title, "at": now or _now(), **found, **entry}
    seed = json.dumps([entry[name] for name in ("study", *_LABELS, "effect", "value", "low", "high", "time_frame", "analysis")])
    claim_id = "c_" + hashlib.sha1(("added by hand|" + seed).encode()).hexdigest()[:10]
    present = _of_study(store, study_id)
    claim = _build(study, entry, present, claim_id)
    for other in present:
        match = compare(other, claim)
        same = (other.finding and (other.finding.value, other.finding.ci) == (claim.finding.value, claim.finding.ci))
        if other.claim_id == claim_id or (match and (same or match.kind in ("repeat", "rounded", "no_interval"))):
            raise ValueError("This result is already among the study's findings: "
                             f"{other.finding.effect or ''} {other.finding.value:g}, {other.outcome.label}.")
    _save(store, SECTION, {**_records(store), claim_id: entry})        # first: a stop here loses nothing
    write_node(claim, store / "claims" / f"{claim_id}.json")
    _relink(store, {study_id})
    refresh_studies(store, [study_id])
    return {"claim_id": claim_id, "study_id": study_id, "place": entry["place"], "section": entry.get("section"),
            "passage": entry["passage"]}


def remove_added(store_dir, claim_id: str) -> dict[str, Any]:
    """Take a finding added by hand out again. Extracted findings cannot be removed here."""
    from living_evidence.tools.claims.repeats_store import REPEATS_DIR, _relink, _write_record, read_record
    from living_evidence.tools.fidelity.run import refresh_studies
    from living_evidence.tools.review.screening import _save
    store, records = Path(store_dir), _records(Path(store_dir))
    path = next((p for folder in ("claims", REPEATS_DIR) if claim_id.replace("_", "").isalnum()
                 and (p := store / folder / f"{claim_id}.json").is_file()), None)
    claim = read_node(path) if path else None
    if claim_id not in records and (claim is None or claim.added_by_hand is None):
        raise ValueError("only a finding that was added by hand can be removed")
    records.pop(claim_id, None)
    _save(store, SECTION, records)
    if claim is None:
        return {"removed": claim_id, "study_id": None}
    path.unlink()
    record = read_record(store)
    if any(o["claim_id"] == claim_id for others in record["kept"].values() for o in others):
        record["kept"] = {keep: left for keep, others in record["kept"].items()
                          if (left := [o for o in others if o["claim_id"] != claim_id])}
        _write_record(store, record)
    _relink(store, {claim.study_id})
    refresh_studies(store, [claim.study_id])
    return {"removed": claim_id, "study_id": claim.study_id}


def put_back_added(store_dir, study_ids=None) -> int:
    """Write the recorded findings that are not there: after a study was extracted again, or
    after review decisions came from another copy of the project. Returns how many."""
    from living_evidence.tools.claims.repeats_store import REPEATS_DIR, _relink
    from living_evidence.tools.review.abstract import review_key
    store, records = Path(store_dir), _records(Path(store_dir))
    if not records or active_claims_dir(store) != store / "claims":
        return 0
    wanted: dict[str, list[tuple[str, dict]]] = {}
    for claim_id, entry in records.items():
        if not any((store / folder / f"{claim_id}.json").is_file() for folder in ("claims", REPEATS_DIR)):
            wanted.setdefault(str(entry.get("study")), []).append((claim_id, entry))
    written, touched = 0, set()
    for path in sorted((store / "studies").glob("s_*.json")) if wanted else []:
        if study_ids is not None and path.stem not in study_ids:
            continue
        try:
            study = shared_node(path)
        except (OSError, ValueError):
            continue
        for claim_id, entry in wanted.get(review_key(study), []):
            (store / "claims").mkdir(exist_ok=True)
            write_node(_build(study, entry, _of_study(store, study.study_id), claim_id), store / "claims" / f"{claim_id}.json")
            written += 1
            touched.add(study.study_id)
    if touched:
        _relink(store, touched)
    return written


def added_findings(store_dir) -> list[dict[str, Any]]:
    """What was added by hand, newest first, each with its study here."""
    from living_evidence.tools.review.abstract import review_key
    store, records = Path(store_dir), _records(Path(store_dir))
    if not records:
        return []
    here = {}
    for path in sorted((store / "studies").glob("s_*.json")):
        try:
            study = shared_node(path)
        except (OSError, ValueError):
            continue
        here[review_key(study)] = study.study_id
    return sorted(({"claim_id": claim_id, "study_id": here.get(entry.get("study")), **{
        k: v for k, v in entry.items() if k not in ("sha256", "start", "end")}} for claim_id, entry in records.items()),
        key=lambda e: e.get("at") or "", reverse=True)
