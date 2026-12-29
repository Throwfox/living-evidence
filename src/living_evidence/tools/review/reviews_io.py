"""Merge-import a browser-exported reviews file into reviews/<slug>.json. Merges
by content key (re-import updates an entry); never clobbers unrelated entries.
Free-text field corrections from the UI (`raw`) are parsed into structured
{value, ci, note} so the overlay applier reads a uniform shape."""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path

from living_evidence.tools.review.identity import study_content_key
from living_evidence.tools.review.overlay import Overlay, _field_is_text, _get_path
from living_evidence.tools.review.workload import human_review_candidate_paths
from living_evidence.tools.schema.mdio import read_node
from living_evidence.tools.schema.models import Claim

# value is a leading numeric token only (a number buried in prose is not a value)
_LEAD_NUM = re.compile(r"^\s*(-?\d+(?:\.\d+)?)")
# CI: a pair of numbers separated by a hyphen/dash/"to" (the separator hyphen is
# not read as a sign, so '0.49-12.86' -> [0.49, 12.86]; genuine negatives survive)
_CI = re.compile(r"(-?\d+(?:\.\d+)?)\s*(?:to|[-–—])\s*(-?\d+(?:\.\d+)?)", re.I)
# em-dash, en-dash, or hyphen surrounded by spaces, introduces the note
_NOTE_SEP = re.compile(r"\s+[—–-]\s+")


def reviews_path(store_dir: str | Path, slug: str) -> Path:
    return Path(store_dir) / "reviews" / f"{slug}.json"


def parse_correction(raw: str) -> dict:
    """Parse free-text correction into {value?, ci?, text?, note?}.

    value = leading numeric token; ci = two numbers 'ci';
    note = text after separator (— / – / -); text = verbatim
    (raw minus trailing ' — note'), whenever head non-empty.
    applier (not parser) decides text-vs-numeric field type,
    correction carries junk `text` numeric field ignores."""
    out: dict = {}
    note = ""
    parts = _NOTE_SEP.split(raw, maxsplit=1)
    head = parts[0]
    if len(parts) > 1:
        note = parts[1].strip()
    # ci: the pair of numbers following the token 'ci'
    ci_idx = head.lower().find("ci")
    if ci_idx >= 0:
        ci_m = _CI.search(head[ci_idx + 2:])
        if ci_m:
            out["ci"] = [float(ci_m.group(1)), float(ci_m.group(2))]
        value_region = head[:ci_idx]
    else:
        value_region = head
    # value: leading numeric token of the value region only
    val_m = _LEAD_NUM.match(value_region)
    if val_m:
        out["value"] = float(val_m.group(1))
    # text: verbatim head (applier disambiguates field type)
    head_text = head.strip()
    if head_text:
        out["text"] = head_text
    if note:
        out["note"] = note
    return out


def _normalize_corrections(entry: dict) -> dict:
    fc = entry.get("field_corrections")
    if not fc:
        return entry
    fixed = {}
    for path, corr in fc.items():
        if isinstance(corr, dict) and "raw" in corr and len(corr) == 1:
            fixed[path] = parse_correction(corr["raw"])
        else:
            fixed[path] = corr
    return {**entry, "field_corrections": fixed}


def _claim_by_content_key(store_dir, content_key: str):
    """Return the pristine claim whose content_key matches, else None."""
    for cf in human_review_candidate_paths(store_dir):
        try:
            c = read_node(cf)
        except (OSError, ValueError):
            continue
        if c.content_key == content_key or content_key in (c.review_keys or {}).values():
            return c
    return None


def _stamp_was(store_dir, content_key: str, fc: dict, *, kind: str = "claim") -> dict:
    """Stamp `was` (the pristine value) onto each text-target correction that has
    `text` but no `was`. Numeric/unknown paths and non-claim kinds are untouched."""
    if kind != "claim" or not fc:
        return fc
    claim = None
    out = {}
    for path, corr in fc.items():
        if (isinstance(corr, dict) and "text" in corr and "was" not in corr
                and _field_is_text(Claim, path)):
            if claim is None:
                claim = _claim_by_content_key(store_dir, content_key)
            if claim is not None:
                out[path] = {**corr, "was": _get_path(claim, path)}
                continue
        out[path] = corr
    return out


