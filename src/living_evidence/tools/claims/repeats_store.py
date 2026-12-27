"""Setting repeated findings aside in a project, and putting them back.

A repeat is moved from `claims/` to `repeats/`, unchanged, so every later step (and
its cost) sees one finding per estimate. `repeats/record.json` keeps, for each kept
finding, the others with the place each was read: that is the list of its sources.
The kept finding itself is not edited, so codes, classes and checks made for it stay
valid. The record also lists the pairs that might be one estimate, which nothing sets
aside but a person, and what a person decided about each.
"""
from __future__ import annotations

import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from living_evidence.tools.claims.curation import active_claims_dir
from living_evidence.tools.claims.repeats import find_repeats, place
from living_evidence.tools.file_memory import shared_node
from living_evidence.tools.schema.mdio import read_node, write_node

REPEATS_DIR = "repeats"
_RECORD = "record.json"
REPEAT_KINDS = ("repeat", "rounded", "no_interval")


def read_record(store_dir) -> dict[str, Any]:
    """{"kept": {claim_id: [others]}, "separate": [findings put back by hand],
    "possible": [pairs to look at], "decided": {pair or finding: what a person said}}"""
    path = Path(store_dir) / REPEATS_DIR / _RECORD
    data = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    return {"kept": dict(data.get("kept") or {}), "separate": list(data.get("separate") or []),
            "possible": list(data.get("possible") or []), "decided": dict(data.get("decided") or {})}


def _write_record(store: Path, record: dict) -> None:
    path = store / REPEATS_DIR / _RECORD
    path.parent.mkdir(exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(record, ensure_ascii=False, indent=1), encoding="utf-8")
    temporary.replace(path)


def set_aside_claims(store_dir, study_id: str | None = None) -> list:
    """The findings set aside, of one study or of all."""
    claims = []
    for path in sorted((Path(store_dir) / REPEATS_DIR).glob("c_*.json")):
        try:
            claim = shared_node(path)
        except (OSError, ValueError):
            continue
        if study_id is None or claim.study_id == study_id:
            claims.append(claim)
    return claims


def _find(store: Path, study_ids) -> tuple[dict, dict]:
    if active_claims_dir(store) != store / "claims":
        raise ValueError("this project works from a curated set of findings; repeats are not set aside in it")
    from living_evidence.tools.review.reviews_io import reviews_path
    record = read_record(store)
    claims = {}
    for path in sorted((store / "claims").glob("c_*.json")):
        try:
            claim = read_node(path)
        except (OSError, ValueError):
            continue
        if study_ids is None or claim.study_id in study_ids:
            claims[claim.claim_id] = claim
    try:
        reviews = json.loads(reviews_path(store, store.name).read_text(encoding="utf-8"))
        reviewed = set(reviews.get("claims") or {})
    except (OSError, ValueError, AttributeError):
        reviewed = set()
    separate = set(record["separate"])
    found = find_repeats([c for c in claims.values() if c.claim_id not in separate], reviewed=reviewed)
    return claims, found


def plan_repeats(store_dir, *, study_ids=None) -> dict[str, Any]:
    """What would be set aside. Reads only."""
    claims, found = _find(Path(store_dir), study_ids)
    kinds = Counter(o["kind"] for g in found["groups"] for o in g["others"])
    return {
        "findings": len(claims), "repeats": sum(kinds[k] for k in REPEAT_KINDS),
        "of_which_rounded": kinds["rounded"], "of_which_without_interval": kinds["no_interval"],
        "one_time_window": sum(o["one_time_window"] for g in found["groups"] for o in g["others"]
                               if o["kind"] in REPEAT_KINDS), "conflicts": kinds["conflict"],
        "estimates_in_conflict": sum(any(o["kind"] == "conflict" for o in g["others"])
                                     for g in found["groups"]),
        "remaining": len(claims) - sum(kinds.values()), "possible": len(found["possible"]),
        "studies": len({g["study_id"] for g in found["groups"]}),
        "groups": found["groups"], "possible_pairs": found["possible"],
    }


