"""What Find & screen saved, arranged for a person to read: the searches, every record
with its decision, and the flow of records in the style of a PRISMA diagram."""
from __future__ import annotations

import json
import re
from collections import Counter
from html import escape
from pathlib import Path
from textwrap import wrap
from typing import Any

from living_evidence.tools.review.abstract import review_key
from living_evidence.tools.review.screening import (
    FOLDERS, findings_aside, load_hand_counts, load_screening)
from living_evidence.tools.schema.mdio import read_node

SOURCE_NAMES = {"pubmed": "PubMed", "clinicaltrials": "ClinicalTrials.gov", "provided_records": "given records"}
# "A(0.98): the first reviewer's reason | B(1.0): the second's"
_REVIEWER = re.compile(r"(?:^|\s\|\s)([AB]|TIEBREAK)\(([\d.]+)\):\s*")
_REVIEWER_NAMES = {"A": "First reviewer", "B": "Second reviewer", "TIEBREAK": "Third reviewer, deciding"}


def _votes(text: str) -> str:
    """The two votes a tie-break was given, in words."""
    return re.sub(r"\[A=(True|False) B=(True|False)\]", lambda m: "(first reviewer: {}; second reviewer: {})".format(
        *("include" if vote == "True" else "exclude" for vote in m.groups())), text)


def reasons(text: str | None) -> list[dict[str, Any]]:
    """A saved reason split into what each reviewer said."""
    parts = _REVIEWER.split(text or "")
    if len(parts) < 4:
        return [{"who": None, "confidence": None, "text": _votes(text)}] if text else []
    return [{"who": _REVIEWER_NAMES[who], "confidence": float(sure), "text": _votes(said.strip())}
            for who, sure, said in zip(parts[1::3], parts[2::3], parts[3::3])]


