"""What Extract saved, arranged for a person to read: per study its full text, its
findings and what it cost; per finding the number and the place it was read. Reads the
project only."""
from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from datetime import datetime, timezone
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Any

from living_evidence.tools.claims.curation import active_claim_paths
from living_evidence.tools.claims.repeats import place
from living_evidence.tools.schema.mdio import read_node

SOURCE_TEXT = {"pmc": "found online: PubMed Central", "doi_oa": "found online: publisher's open copy",
               "manual_pdf_ingest": "uploaded PDF"}
_STAMP = re.compile(r"-(\d{8}T\d{6})Z-")
_VERSION_PATH = re.compile(r"/versions/(s_[^/]+)/")
_NUMBER = re.compile(r"\d*\.\d+|\d+")


# --- costs ---------------------------------------------------------------------------------

def import_time(store_dir) -> str | None:
    """When this project was last filled from a shared bundle: earlier runs, and their
    cost, were made elsewhere and are not in this project's spend."""
    from living_evidence.tools.state.io import load_state, state_path
    if not state_path(store_dir).exists():
        return None
    times = [c.timestamp for c in load_state(store_dir).checkpoints
             if (c.config or {}).get("reason") == "checkpoint-bundle-import"]
    return max(times, default=None)


def _cost(entry: dict) -> tuple[float, int]:
    """(cost, calls with no usage saved) of one traced call. A retried call lists every
    attempt, the last included, so its own usage is not added to theirs."""
    if entry.get("checkpoint_reused") or entry.get("backend") == "local":
        return 0.0, 0
    attempts = entry.get("attempt_history") or [entry]
    costs = [(a.get("usage") or {}).get("cost") for a in attempts]
    return sum(c for c in costs if c is not None), sum(c is None for c in costs)


@lru_cache(maxsize=64)
def _run_calls(calls: str, revision: int) -> tuple[tuple, ...]:
    """(kind, study, finding, cost, calls without usage) of each saved call of one run.
    A finished run does not change, so it is read once."""
    rows = []
    for path in sorted(Path(calls).glob("*.json")):
        try:
            call = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        # `output` can repeat the same trace, so only the call's own is counted.
        costs = [_cost(e) for e in call.get("call_trace") or [] if isinstance(e, dict)]
        seen = _VERSION_PATH.search(str((call.get("input_reference") or {}).get("path") or ""))
        rows.append((call.get("component"), call.get("study_id") or (seen.group(1) if seen else None),
                     call.get("claim_id"), sum(c for c, _ in costs), sum(m for _, m in costs)))
    return tuple(rows)


def study_costs(store_dir, *, imported_at: str | None, study_of: dict[str, str] | None = None) -> dict[str, Any]:
    """What each study's extraction cost, from the saved calls: in this project, and
    before it was imported. Reading the figures is not in it: those readings are saved by
    image, not as calls. `runs` are the days its text was sent to the models."""
    store, study_of = Path(store_dir), study_of or {}
    cut = datetime.fromisoformat(imported_at) if imported_at else None
    studies: dict[str, dict] = defaultdict(lambda: {"here": 0.0, "before": 0.0, "runs": []})
    totals = {"here": 0.0, "before": 0.0, "unassigned": 0.0, "without_usage": 0}

    def add(study: str | None, when: datetime | None, cost: float) -> None:
        side = "before" if cut and when and when < cut else "here"
        totals[side] += cost
        if study:
            studies[study][side] += cost
        else:
            totals["unassigned"] += cost

    for run in sorted((store / "_audit" / "runs").glob("*")):
        stamp, calls = _STAMP.search(run.name), run / "calls"
        if not stamp or not calls.is_dir():
            continue
        when = datetime.strptime(stamp.group(1), "%Y%m%dT%H%M%S").replace(tzinfo=timezone.utc)
        for kind, study, finding, cost, missing in _run_calls(str(calls), calls.stat().st_mtime_ns):
            study = study or study_of.get(finding)
            add(study, when, cost)
            totals["without_usage"] += missing
            day = when.date().isoformat()
            if kind == "extractor" and study and cost and day not in studies[study]["runs"]:
                studies[study]["runs"].append(day)
    return {"studies": dict(studies), **totals}


# --- findings ------------------------------------------------------------------------------