def _describe(claim) -> dict[str, Any]:
    from living_evidence.tools.fidelity.results import finding_text
    span = next((s for s in claim.evidence or [] if s.field == "finding"), None)
    return {"claim_id": claim.claim_id, "place": place(claim), "result": finding_text(claim.finding),
            "section": span.section if span else None, "quote": claim.finding.quote}


def _relink(store: Path, study_ids: set[str]) -> None:
    """Make each study's list of findings, and the indexes built from them, match the files."""
    from living_evidence.tools.pipeline.extract_run import _sync_claim_hierarchy
    present: dict[str, set[str]] = {}
    for path in (store / "claims").glob("c_*.json"):
        claim = shared_node(path)
        present.setdefault(claim.study_id, set()).add(claim.claim_id)
    for study_id in study_ids:
        path = store / "studies" / f"{study_id}.json"
        if path.is_file():
            study, here = read_node(path), present.get(study_id, set())
            kept = [c for c in study.claims if c in here]
            write_node(study.model_copy(update={"claims": kept + sorted(here - set(kept))}), path)
    _sync_claim_hierarchy(store)


def set_repeats_aside(store_dir, *, study_ids=None, now: str | None = None) -> dict[str, Any]:
    """Move repeats out of `claims/`. The record is written first: a run that stops
    part way is finished by running it again."""
    store = Path(store_dir)
    claims, found = _find(store, study_ids)
    now = now or _now()
    record, kinds, moved = read_record(store), Counter(), []
    before = json.dumps(record, sort_keys=True)
    record["possible"] = sorted([p for p in record["possible"] if study_ids is not None
                                 and p["study_id"] not in study_ids] + found["possible"],
                                key=lambda p: p["study_id"])
    for group in found["groups"]:
        entries = {o["claim_id"]: o for o in record["kept"].get(group["keep"], [])}
        for other in group["others"]:
            cid = other["claim_id"]
            entries[cid] = {**_describe(claims[cid]), "kind": other["kind"], "at": now,
                            "one_time_window": other["one_time_window"]}
            # A finding that was kept until now brings the ones set aside for it.
            for earlier in record["kept"].pop(cid, []):
                entries.setdefault(earlier["claim_id"], earlier)
            kinds[other["kind"]] += 1
            moved.append(cid)
        record["kept"][group["keep"]] = list(entries.values())
    if json.dumps(record, sort_keys=True) != before:
        _write_record(store, record)
    for cid in moved:
        (store / "claims" / f"{cid}.json").replace(store / REPEATS_DIR / f"{cid}.json")
    if moved:
        _relink(store, {g["study_id"] for g in found["groups"]})
    return {"set_aside": len(moved), "repeats": sum(kinds[k] for k in REPEAT_KINDS),
            "conflicts": kinds["conflict"], "possible": len(found["possible"]),
            "remaining": len(claims) - len(moved)}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def pair_key(one: str, two: str) -> str:
    return "|".join(sorted((one, two)))


def _entry(record: dict, claim_id: str) -> dict:
    for others in record["kept"].values():
        for entry in others:
            if entry["claim_id"] == claim_id:
                return entry
    raise ValueError(f"not set aside in this project: {claim_id}")


def set_aside_by_hand(store_dir, claim_id: str, keep: str, *, note: str | None = None,
                      conflict: bool = False, place: str | None = None) -> dict[str, Any]:
    """A person says two findings of one study are the same estimate: keep one of them.
    `conflict`: the paper prints it with two values, so the other one stays named, with `place` where it is printed."""
    store = Path(store_dir)
    if active_claims_dir(store) != store / "claims":
        raise ValueError("this project works from a curated set of findings; repeats are not set aside in it")
    paths = [store / "claims" / f"{cid}.json" for cid in (claim_id, keep)]
    if claim_id == keep or not all(_plain(cid) for cid in (claim_id, keep)) or not all(p.is_file() for p in paths):
        raise ValueError("choose two different findings that are both in use")
    claim, kept = (read_node(path) for path in paths)
    if claim.study_id != kept.study_id:
        raise ValueError("the two findings are from different studies")
    record, now = read_record(store), _now()
    record["kept"].setdefault(keep, []).extend(
        [{**_describe(claim), **(_noted_place(claim) if conflict else {}),
          **({"place": place} if place else {}),
          "kind": "conflict" if conflict else "by_hand", "at": now, "one_time_window": False},
         *record["kept"].pop(claim_id, [])])
    record["separate"] = [cid for cid in record["separate"] if cid != claim_id]
    record["decided"][pair_key(claim_id, keep)] = {"decision": "same", "note": note, "at": now}
    _write_record(store, record)
    paths[0].replace(store / REPEATS_DIR / paths[0].name)
    _relink(store, {claim.study_id})
    return {"set_aside": 1}