def _read(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def searches(store_dir) -> list[dict[str, Any]]:
    """The searches run in this project, oldest first."""
    found = []
    for run in sorted((Path(store_dir) / "_audit" / "runs").glob("find-*")):
        ledger, result = _read(run / "retrieval-ledger.json"), _read(run / "result.json")
        if not isinstance(ledger, dict) or not isinstance(result, dict):
            continue
        started = (_read(run / "manifest.json") or {}).get("started_at")
        source, total = ledger.get("source"), result.get("total", 0)
        count = ledger.get("records_found")
        fetched = len(ledger.get("records") or ledger.get("retrieved_ids") or []) or total
        found.append({
            "date": started[:10] if isinstance(started, str) else None, "query": ledger.get("query"),
            "source": SOURCE_NAMES.get(source, source or "not recorded"),
            "found": fetched if count is None else count, "fetched": fetched, "after_duplicates": total,
            "trials": result.get("trials", 0), "accepted": result.get("accepted", 0),
            "rejected": result.get("rejected", 0), "queued": result.get("queued", 0)})
    return found


def screening_results(store_dir) -> dict[str, Any]:
    """Every record in the project with its decision, those changed by hand first."""
    from living_evidence.tools.sources.first_authors import read_first_authors
    store, manual, records = Path(store_dir), load_screening(store_dir), []
    authors = read_first_authors(store)
    for folder, decision in FOLDERS.items():
        for path in sorted((store / folder).glob("s_*.json")):
            try:
                study = read_node(path)
            except (OSError, ValueError):
                continue
            said, ids = study.relevance, study.identifiers or {}
            check = study.verification
            records.append({
                "study_id": study.study_id, "title": study.title or study.study_id, "year": study.year,
                "pmid": ids.get("pmid"), "doi": ids.get("doi"), "decision": decision,
                "first_author": authors.get(str(ids.get("pmid"))),
                "judged": bool(said and said.relevant is not None),
                "confidence": said.confidence if said else None, "reasons": reasons(said.reason if said else None),
                "tiebreak": bool(said and "TIEBREAK" in (said.reason or "")),
                "method": said.screening_method if said else None,
                "screened_at": (said.screened_at or "")[:10] if said else "",
                "citation": check.status if check else None, "citation_note": check.note if check else None,
                "manual": manual.get(review_key(study)), "findings": len(study.claims),
                "findings_aside": findings_aside(store, study.study_id)})
    records.sort(key=lambda r: (not r["manual"], r["study_id"]))
    by = Counter(r["decision"] for r in records)
    return {"records": records, "searches": searches(store), "counts": {
        "all": len(records), "included": by["included"], "excluded": by["excluded"],
        "queued": by["citation not verified"], "tiebreak": sum(r["tiebreak"] for r in records),
        "manual": sum(bool(r["manual"]) for r in records)}}


def _box(key: str, text: str, n: int | None, *, by_hand: bool = False, note: str = "", side: bool = False) -> dict:
    return {"key": key, "text": text, "n": n, "by_hand": by_hand, "note": note, "side": side}


def flow(store_dir, found: dict | None = None) -> dict[str, Any]:
    """How many records passed each stage. Counts typed in by a person stand for the
    search this project has no record of, and every one of them says so."""
    from living_evidence.tools.pipeline.extract_run import local_fulltext_path
    store = Path(store_dir)
    found = screening_results(store) if found is None else found
    hand, runs, counts, records = load_hand_counts(store), found["searches"], found["counts"], found["records"]
    kept = [r for r in records if r["decision"] == "included"]
    boxes = []
    if hand:
        boxes += [_box("identified", "Records identified", None),
                  _box("screened", "Records screened on title and abstract", hand["screened"], by_hand=True),
                  _box("excluded", "Records excluded", hand["excluded"], by_hand=True, side=True),
                  _box("included", "Studies included", hand["included"], by_hand=True)]
        if runs:
            boxes.append(_box("later", "Records screened by later searches", sum(r["after_duplicates"] for r in runs)))
    elif runs:
        identified = sum(r["found"] for r in runs)
        left = sum(r["found"] - r["fetched"] for r in runs)
        why = Counter("by hand" if r["manual"] else "by study type" if r["method"] in ("design_rule", "judge_class_rule")
                      else "on topic and criteria" for r in records if r["decision"] == "excluded")
        boxes += [_box("identified", "Records identified", identified),
                  _box("duplicates", "Removed before screening: duplicates, or found by an earlier search too",
                       max(0, identified - left - counts["all"]), side=True)]
        if left > 0:
            boxes.append(_box("unscreened", "Records not screened (more than the search was allowed)", left, side=True))
        boxes += [_box("screened", "Records screened on title and abstract", counts["all"]),
                  _box("excluded", "Records excluded", counts["excluded"], side=True,
                       note=", ".join(f"{n} {name}" for name, n in why.most_common())),
                  _box("included", "Studies included", counts["included"])]
    else:
        boxes += [_box("identified", "Records identified", None),
                  _box("screened", "Records screened on title and abstract", None),
                  _box("excluded", "Records excluded", None, side=True)]
    if counts["queued"]:
        boxes.append(_box("queued", "Waiting: citation not verified", counts["queued"], side=True))
    changed = Counter(r["manual"]["decision"] for r in records if r["manual"])
    if changed:
        boxes.append(_box("changed", "Decisions changed by hand", sum(changed.values()), side=True, note=", ".join(
            f"{changed[d]} {d}d by hand" for d in ("exclude", "include") if changed[d])))
    if hand or not runs:
        boxes.append(_box("now", "Studies in this project now", len(kept)))
    with_text = sum(local_fulltext_path(store / "fulltext", r["study_id"]) is not None for r in kept)
    boxes += [_box("fulltext", "Studies with full text", with_text),
              _box("findings", "Studies with findings", sum(bool(r["findings"]) for r in kept))]
    if hand:
        date, sources = hand.get("search_date"), hand.get("sources")
    else:
        date = ", ".join(sorted({r["date"] for r in runs if r["date"]})) or None
        per = Counter()
        for r in runs:
            per[r["source"]] += r["found"]
        sources = ", ".join(f"{name}: {n}" for name, n in per.items()) or None
        trials = max((r["trials"] for r in runs), default=0)
        if trials:
            sources += f", ClinicalTrials.gov: {trials} trials (followed, not screened)"
    return {"boxes": boxes, "search_date": date, "sources": sources, "by_hand": bool(hand)}


def _line(box: dict) -> str:
    n = "not recorded" if box["n"] is None else f"{box['n']:,}"
    extra = "; ".join(x for x in ("entered by hand" if box["by_hand"] else "", box["note"]) if x)
    return f"{box['text']}: {n}" + (f" ({extra})" if extra else "")


def flow_text(found: dict) -> str:
    """The flow as plain text, to paste into a manuscript."""
    lines = ["Flow of records", f"Search date: {found['search_date'] or 'not recorded'}",
             f"Sources: {found['sources'] or 'not recorded'}", *(_line(b) for b in found["boxes"])]
    return "\n".join(lines) + "\n"


def flow_svg(found: dict) -> str:
    """The flow as a picture: the stages down the left, what left them on the right."""
    width, gap, line = 330, 26, 17
    parts, y, last = [], 14, None

    def draw(x: int, top: int, text: str) -> int:
        rows = wrap(text, 46)
        height = 20 + line * len(rows)
        parts.append(f'<rect x="{x}" y="{top}" width="{width}" height="{height}" rx="6" fill="#fff" stroke="#59645E"/>')
        for i, row in enumerate(rows):
            parts.append(f'<text x="{x + 12}" y="{top + 22 + i * line}">{escape(row)}</text>')
        return height

    head = f"Search date: {found['search_date'] or 'not recorded'}. Sources: {found['sources'] or 'not recorded'}."
    for row in wrap(head, 100):
        parts.append(f'<text x="14" y="{y + 8}">{escape(row)}</text>')
        y += line
    y += 10
    middle = 14 + width // 2
    for box in found["boxes"]:
        if box["side"]:
            height = draw(14 + width + 50, y, _line(box))
            at = y + height // 2
            parts.append(f'<path d="M{middle} {at}H{14 + width + 46}" stroke="#59645E" marker-end="url(#a)"/>')
        else:
            height = draw(14, y, _line(box))
            if last is not None:
                parts.insert(0, f'<path d="M{middle} {last}V{y - 4}" stroke="#59645E" marker-end="url(#a)"/>')
            last = y + height
        y += height + gap
    total = 2 * width + 78
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{total}" height="{y}" viewBox="0 0 {total} {y}" '
            'font-family="Helvetica, Arial, sans-serif" font-size="13" fill="none" role="img" '
            'aria-label="Flow of records through screening">'
            '<defs><marker id="a" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="7" markerHeight="7" orient="auto">'
            f'<path d="M0 0L8 4L0 8z" fill="#59645E"/></marker></defs><rect width="{total}" height="{y}" fill="#fff"/>'
            f'<g>{"".join(parts)}</g></svg>').replace("<text ", '<text fill="#202522" ')