def _numbers(text: str) -> list[str]:
    """The numbers in a printed result, but not those in names ("GLP-1RA", "Table 2")."""
    return _NUMBER.findall(re.sub(r"95\s*%|\b(?:table|figure|fig\.?)\s*s?\d+|\b[a-z]+-?\d+[a-z]*\b", " ",
                                  text, flags=re.I))


def _printed(text: str) -> list[str]:
    return _numbers(re.sub(r"\bp\s*[<>=≤≥]\s*\d*\.?\d+", " ", text, flags=re.I))[:3]


def other_place(finding) -> str | None:
    """How the numbers noted at the other place (a figure, a table) compare: "same",
    "rounding" (nothing differs by more than the last printed digit) or "differs".
    None when no other place was noted."""
    noted = finding.source_disagreement if finding is not None else None
    if noted is None:
        return None
    own = " ".join(str(n) for n in [finding.value, *(finding.ci or [])] if n is not None)
    # One place may print more than the other (other arms, a p value).
    all_here, all_other = (Counter(float(n) for n in _numbers(text)) for text in
                           (noted.text_value or own, noted.other_value or ""))
    fewer = min(all_here or all_other, all_other, key=Counter.total)
    if fewer and fewer <= (all_here or fewer) and fewer <= all_other and (
            fewer.total() > 1 or finding.value in fewer):
        return "same"
    here, other = _printed(noted.text_value or "") or _printed(own), _printed(noted.other_value or "")
    if not here or not other or (len(here) != len(other) and 1 not in (len(here), len(other))):
        return "differs"
    pairs = [(Decimal(x), Decimal(y), Decimal(1).scaleb(
        -min(len(x.partition(".")[2]), len(y.partition(".")[2])))) for x, y in zip(here, other)]
    if all(x == y for x, y, _ in pairs):
        return "same"
    return "rounding" if all(abs(x - y) <= step for x, y, step in pairs) else "differs"


def printed_note(finding) -> list[str | None]:
    """The two results a person decided about: a decision holds only for these numbers."""
    noted = finding.source_disagreement
    return [noted.text_value, noted.other_value]


def noted_kind(claim, decided: dict[str, dict]) -> str | None:
    """`other_place`, or what a person said about a number that differs: "conflict" (one
    result printed with two values) or "different" (the note is about another result)."""
    kind, said = other_place(claim.finding), decided.get(claim.claim_id) or {}
    if kind == "differs" and said.get("printed") == printed_note(claim.finding):
        return said["decision"]
    return kind


def second_value(finding) -> dict[str, str]:
    """Of the two results noted, the one the finding does not use, and where it is printed."""
    noted = finding.source_disagreement
    uses_other = finding.value in {float(n) for n in _numbers(noted.other_value or "")}
    in_text = finding.value in {float(n) for n in _numbers(noted.text_value or "")}
    if noted.text_value and uses_other and not in_text:
        return {"result": noted.text_value, "place": "text"}
    return {"result": noted.other_value or "", "place": noted.other_source or "another place"}


def written_value(claim, decided: dict[str, dict]) -> dict[str, str] | None:
    """The second value a person wrote down for a finding, while its own number is the same."""
    said = decided.get(claim.claim_id) or {}
    if not said.get("other") or said.get("number") != [claim.finding.value, claim.finding.ci]:
        return None
    return {**said["other"], **({"note": said["note"]} if said.get("note") else {})}


def two_values(store_dir, claims: list | None = None) -> dict[str, list[dict[str, str]]]:
    """The findings in use whose result the paper prints with two values, each with the other
    one: conflicts set aside, and values a person marked as, or wrote down for, one result."""
    from living_evidence.tools.claims.repeats_store import pair_key, read_record
    record, found = read_record(store_dir), {}
    for claim in _claims(Path(store_dir)) if claims is None else claims:
        def noted(entry: dict, key: str) -> dict[str, str]:
            note = (record["decided"].get(key) or {}).get("note")
            return {**entry, **({"note": note} if note else {})}

        others = [noted({"result": o.get("result") or "", "place": o.get("place") or "another place"},
                        pair_key(o["claim_id"], claim.claim_id))
                  for o in record["kept"].get(claim.claim_id, []) if o["kind"] == "conflict"
                  # An extraction error is ours: the paper itself prints one value.
                  and (record["decided"].get(o["claim_id"]) or {}).get("decision") != "extraction_error"]
        if noted_kind(claim, record["decided"]) == "conflict":
            others.append(noted(second_value(claim.finding), claim.claim_id))
        if written := written_value(claim, record["decided"]):
            others.append(written)
        seen = {tuple(_numbers(o["result"])): o for o in reversed(others)}
        if seen:
            found[claim.claim_id] = list(seen.values())[::-1]
    return found