def import_reviews(store_dir: str | Path, export_file: str | Path, slug: str) -> dict:
    incoming = json.loads(Path(export_file).read_text(encoding="utf-8"))
    rp = reviews_path(store_dir, slug)
    rp.parent.mkdir(parents=True, exist_ok=True)
    current = json.loads(rp.read_text(encoding="utf-8")) if rp.exists() else {}
    for section in ("studies", "claim_families", "estimands", "claims"):
        merged = dict(current.get(section) or {})
        for key, entry in (incoming.get(section) or {}).items():
            if section == "claims":
                entry = _normalize_corrections(entry)
                fc = entry.get("field_corrections")
                if fc:
                    entry = {**entry, "field_corrections": _stamp_was(store_dir, key, fc)}
            prior = merged.get(key) or {}
            merged[key] = {**prior, **entry}
        current[section] = merged
    # Notes and flags on the completeness check; screening decisions and counts given by
    # hand; findings added by hand, which are then written into this project too.
    for section in ("abstract_checks", "screening", "hand_counts", "added_findings"):
        if incoming.get(section):
            current[section] = {**(current.get(section) or {}), **incoming[section]}
    rp.write_text(json.dumps(current, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    if incoming.get("added_findings"):
        from living_evidence.tools.claims.added import put_back_added
        put_back_added(store_dir)
    return {section: len(incoming.get(section) or {}) for section in
            ("studies", "claim_families", "estimands", "claims")}


_VERDICTS = ("approve", "reject", "flag")


def record_verdict(store_dir: str | Path, slug: str, content_key: str, verdict: str, *,
                   kind: str = "claim", note: str = "", corrections: dict | None = None,
                   relevance_disposition: str | None = None) -> dict:
    """Merge one human verdict into reviews/<slug>.json (claim or study section).
    Validates content_key against the store before writing; never clobbers
    unrelated entries. Returns the post-write rollup. Raises ValueError on an
    invalid verdict/kind or an unknown content_key."""
    if verdict not in _VERDICTS:
        raise ValueError(f"invalid verdict: {verdict!r} (expected one of {_VERDICTS})")
    valid_kinds = ("claim", "estimate", "estimand", "claim_family", "study")
    if kind not in valid_kinds:
        raise ValueError(f"invalid kind: {kind!r} (expected one of {valid_kinds})")
    if relevance_disposition not in (None, "protocol_specific", "out_of_scope", "uncertain"):
        raise ValueError(f"invalid relevance disposition: {relevance_disposition!r}")
    if kind not in ("claim", "estimate") and relevance_disposition is not None:
        raise ValueError("claim relevance can only be recorded for an Estimate")
    store = Path(store_dir)

    def _safe_read(p):
        try:
            return read_node(p)
        except (OSError, ValueError):
            return None

    if kind in ("claim", "estimate", "estimand", "claim_family"):
        nodes = [n for cf in human_review_candidate_paths(store)
                 if (n := _safe_read(cf)) is not None]
        scope = {"estimate": "estimate", "estimand": "estimand",
                 "claim_family": "family"}.get(kind)
        keys = ({(n.review_keys or {}).get(scope) for n in nodes}
                if scope else {n.content_key for n in nodes})
        if content_key not in keys:
            raise ValueError(f"content_key not found for {kind}: {content_key}")
        section = {"estimand": "estimands", "claim_family": "claim_families"}.get(
            kind, "claims")
    else:
        keys = {study_content_key(n.identifiers)
                for sf in (store / "studies").glob("s_*.json")
                if (n := _safe_read(sf)) is not None}
        if content_key not in keys:
            raise ValueError(f"content_key not found in studies: {content_key}")
        section = "studies"

    entry: dict = {"verdict": verdict}
    if note:
        entry["note"] = note
    if relevance_disposition is not None:
        entry["relevance_disposition"] = relevance_disposition
        entry["relevance_reason"] = note or "human adjudication"
        entry["adjudicated_at"] = datetime.now(timezone.utc).isoformat()
    if corrections:
        fc = {path: parse_correction(raw) for path, raw in corrections.items()}
        entry["field_corrections"] = _stamp_was(
            store_dir, content_key, fc,
            kind="claim" if kind in ("claim", "estimate") else kind)

    rp = reviews_path(store_dir, slug)
    rp.parent.mkdir(parents=True, exist_ok=True)
    current = json.loads(rp.read_text(encoding="utf-8")) if rp.exists() else {}
    sect = dict(current.get(section) or {})
    # A new verdict or text correction is not an implicit relevance
    # re-adjudication. Preserve the earlier human scope decision unless this
    # call explicitly supplied a replacement.
    sect[content_key] = {**(sect.get(content_key) or {}), **entry}
    current[section] = sect
    rp.write_text(json.dumps(current, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    present = set()
    for cf in human_review_candidate_paths(store):
        n = _safe_read(cf)
        if n is not None:
            present.add(n.content_key)
            present.update((n.review_keys or {}).values())
    present.discard(None)
    return Overlay.load(rp).rollup(present)
