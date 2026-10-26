"""apply_vocab_edits: write reviewer vocab edits (promote / relabel / merge) to the
central vocab store.  Dry-run by default; snapshots vocab to .backups/ before any
write when apply=True.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Callable

from living_evidence.tools.audit import utc_now
from living_evidence.tools.claims.curation import active_claims_dir
from living_evidence.tools.normalize.governance import DIMENSIONS, vocabulary_identity
from living_evidence.tools.normalize.vocab import VOCAB_ROOT, Vocab
from living_evidence.tools.normalize.vocab import MANIFEST_FILE, VocabEntry, normalize_alias


def _atomic_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(value, indent=2, ensure_ascii=False, default=str) + "\n",
                   encoding="utf-8")
    tmp.replace(path)


def _reconcile_claim_references(pool_path: Path, pool_data: dict[str, Any],
                                outcomes: list[dict[str, Any]]) -> int:
    """Remove proposal references after review and update their Claim codes."""
    try:
        store = pool_path.parents[2]
    except IndexError:
        return 0
    if pool_path.parent.name != "proposal-pools" or pool_path.parent.parent.name != "_audit":
        return 0
    outcome_by_id = {row["proposal_id"]: row for row in outcomes
                     if row.get("action") in {"publish", "reject"}}
    impacted: set[str] = set()
    for proposal_id, outcome in outcome_by_id.items():
        pool_row = (pool_data.get("records") or {}).get(proposal_id) or {}
        claim_ids = {occ.get("claim_id") for occ in pool_row.get("occurrences", [])
                     if occ.get("claim_id")}
        for claim_id in claim_ids:
            path = active_claims_dir(store) / f"{claim_id}.json"
            if not path.exists():
                continue
            try:
                claim = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            refs = dict(claim.get("proposal_refs") or {})
            matched_paths = [field for field, value in refs.items()
                             if value == proposal_id]
            if not matched_paths:
                continue
            for field_path in matched_paths:
                new_code = outcome.get("code") if outcome["action"] == "publish" else None
                if field_path in {"population", "intervention", "comparator", "outcome"}:
                    facet = dict(claim.get(field_path) or {})
                    facet["code"] = new_code
                    claim[field_path] = facet
                else:
                    codes = dict(claim.get("codes") or {})
                    if new_code is None:
                        codes.pop(field_path, None)
                    else:
                        codes[field_path] = new_code
                    claim["codes"] = codes
                refs.pop(field_path, None)
            claim["proposal_refs"] = refs
            if outcome["action"] == "reject":
                reasons = set(claim.get("review_reasons") or [])
                reasons.add(f"normalize: proposal {proposal_id} rejected by vocabulary review")
                claim["review_reasons"] = sorted(reasons)
                claim["needs_review"] = True
                claim["code_status"] = "provisional"
            _atomic_json(path, claim)
            impacted.add(claim_id)
    return len(impacted)


def apply_proposal_review(
    package: dict[str, Any], vocab_root: Path | None = None, *, apply: bool = False,
    now: str | None = None, activation_hook: Callable[[], None] | None = None,
) -> dict[str, Any]:
    """Review a version-bound proposal delta and atomically activate one release.

    ``package`` contains ``delta`` and ``decisions`` keyed by proposal id.  The
    active vocabulary is switched by replacing one manifest only after every
    dimension file has been staged and validated.
    """
    root = Path(vocab_root) if vocab_root is not None else VOCAB_ROOT
    delta = package.get("delta")
    if not isinstance(delta, dict):
        raise ValueError("proposal review package requires an embedded delta")
    decisions = package.get("decisions") or {}
    if not isinstance(decisions, dict):
        raise ValueError("proposal review decisions must be an object")
    current = vocabulary_identity(root, DIMENSIONS)
    base = delta.get("base_vocabulary") or {}
    if base.get("fingerprint") != current["fingerprint"]:
        raise ValueError("stale proposal delta: base vocabulary fingerprint does not match")
    proposals = {row.get("proposal_id"): row for row in delta.get("proposals", [])
                 if isinstance(row, dict) and row.get("proposal_id")}
    unknown = sorted(set(decisions) - set(proposals))
    if unknown:
        raise ValueError(f"review decisions reference unknown proposals: {unknown}")

    entries = {dim: dict(Vocab.load(dim, root=root).entries) for dim in DIMENSIONS}
    outcomes: list[dict[str, Any]] = []
    published = rejected = skipped = 0
    for proposal_id, decision in decisions.items():
        action = (decision or {}).get("action")
        row = proposals[proposal_id]
        if action == "reject":
            rejected += 1
            outcomes.append({"proposal_id": proposal_id, "action": "reject",
                             "reason": (decision or {}).get("reason")})
            continue
        if action != "publish":
            skipped += 1
            outcomes.append({"proposal_id": proposal_id, "action": "skip",
                             "reason": "decision must be publish or reject"})
            continue
        dim = row.get("dimension")
        if dim not in DIMENSIONS:
            raise ValueError(f"proposal {proposal_id} has invalid dimension")
        raw = {**(row.get("entry") or {}), **((decision or {}).get("entry") or {}),
               "status": "validated"}
        entry = VocabEntry(**raw)
        existing = entries[dim].get(entry.code)
        if existing is not None and existing.model_dump() != entry.model_dump():
            raise ValueError(f"proposal {proposal_id} collides with existing code {entry.code}")
        wanted = {normalize_alias(entry.label),
                  *(normalize_alias(value) for value in entry.synonyms)}
        for other in entries[dim].values():
            if other.code == entry.code:
                continue
            have = {normalize_alias(other.label),
                    *(normalize_alias(value) for value in other.synonyms)}
            if wanted & have:
                raise ValueError(
                    f"proposal {proposal_id} label/synonym collides with {other.code}")
        cross_dimension_conflicts = []
        for other_dim, other_entries in entries.items():
            if other_dim == dim:
                continue
            for other in other_entries.values():
                have = {normalize_alias(other.label),
                        *(normalize_alias(value) for value in other.synonyms)}
                if other.code == entry.code or wanted & have:
                    cross_dimension_conflicts.append({
                        "dimension": other_dim, "code": other.code,
                        "code_collision": other.code == entry.code,
                        "alias_collision": bool(wanted & have),
                    })
        if (cross_dimension_conflicts
                and not (decision or {}).get("allow_cross_dimension_collision")):
            raise ValueError(
                f"proposal {proposal_id} has cross-dimension collision; "
                "explicit allow_cross_dimension_collision is required")
        entries[dim][entry.code] = entry
        published += 1
        outcomes.append({"proposal_id": proposal_id, "action": "publish",
                         "dimension": dim, "code": entry.code,
                         "cross_dimension_conflicts": cross_dimension_conflicts})

    preview = {
        "schema_version": 1, "delta_id": delta.get("delta_id"),
        "base_vocabulary": current, "published": published, "rejected": rejected,
        "promoted": published, "relabeled": 0, "merged": 0,
        "skipped": skipped, "outcomes": outcomes, "diff": outcomes,
        "backups": [], "impacted_claims": 0, "applied": False,
    }
    if not apply:
        return preview

    stamp = re.sub(r'[^A-Za-z0-9_.-]', "-", now or utc_now())
    stage = root / ".releases" / f".staging-{stamp}-{delta.get('delta_id', 'delta')}"
    stage.mkdir(parents=True, exist_ok=False)
    for dim in DIMENSIONS:
        payload = [entry.model_dump() for entry in
                   sorted(entries[dim].values(), key=lambda value: value.code)]
        _atomic_json(stage / f"{dim}.json", payload)
    staged_identity = vocabulary_identity(stage, DIMENSIONS)
    version = f"vocab-{stamp}-{staged_identity['fingerprint'][:12]}"
    final_dir = root / ".releases" / version
    stage.replace(final_dir)
    manifest = {
        "schema_version": 1, "version": version,
        "fingerprint": staged_identity["fingerprint"],
        "release_dir": f".releases/{version}", "dimensions": list(DIMENSIONS),
        "parent_version": current["version"],
        "parent_fingerprint": current["fingerprint"],
        "delta_id": delta.get("delta_id"), "activated_at": utc_now(),
        "review_outcomes": outcomes,
    }
    if activation_hook is not None:
        activation_hook()
    manifest_path = root / MANIFEST_FILE
    if manifest_path.exists():
        backup = root / ".backups" / f"manifest-{stamp}.json"
        backup.parent.mkdir(parents=True, exist_ok=True)
        backup.write_bytes(manifest_path.read_bytes())
    _atomic_json(manifest_path, manifest)

    pool_path = delta.get("pool_path")
    impacted_claims = 0
    if isinstance(pool_path, str) and Path(pool_path).exists():
        try:
            pool_path_obj = Path(pool_path)
            pool_data = json.loads(pool_path_obj.read_text(encoding="utf-8"))
            if pool_data.get("pool_id") == delta.get("pool_id"):
                for outcome in outcomes:
                    if outcome["action"] not in {"publish", "reject"}:
                        continue
                    row = (pool_data.get("records") or {}).get(outcome["proposal_id"])
                    if row is not None:
                        row["status"] = ("published" if outcome["action"] == "publish"
                                         else "rejected_by_review")
                        row["reviewed_at"] = utc_now()
                        row["review_outcome"] = outcome
                _atomic_json(pool_path_obj, pool_data)
                impacted_claims = _reconcile_claim_references(
                    pool_path_obj, pool_data, outcomes)
        except (OSError, json.JSONDecodeError):
            # The activated manifest remains the authoritative publication audit.
            pass
    return {**preview, "applied": True, "version": version,
            "fingerprint": staged_identity["fingerprint"],
            "manifest": str(manifest_path), "release_dir": str(final_dir),
            "impacted_claims": impacted_claims}


def _norm(v: str | None) -> str:
    """Casefold for collision detection — same normalization as Vocab.match."""
    return (v or "").strip().lower()


def _collision(vocab: Vocab, values: list[str], exclude: set[str]) -> str | None:
    """Return the code of an entry (not in `exclude`) whose label/synonym equals
    (casefold) any of `values`, or None."""
    vals = {_norm(v) for v in values if v}
    for code, e in vocab.entries.items():
        if code in exclude:
            continue
        if _norm(e.label) in vals:
            return code
        if any(_norm(s) in vals for s in e.synonyms):
            return code
    return None


def _impacted(root: Path, codes_by_dim: dict[str, set[str]]) -> int:
    """Count claims across all stores that have a facet code in the touched set."""
    stores = root.parent / "stores"
    facet_dim = {
        "population": "populations",
        "intervention": "interventions",
        "comparator": "comparators",
        "outcome": "outcomes",
    }
    n = 0
    if not stores.exists():
        return 0
    for cf in stores.glob("*/claims/c_*.json"):
        try:
            d = json.loads(cf.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for facet, dim in facet_dim.items():
            code = (d.get(facet) or {}).get("code")
            if code and code in codes_by_dim.get(dim, set()):
                n += 1
                break
    return n


def apply_vocab_edits(
    edits: dict,
    vocab_root: Path | None = None,
    *,
    apply: bool = False,
    now: str | None = None,
) -> dict:
    """Apply reviewer vocab edits (promote / relabel / merge) to the central vocab.

    Parameters
    ----------
    edits:
        ``{dimension: {code: {"promote"?: bool, "label"?: str|None,
        "merge_into"?: str|None}}}``
    vocab_root:
        Override for the vocab directory (defaults to ``VOCAB_ROOT``).
    apply:
        If False (default) compute counts + diff but write nothing.
    now:
        Timestamp string injected by the caller, used as the backup filename
        suffix.  Defaults to ``"snapshot"`` when apply=True and now is None.

    Returns
    -------
    dict with keys: promoted, relabeled, merged, skipped, diff, backups,
    impacted_claims.
    """
    if isinstance(edits, dict) and "delta" in edits and "decisions" in edits:
        return apply_proposal_review(
            edits, vocab_root=vocab_root, apply=apply, now=now)
    root = Path(vocab_root) if vocab_root is not None else VOCAB_ROOT
    counts: dict[str, int] = {"promoted": 0, "relabeled": 0, "merged": 0, "skipped": 0}
    diff: list[dict] = []
    backups: list[str] = []
    touched_codes: dict[str, set[str]] = {}

    for dim, dim_edits in (edits or {}).items():
        vocab = Vocab.load(dim, root=root)
        changed = False

        # Process merges LAST within a dimension so a merge sees the target's
        # final state (a target relabeled/promoted in the same edits file is
        # applied first). Stable sort preserves insertion order within each group.
        ordered = sorted((dim_edits or {}).items(),
                         key=lambda kv: 1 if (kv[1] or {}).get("merge_into") else 0)
        for code, op in ordered:
            entry = vocab.entries.get(code)
            if entry is None:
                counts["skipped"] += 1
                diff.append({"dim": dim, "code": code, "action": "skip",
                             "reason": "code not found"})
                continue

            # Only provisional entries are mutable
            if entry.status == "validated":
                counts["skipped"] += 1
                diff.append({"dim": dim, "code": code, "action": "skip",
                             "reason": "entry is validated"})
                continue

            merge_into = (op or {}).get("merge_into")
            new_label = (op or {}).get("label")

            # --- merge_into ---
            if merge_into:
                target = vocab.entries.get(merge_into)
                if target is None:
                    counts["skipped"] += 1
                    diff.append({"dim": dim, "code": code, "action": "skip",
                                 "reason": "merge target missing"})
                    continue
                # Collision preflight: would folding entry's label+synonyms
                # collide with any third entry?
                folded = [entry.label, *entry.synonyms]
                col = _collision(vocab, folded, {entry.code, target.code})
                if col:
                    counts["skipped"] += 1
                    diff.append({"dim": dim, "code": code, "action": "skip",
                                 "reason": f"label/synonym collides with {col}"})
                    continue
                if apply:
                    have = {_norm(s) for s in target.synonyms} | {_norm(target.label)}
                    for v in folded:
                        if _norm(v) and _norm(v) not in have:
                            target.synonyms.append(v)
                            have.add(_norm(v))
                    del vocab.entries[entry.code]
                counts["merged"] += 1
                changed = True
                touched_codes.setdefault(dim, set()).add(code)
                diff.append({"dim": dim, "code": code, "action": "merge",
                             "into": merge_into})
                continue

            # --- relabel ---
            if new_label and _norm(new_label) != _norm(entry.label):
                col = _collision(vocab, [new_label], {entry.code})
                if col:
                    counts["skipped"] += 1
                    diff.append({"dim": dim, "code": code, "action": "skip",
                                 "reason": f"label collides with {col}"})
                    continue
                if apply:
                    entry.label = new_label
                counts["relabeled"] += 1
                changed = True
                touched_codes.setdefault(dim, set()).add(code)
                diff.append({"dim": dim, "code": code, "action": "relabel",
                             "label": new_label})

            # --- promote ---
            if (op or {}).get("promote") and entry.status != "validated":
                if apply:
                    entry.status = "validated"
                counts["promoted"] += 1
                changed = True
                touched_codes.setdefault(dim, set()).add(code)
                diff.append({"dim": dim, "code": code, "action": "promote"})

        # Write + backup only when apply=True and something changed
        if apply and changed:
            ts = now or "snapshot"
            bdir = root / ".backups"
            bdir.mkdir(parents=True, exist_ok=True)
            # `ts` is typically an ISO8601 timestamp containing ':' (and possibly
            # other chars illegal in Windows filenames); sanitize for the filename
            # only. The caller's original `now` is still what lands in the ledger.
            safe_ts = re.sub(r'[<>:"/\\|?*]', "-", ts)
            backup_path = bdir / f"{dim}-{safe_ts}.json"
            # Snapshot the PRE-mutation file (vocab.path still holds old bytes
            # because vocab.save() has not been called yet)
            backup_path.write_bytes(vocab.path.read_bytes())
            backups.append(str(backup_path))
            vocab.save()

    impacted = _impacted(root, touched_codes) if touched_codes else 0

    return {
        **counts,
        "diff": diff,
        "backups": backups,
        "impacted_claims": impacted,
    }