def place_text(claim) -> str | None:
    """Where the finding was read, or None when that was not recorded."""
    span = next((s for s in claim.evidence or [] if s.field == "finding"), None)
    if span is None or claim.finding is None:
        return None
    if claim.added_by_hand:
        return "the " + claim.added_by_hand.place + (
            f", {span.section}" if claim.added_by_hand.place == "full text" and span.section else "")
    section = (span.section or "").strip().lstrip("# ").strip()
    where = place(claim) if claim.finding.quote else "text"
    return f"{where}, {section}" if section and not section.lower().startswith(where) else section or where


def _claims(store: Path) -> list:
    return [read_node(path) for path in active_claim_paths(store)]


def _identity(study, authors: dict[str, str]) -> dict[str, Any]:
    ids = study.identifiers or {}
    return {"study_id": study.study_id, "first_author": authors.get(str(ids.get("pmid"))), "title": study.title or study.study_id, "year": study.year,
            "pmid": ids.get("pmid"), "doi": ids.get("doi")}


def study_identities(store_dir) -> dict[str, dict[str, Any]]:
    """How to name each study of the project: first author, title, year, PMID, DOI."""
    from living_evidence.tools.sources.first_authors import read_first_authors
    found, authors = {}, read_first_authors(store_dir)
    for path in sorted((Path(store_dir) / "studies").glob("s_*.json")):
        try:
            found[path.stem] = _identity(read_node(path), authors)
        except (OSError, ValueError):
            continue
    return found


def _disagreement(claim, decided: dict[str, dict]) -> dict[str, Any] | None:
    noted = claim.finding.source_disagreement if claim.finding is not None else None
    if noted is None:
        return None
    kind = noted_kind(claim, decided)
    return {"other": noted.other_value, "text": noted.text_value, "source": noted.other_source,
            "quote": noted.other_quote, "kind": kind,
            "note": decided[claim.claim_id].get("note") if kind in ("conflict", "different") else None}


def finding_rows(store_dir, study_id: str, claims: list | None = None) -> list[dict[str, Any]]:
    """The findings in use of one study, each with its quote and where it came from."""
    from living_evidence.tools.claims.repeats_store import read_record
    from living_evidence.tools.fidelity.results import finding_text
    store = Path(store_dir)
    record = read_record(store)
    also, rows = record["kept"], []
    claims = [c for c in (_claims(store) if claims is None else claims) if c.study_id == study_id]
    twice = two_values(store, claims)
    for claim in claims:
        check = claim.extraction_check
        rows.append({
            "claim_id": claim.claim_id, "result": finding_text(claim.finding),
            "numeric": claim.finding is not None and claim.finding.value is not None,
            "outcome": claim.outcome.label, "population": claim.population.label,
            "intervention": claim.intervention.label,
            "comparator": claim.comparator.label if claim.comparator else None,
            "analysis": claim.estimate_attributes.analysis_id if claim.estimate_attributes else None,
            "quote": claim.finding.quote if claim.finding else None, "place": place_text(claim),
            "by_hand": claim.added_by_hand.model_dump() if claim.added_by_hand else None,
            "two_values": twice.get(claim.claim_id, []),
            "written_value": written_value(claim, record["decided"]),
            "disagreement": _disagreement(claim, record["decided"]),
            "check": (check.note if check and str(getattr(check.status, "value", check.status))
                      in ("mismatch", "unsupported") else None),
            "repeats": [{"result": o.get("result"), "place": o.get("place"), "kind": o.get("kind")}
                        for o in also.get(claim.claim_id, [])]})
    return rows


def reading_state(store: Path, study, extracted: bool) -> str:
    """Where a study's reading stands: "waiting" (no full text, so it was never read),
    "to_extract" or "read". `extracted`: it has findings a model extracted."""
    from living_evidence.tools.pipeline.extract_run import (
        extraction_decision, fulltext_extraction_pending, local_fulltext_path)
    fulltext = store / "fulltext"
    if local_fulltext_path(fulltext, study.study_id, study=study) is None:
        return "read" if extracted else "waiting"           # its text may have stayed with who shared it
    waits, _ = extraction_decision(study, has_fulltext=True,
                                   source_changed=fulltext_extraction_pending(fulltext, study.study_id))
    return "to_extract" if waits else "read"