def _noted_place(claim) -> dict[str, str]:
    """Where the note about a second number says this finding's own number is printed."""
    from living_evidence.tools.extract.results import second_value
    noted = claim.finding.source_disagreement
    if noted is None or not noted.other_source or second_value(claim.finding)["place"] != "text":
        return {}
    return {"place": noted.other_source}


def _plain(claim_id: str) -> bool:
    return claim_id.startswith("c_") and claim_id.replace("_", "").isalnum()


def decide(store_dir, key: str, decision: str, *, note: str | None = None,
           other: dict[str, str] | None = None) -> None:
    """Record a person's view, moving nothing: "different" for a possible pair, "checked"
    for a finding set aside, "extraction_error" for one whose number is not the paper's
    for that result, "conflict" or "different" for a finding in use that notes another
    number (one result printed with two values, or a note about another result), or "undo". `other` writes down the second value of a
    conflict that the finding does not note itself: its `result` and the `place` it is printed."""
    store = Path(store_dir)
    record, about = read_record(store), {}
    if "|" in key:
        if decision not in ("different", "undo") or key not in {
                pair_key(*p["claim_ids"]) for p in record["possible"]}:
            raise ValueError(f"no possible pair {key} to mark as {decision!r}")
    elif _plain(key) and (path := active_claims_dir(store) / f"{key}.json").is_file():
        from living_evidence.tools.extract.results import other_place, printed_note
        finding = read_node(path).finding
        if other and decision == "conflict":
            if not (other.get("result") and other.get("place")):
                raise ValueError("say what the other value is and where it is printed")
            about = {"other": {"result": other["result"], "place": other["place"]},
                     "number": [finding.value, finding.ci]}
        elif decision == "undo":
            pass
        elif decision not in ("conflict", "different") or other_place(finding) != "differs":
            raise ValueError(f"{key} notes no other number to mark as {decision!r}")
        else:
            about = {"printed": printed_note(finding)}
    else:
        if decision not in ("checked", "extraction_error", "undo"):
            raise ValueError(f"no decision named {decision!r}")
        _entry(record, key)
    if decision == "undo":
        record["decided"].pop(key, None)
    else:
        record["decided"][key] = {"decision": decision, "note": note, "at": _now(), **about}
    _write_record(store, record)


def restore_repeats(store_dir, claim_ids=None) -> dict[str, Any]:
    """Put findings back: all of them, or the ones named, which then stay for good."""
    store = Path(store_dir)
    aside = {c.claim_id: c for c in set_aside_claims(store)}
    wanted = list(aside) if claim_ids is None else list(claim_ids)
    if unknown := [cid for cid in wanted if cid not in aside]:
        raise ValueError(f"not set aside in this project: {', '.join(unknown)}")
    for cid in wanted:
        (store / REPEATS_DIR / f"{cid}.json").replace(store / "claims" / f"{cid}.json")
    record = read_record(store)
    record["kept"] = {keep: left for keep, others in record["kept"].items()
                      if (left := [o for o in others if o["claim_id"] not in wanted])}
    record["decided"] = {key: value for key, value in record["decided"].items() if key not in wanted
                         and not (value["decision"] == "same" and set(key.split("|")) & set(wanted))}
    if claim_ids is not None:
        record["separate"] = sorted({*record["separate"], *wanted})
    _write_record(store, record)
    _relink(store, {aside[cid].study_id for cid in wanted})
    return {"restored": len(wanted)}


