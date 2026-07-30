"""apply_vocab_edits: write reviewer vocab edits (promote / relabel / merge) to the
central vocab store.  Dry-run by default; snapshots vocab to .backups/ before any
write when apply=True.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from living_evidence.tools.normalize.vocab import VOCAB_ROOT, Vocab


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
