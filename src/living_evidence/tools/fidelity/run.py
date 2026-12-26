"""FIDELITY runner: per study, compare the headline (title + abstract) against
the study's full-text-extracted claims and record where the headline overstates
them. Fail-OPEN (judge unreachable -> unjudged) and fail-SOFT (an unloadable
claim or one study erroring never aborts the run).
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from living_evidence.tools.fidelity.judge import FidelityJudge, FidelityUnreachable
from living_evidence.tools.claims.curation import active_claim_paths
from living_evidence.tools.progress import _noop
from living_evidence.tools.schema.mdio import read_node, write_node
from living_evidence.tools.schema.models import HeadlineClaim, HeadlineFidelity

# Worst-first: index 0 is the worst verdict.
WORST_FIRST = ("unsupported", "overclaim", "caveat_omitted", "supported")
# Why a study was not judged. The first four add up to "unjudged"; "unreadable"
# counts study files that could not be opened, which are in no other count.
NOT_JUDGED = ("no_full_text", "no_findings", "no_statement", "no_answer", "unreadable")


def rollup_verdict(verdicts) -> str:
    present = [v for v in verdicts if v in WORST_FIRST]
    for v in WORST_FIRST:
        if v in present:
            return v
    return "unjudged"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _claim_brief(c) -> dict:
    f = c.finding
    return {
        "claim_id": c.claim_id,
        "population": c.population.label if c.population else None,
        "intervention": c.intervention.label if c.intervention else None,
        "comparator": c.comparator.label if c.comparator else None,
        "outcome": c.outcome.label if c.outcome else None,
        "effect": f.effect if f else None,
        "value": f.value if f else None,
        "ci": list(f.ci) if (f and f.ci) else None,
        "direction": f.direction if f else None,
        "fetched": c.provenance.fetched if c.provenance else None,
    }


def _claims_for(store: Path, study_id: str) -> list:
    out = []
    for cf in active_claim_paths(store):
        try:
            c = read_node(cf)
        except Exception:
            continue                      # fail-soft: skip unloadable claim files
        if getattr(c, "study_id", None) == study_id:
            out.append(c)
    return out


def _has_full_text(store: Path, study) -> bool:
    from living_evidence.tools.pipeline.extract_run import local_fulltext_path
    return local_fulltext_path(store / "fulltext", study.study_id, study=study) is not None


def _provenance(briefs) -> str:
    vals = {b.get("fetched") for b in briefs if b.get("fetched")}
    if not vals:
        return "none"
    if vals == {"full-text"}:
        return "full-text"
    if vals == {"abstract"}:
        return "abstract"
    return "mixed"


def run_fidelity(store_dir, judge: FidelityJudge, now: str | None = None, *,
                 on_progress: Callable = _noop) -> dict:
    store = Path(store_dir)
    now = now or _now()
    counts = {k: 0 for k in ("supported", "overclaim", "unsupported",
                             "caveat_omitted", "unjudged")}
    reasons = {k: 0 for k in NOT_JUDGED}
    rows = []

    study_files = sorted((store / "studies").glob("s_*.json"))
    _n = len(study_files)
    for _k, sf in enumerate(study_files, 1):
        on_progress({"phase": "fidelity", "i": _k, "n": _n, "item": sf.stem})
        try:
            study = read_node(sf)
        except Exception:
            reasons["unreadable"] += 1
            continue                      # fail-soft: skip unloadable study file
        reason = None
        claims = _claims_for(store, study.study_id)
        if not claims:
            reason = "no_findings" if _has_full_text(store, study) else "no_full_text"
            hf = HeadlineFidelity(verdict="unjudged", fetched="none",
                                  note="no full-text claims to compare", judged_at=now)
        else:
            briefs = [_claim_brief(c) for c in claims]
            valid_ids = {b["claim_id"] for b in briefs}
            try:
                res = judge.judge(study.title or "", study.body or "", briefs)
            except FidelityUnreachable:
                res = None
            if res is None:
                reason = "no_answer"
                hf = HeadlineFidelity(verdict="unjudged",
                                      note="judge unreachable", judged_at=now,
                                      fetched=_provenance(briefs))
            else:
                hcs = []
                for h in res.get("headline_claims", []):
                    mapped = [m for m in h.get("mapped_claim_ids", []) if m in valid_ids]
                    hcs.append(HeadlineClaim(
                        text=h.get("text", ""), effect=h.get("effect"),
                        direction=h.get("direction"), population=h.get("population"),
                        outcome=h.get("outcome"), mapped_claim_ids=mapped,
                        verdict=h.get("verdict"), rationale=h.get("rationale")))
                verdict = rollup_verdict([h.verdict for h in hcs])
                if verdict == "unjudged":
                    reason = "no_answer" if hcs else "no_statement"
                hf = HeadlineFidelity(verdict=verdict, headline_claims=hcs,
                                      fetched=res.get("fetched") or _provenance(briefs),
                                      judged_at=now)
        study = study.model_copy(update={"headline_fidelity": hf})
        write_node(study, sf)
        counts[hf.verdict if hf.verdict in counts else "unjudged"] += 1
        if reason:
            reasons[reason] += 1
        rows.append({"study_id": study.study_id, "title": study.title,
                     "year": study.year, "study_type": study.study_type,
                     "verdict": hf.verdict, "fetched": hf.fetched, "note": hf.note,
                     "headline_claims": [h.model_dump(mode="json") for h in hf.headline_claims]})

    order = {v: i for i, v in enumerate(WORST_FIRST + ("unjudged",))}
    rows.sort(key=lambda r: order.get(r["verdict"], 99))
    art = {"studies": rows, "counts": counts}
    fdir = store / "fidelity"
    fdir.mkdir(parents=True, exist_ok=True)
    (fdir / "map.json").write_text(json.dumps(art, indent=2, ensure_ascii=False) + "\n",
                                   encoding="utf-8")
    summary = {"studies": len(rows), **counts, **reasons}
    return summary