def waiting_for_full_text(store_dir, claims: list | None = None) -> int:
    """How many studies were never read, because there is no full text of them."""
    from living_evidence.tools.file_memory import shared_node
    store = Path(store_dir)
    claims = [shared_node(path) for path in active_claim_paths(store)] if claims is None else claims
    read = {c.study_id for c in claims if c.added_by_hand is None}
    waiting = 0
    for path in sorted((store / "studies").glob("s_*.json")):
        if path.stem in read:
            continue
        try:
            waiting += reading_state(store, shared_node(path), False) == "waiting"
        except (OSError, ValueError):
            continue
    return waiting


def extract_results(store_dir, claims: list | None = None) -> dict[str, Any]:
    """Every study with its full text, findings, flags and cost."""
    from living_evidence.tools.claims.repeats_store import read_record
    from living_evidence.tools.pipeline.extract_run import local_fulltext_path
    from living_evidence.tools.sources.first_authors import read_first_authors
    store, authors = Path(store_dir), read_first_authors(store_dir)
    claims = _claims(store) if claims is None else claims
    try:
        index = json.loads((store / "fulltext" / "index.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        index = {}
    aside, study_of = defaultdict(int), {}
    by_study = defaultdict(list)
    for claim in claims:
        by_study[claim.study_id].append(claim)
        study_of[claim.claim_id] = claim.study_id
    record = read_record(store)
    kept, twice = record["kept"], two_values(store, claims)
    for keep, others in kept.items():
        aside[study_of.get(keep)] += len(others)
        study_of.update({o["claim_id"]: study_of[keep] for o in others if keep in study_of})
    imported_at = import_time(store)
    costs = study_costs(store, imported_at=imported_at, study_of=study_of)
    rows = []
    for path in sorted((store / "studies").glob("s_*.json")):
        try:
            study = read_node(path)
        except (OSError, ValueError):
            continue
        mine = by_study.get(study.study_id, [])
        numeric = sum(c.finding is not None and c.finding.value is not None for c in mine)
        noted = Counter(noted_kind(c, record["decided"]) for c in mine)
        local = local_fulltext_path(store / "fulltext", study.study_id, study=study)
        entry = index.get(study.study_id) if isinstance(index, dict) else None
        source = SOURCE_TEXT.get((entry or {}).get("source"), "file in the project") if local else None
        cost = costs["studies"].get(study.study_id, {"here": 0.0, "before": 0.0, "runs": []})
        rows.append({**_identity(study, authors), "fulltext": source, "findings": len(mine), "with_number": numeric,
                     "in_words": len(mine) - numeric, "set_aside": aside[study.study_id],
                     "disagree": sum(c.claim_id in twice for c in mine),
                     "to_check": noted["differs"], "rounding": noted["rounding"],
                     "no_place": sum(place_text(c) is None for c in mine),
                     "by_hand": sum(c.added_by_hand is not None for c in mine),
                     "state": reading_state(store, study, any(c.added_by_hand is None for c in mine)),
                     "cost_here": cost["here"], "cost_before": cost["before"], "runs": cost["runs"]})
    totals = {name: sum(row[name] for row in rows) for name in
              ("findings", "with_number", "in_words", "set_aside", "disagree", "to_check", "rounding", "no_place")}
    return {"studies": rows, "totals": {
        **totals, "studies": len(rows), "no_fulltext": sum(not row["fulltext"] for row in rows),
        "with_findings": sum(row["findings"] > 0 for row in rows),
        "waiting": sum(row["state"] == "waiting" for row in rows),
        "to_extract": sum(row["state"] == "to_extract" and not row["findings"] for row in rows),
        "to_extract_again": sum(row["state"] == "to_extract" and row["findings"] > 0 for row in rows),
        "by_hand": sum(row["by_hand"] for row in rows),
        "again": sum(len(row["runs"]) > 1 for row in rows), "imported": bool(imported_at),
        "cost_here": costs["here"], "cost_before": costs["before"],
        "unassigned": costs["unassigned"], "without_usage": costs["without_usage"]}}
