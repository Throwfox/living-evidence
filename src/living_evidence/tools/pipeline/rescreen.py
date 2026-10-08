"""Re-screen the STORED corpus against the active design-focus exclusion.

FIND screens new papers at intake (`run_find_digest`), but a study already in
`studies/` whose class is changed afterwards — a manual reclassification, a focus
change, or a re-judge — is never re-evaluated by FIND: its source watermark has
passed, so incremental FIND will not look at it again. The reclassification then
strands the study (and its already-extracted claims) in the synthesis even though
the active focus excludes it.

`rescreen_store` closes that gap: it ejects any stored study whose current
`study_class`/`study_design` (or the class both reviewers agreed on, kept on its
`relevance`) is in the excluded set, moving it to `_rejected/`
with the same reason FIND uses and cascade-deleting its claim files, so a
reclassification propagates the same way an intake screen would have.
"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from living_evidence.tools.find.relevance import mark_excluded
from living_evidence.tools.schema.mdio import read_node, write_node
from living_evidence.tools.sources.design import excluded_match


def _excluded_match(study, excluded: "set[str]") -> "str | None":
    """The class or design subtype that puts this study in the excluded set, or
    None. Class is checked before design (mirrors `run_find_digest`).

    The stored class/design is checked first, then the class/design the reviewers
    assessed (kept on `study.relevance` when PubMed's class differed) - except any
    field flagged in `relevance.unconfirmed_fields`, which only one reviewer
    supplied and so never excludes (same rule as `run_find_digest`)."""
    matched = excluded_match(study.study_class, study.study_design, excluded)
    if matched is not None:
        return matched
    rel = study.relevance
    if rel is None:
        return None
    return excluded_match(
        None if "study_class" in rel.unconfirmed_fields else rel.study_class,
        None if "study_design" in rel.unconfirmed_fields else rel.study_design,
        excluded)


def rescreen_store(store_dir, excluded_tiers, *, scope_label: str = "") -> dict:
    """Eject stored studies now in the excluded set; cascade-delete their claims.

    Scans BOTH `studies/` and `_queue/` (a queued study already passed the design
    screen + judge, so its class is set and it can be stranded by a later
    reclassification exactly like an accepted one). Each match is written to
    `_rejected/` and removed from both non-target buckets — mirroring `_place()`
    hygiene in `find_digest.py` so no stale copy lingers.

    Returns ``{"rescreened": n, "claims_purged": m, "ejected": [study_id, ...]}``.
    The study's prior judge verdict is preserved on the rejected record (see
    `mark_excluded`): its confidence/trace/backend survive and the verdict is
    appended to the reason. The rejection itself is stamped
    `screening_method="rescreen_class_rule"` with a fresh `screened_at`.

    A no-op (nothing matches) returns zeroes and an empty list — safe to run on
    every refresh. The downstream analysis stages (canonicalize/mismatch/…) must
    be re-run by the caller to drop the purged claims from the synthesis.

    Cost note: the claim cascade re-globs `claims/` per ejected study, and falls
    back to reading each claim when `study.claims` is empty/out-of-sync — worst
    case O(ejected × total_claims) `read_node`s. Fine at corpus scale; the
    `cp.stem in ids` fast path short-circuits whenever the link list is populated.
    """
    store = Path(store_dir)
    studies_dir = store / "studies"
    queue_dir = store / "_queue"
    rejected_dir = store / "_rejected"
    claims_dir = store / "claims"
    excluded = set(excluded_tiers)
    now = datetime.now(timezone.utc).isoformat()   # one timestamp for the whole run

    rescreened = 0
    claims_purged = 0
    ejected: list[str] = []

    for src_dir in (studies_dir, queue_dir):
        if not src_dir.exists():
            continue
        for p in sorted(src_dir.glob("s_*.json")):
            study = read_node(p)
            matched = _excluded_match(study, excluded)
            if matched is None:
                continue

            # Cascade-delete this study's claims. `study.claims` is authoritative,
            # but scan by study_id too so an out-of-sync link list leaves no orphan.
            ids = set(study.claims)
            if claims_dir.exists():
                for cp in sorted(claims_dir.glob("c_*.json")):
                    if cp.stem in ids or read_node(cp).study_id == study.study_id:
                        cp.unlink(missing_ok=True)
                        claims_purged += 1

            rejected_dir.mkdir(parents=True, exist_ok=True)
            study = study.model_copy(update={
                "claims": [],
                "relevance": mark_excluded(study.relevance, matched, scope_label).model_copy(update={
                    "screened_at": now,
                    "screening_method": "rescreen_class_rule"}),
            })
            write_node(study, rejected_dir / f"{study.study_id}.json")
            # Remove from both non-target buckets (a study_id should live in one
            # bucket; clear both defensively so nothing double-counts downstream).
            (studies_dir / f"{study.study_id}.json").unlink(missing_ok=True)
            (queue_dir / f"{study.study_id}.json").unlink(missing_ok=True)
            rescreened += 1
            ejected.append(study.study_id)

    return {"rescreened": rescreened, "claims_purged": claims_purged,
            "ejected": ejected}