def forget_study(store_dir, study_id: str) -> None:
    """Drop what was set aside for a study whose findings were just replaced."""
    store = Path(store_dir)
    gone = {c.claim_id for c in set_aside_claims(store, study_id)}
    record = read_record(store)
    if not gone and not any(p["study_id"] == study_id for p in record["possible"]):
        return
    record["possible"] = [p for p in record["possible"] if p["study_id"] != study_id]
    record["decided"] = {k: v for k, v in record["decided"].items() if not set(k.split("|")) & gone}
    record["kept"] = {keep: left for keep, others in record["kept"].items()
                      if (left := [o for o in others if o["claim_id"] not in gone])}
    record["separate"] = [cid for cid in record["separate"] if cid not in gone]
    _write_record(store, record)
    for cid in gone:
        (store / REPEATS_DIR / f"{cid}.json").unlink()


REVIEW_LISTS = ("conflicts", "time_window", "possible", "all")


def review_rows(store_dir) -> dict[str, list[dict[str, Any]]]:
    """What there is to look at, per list, the undecided first. Reads the record only, so
    a page can count thousands and load the few it shows (see `with_findings`)."""
    store = Path(store_dir)
    record = read_record(store)
    active = {p.stem for p in (store / "claims").glob("c_*.json")}
    decided = record["decided"]
    aside = [{"key": o["claim_id"], "claim_ids": [keep, o["claim_id"]], "kind": o["kind"],
              "one_time_window": bool(o.get("one_time_window")), "doubts": [],
              "decided": decided.get(o["claim_id"])}
             for keep, others in record["kept"].items() for o in others]
    pairs = [{"key": (key := pair_key(*p["claim_ids"])), "claim_ids": p["claim_ids"], "kind": "possible",
              "one_time_window": False, "doubts": p["doubts"], "decided": decided.get(key)}
             for p in record["possible"] if set(p["claim_ids"]) <= active]
    lists = {"conflicts": [r for r in aside if r["kind"] == "conflict"],
             "time_window": [r for r in aside if r["one_time_window"] and r["kind"] != "conflict"],
             "possible": pairs, "all": aside}
    return {name: sorted(rows, key=lambda r: bool(r["decided"])) for name, rows in lists.items()}


def with_findings(store_dir, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Rows with their study and both findings, ready to show."""
    from living_evidence.tools.fidelity.results import finding_text
    from living_evidence.tools.sources.first_authors import read_first_authors
    store, shown, authors = Path(store_dir), [], read_first_authors(store_dir)
    for item in rows:
        findings, study = [], None
        for cid in item["claim_ids"]:
            path = next((p for p in (store / d / f"{cid}.json" for d in ("claims", REPEATS_DIR))
                         if p.is_file()), None)
            if path is None:
                break
            claim = read_node(path)
            e, m = claim.estimate_attributes, claim.estimand
            findings.append({
                "claim_id": cid, "result": finding_text(claim.finding), "place": place(claim),
                "quote": claim.finding.quote, "outcome": claim.outcome.label,
                "intervention": claim.intervention.label, "population": claim.population.label,
                "comparator": claim.comparator.label if claim.comparator else None,
                "time_window": (e.time_frame if e else None) or (m.time_frame if m else None),
                "analysis": " · ".join(x for x in ((e.analysis_id, e.analysis_population) if e else ()) if x)})
            study = study or claim.study_id
        study_path = store / "studies" / f"{study}.json"
        if len(findings) != 2 or not study_path.is_file():
            continue
        node = read_node(study_path)
        shown.append({**item, "findings": findings, "study": {
            "study_id": study, "title": node.title, "year": node.year,
            "first_author": authors.get(str(node.identifiers.get("pmid"))),
            "pmid": node.identifiers.get("pmid"), "doi": node.identifiers.get("doi")}})
    return shown
