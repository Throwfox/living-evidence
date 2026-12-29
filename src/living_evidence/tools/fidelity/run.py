"""The abstract check: per study, compare the statements of the title and abstract
with the study's extracted findings.

Only statements of results are judged; background, recommendations and sample
descriptions are kept without a verdict. A result no finding backs is looked for
in the stored full text, which tells an extraction gap from a claim the paper does
not make. Fail-OPEN (judge unreachable -> unjudged) and fail-SOFT (an unloadable
claim or one study erroring never aborts the run).
"""
from __future__ import annotations

import hashlib
import json
import re
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from living_evidence.tools.fidelity.judge import FidelityJudge, FidelityUnreachable
from living_evidence.tools.claims.curation import active_claim_paths
from living_evidence.tools.file_memory import shared_node
from living_evidence.tools.parallel import side_by_side
from living_evidence.tools.progress import _noop
from living_evidence.tools.schema.mdio import read_node, write_node
from living_evidence.tools.schema.models import HeadlineClaim, HeadlineFidelity

METHOD = "abstract-check-v2"
# Worst-first: index 0 is the worst verdict. "not_extracted" and "words_only" say
# something about the extraction, not about the abstract.
WORST_FIRST = ("not_in_paper", "unsupported", "overclaim", "not_extracted", "words_only",
               "caveat_omitted", "supported")
VERDICTS = ("supported", "caveat_omitted", "overclaim", "not_extracted", "words_only",
            "not_in_paper", "unsupported")
KINDS = ("result", "sample", "other")
# Why a study was not judged. The first four add up to "unjudged"; "unreadable"
# counts study files that could not be opened, which are in no other count.
NOT_JUDGED = ("no_full_text", "no_findings", "no_statement", "no_answer", "unreadable")
# Digits that are no result: pointers to a figure, table or supplement, names (GLP-1,
# T2D, S21) and lengths of time.
_NOT_A_RESULT = re.compile(
    r"\b(?:supplementa\w+\s+|online\s+|e)?(?:fig(?:ure)?s?|tables?|appendi(?:x|ces)|files?)\.?\s*"
    r"[A-Z]?\d+[A-Za-z]?(?:\s*(?:[-–,;&]|and|to)\s*[A-Z]?\d+[A-Za-z]?\b)*"
    r"|[A-Za-z]-?\d+"
    r"|\b\d+(?:\s*(?:[-–]|to)\s*\d+)?[\s-]*(?:years?|months?|weeks?|days?)\b", re.IGNORECASE)


def rollup_verdict(verdicts) -> str:
    present = set(verdicts)
    return next((v for v in WORST_FIRST if v in present), "unjudged")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _claim_brief(c) -> dict:
    f, attributes, estimand = c.finding, c.estimate_attributes, c.estimand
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
        "time_frame": ((attributes.time_frame if attributes else None)
                       or (estimand.time_frame if estimand else None)),
        "analysis": attributes.analysis_id if attributes else None,
        "analysis_population": ((attributes.analysis_population if attributes else None)
                                or (estimand.analysis_population if estimand else None)),
        "fetched": c.provenance.fetched if c.provenance else None,
    }


def claims_by_study(store: Path) -> dict[str, list]:
    out: dict[str, list] = defaultdict(list)
    for path in active_claim_paths(store):
        try:
            claim = shared_node(path)
        except Exception:
            continue                      # fail-soft: skip unloadable claim files
        out[getattr(claim, "study_id", None)].append(claim)
    return out


def compared_sha256(study, claims) -> str:
    """Fingerprint of what a check compares: the title, the abstract and the findings."""
    briefs = sorted((_claim_brief(c) for c in claims), key=lambda b: b["claim_id"])
    return hashlib.sha256(json.dumps([study.title, study.body, briefs], sort_keys=True,
                                     default=str).encode()).hexdigest()


def check_is_current(row: dict, study, claims, aside=()) -> bool:
    """False when the abstract or the findings changed since this study's check. A
    check made before fingerprints were kept gives no evidence of a change. Setting
    repeats aside (`aside`) is no change: they say what the kept finding says."""
    recorded = row.get("compared_sha256")
    if recorded is None or recorded == compared_sha256(study, claims):
        return True
    return bool(aside) and recorded == compared_sha256(study, [*claims, *aside])


def _full_text(store: Path, study) -> str | None:
    from living_evidence.tools.pipeline.extract_run import local_fulltext
    return local_fulltext(store / "fulltext", study.study_id, study=study)


def _provenance(briefs) -> str:
    vals = {b.get("fetched") for b in briefs if b.get("fetched")}
    if not vals:
        return "none"
    if vals == {"full-text"}:
        return "full-text"
    if vals == {"abstract"}:
        return "abstract"
    return "mixed"


def _statement(raw: dict, valid_ids: set[str]) -> HeadlineClaim:
    kind = raw.get("kind") if raw.get("kind") in KINDS else "result"
    judged = kind == "result"
    return HeadlineClaim(
        text=raw.get("text") or "", effect=raw.get("effect"), direction=raw.get("direction"),
        population=raw.get("population"), outcome=raw.get("outcome"), kind=kind,
        main=judged and raw.get("main") is True,
        mapped_claim_ids=[m for m in raw.get("mapped_claim_ids") or [] if m in valid_ids],
        verdict=raw.get("verdict") if judged else None, rationale=raw.get("rationale"))


def _passage(paper: str, study, quote) -> str | None:
    """The quote, when it stands in the paper outside its title and abstract."""
    from living_evidence.tools.extract.chunks import source_quote_matches
    if not isinstance(quote, str) or not quote.strip():
        return None
    found = source_quote_matches(paper, quote)
    own = f"{study.title or ''}\n{study.body or ''}"
    if not found or (len(found) == 1 and source_quote_matches(own, quote)):
        return None
    return paper[found[-1][0]:found[-1][1]]


def _look_in_paper(judge, study, paper: str, statements: list[HeadlineClaim]) -> list[HeadlineClaim]:
    """Settle results no finding backs. The paper decides: an answer counts only with
    a passage that is really in it, and the result is "in numbers" only if that
    passage prints one; a passage without a number shows it in words."""
    try:
        answers = judge.locate([s.text for s in statements], paper)
    except FidelityUnreachable:
        answers = None
    by_number = {a.get("n"): a for a in answers or [] if isinstance(a, dict)}
    settled = []
    for number, statement in enumerate(statements, 1):
        answer = by_number.get(number) or {}
        reported, note = answer.get("reported"), answer.get("rationale")
        update: dict = {"paper_note": "Not settled: the look in the paper gave no usable answer."}
        if reported == "absent":
            update = {"verdict": "not_in_paper",
                      "paper_note": note or "The stored full text does not report this result."}
        elif reported in ("numbers", "words"):
            passage = _passage(paper, study, answer.get("quote"))
            if passage is None:
                update = {"paper_note": "Not settled: the passage given is not in the paper's own text."}
            else:
                printed = reported == "numbers" and re.search(r"\d", _NOT_A_RESULT.sub("", passage))
                update = {"verdict": "not_extracted" if printed else "words_only",
                          "paper_quote": passage, "paper_note": note or "Found in the paper."}
        settled.append(statement.model_copy(update=update))
    return settled


def _check(store: Path, study, claims: list, judge, now: str) -> tuple[HeadlineFidelity, str | None]:
    """One study's result, and why it has no verdict (None when it has one)."""
    if not claims:
        reason = "no_findings" if _full_text(store, study) is not None else "no_full_text"
        return HeadlineFidelity(verdict="unjudged", fetched="none", judged_at=now,
                                note="no full-text claims to compare"), reason
    briefs = [_claim_brief(c) for c in claims]
    fetched = _provenance(briefs)
    try:
        answer = judge.judge(study.title or "", study.body or "", briefs)
    except FidelityUnreachable:
        answer = None
    if answer is None:
        return HeadlineFidelity(verdict="unjudged", note="judge unreachable", judged_at=now,
                                fetched=fetched), "no_answer"
    ids = {b["claim_id"] for b in briefs}
    statements = [_statement(raw, ids) for raw in answer.get("headline_claims") or []]
    open_ = [i for i, s in enumerate(statements) if s.verdict == "unsupported"]
    if open_ and callable(getattr(judge, "locate", None)):
        paper = _full_text(store, study)
        if paper:
            for i, settled in zip(open_, _look_in_paper(judge, study, paper,
                                                        [statements[i] for i in open_])):
                statements[i] = settled
    verdict = rollup_verdict([s.verdict for s in statements])
    reason = None
    if verdict == "unjudged":
        reason = "no_answer" if any(s.kind == "result" for s in statements) else "no_statement"
    return HeadlineFidelity(verdict=verdict, headline_claims=statements, fetched=fetched,
                            judged_at=now), reason


def load_rows(store) -> list[dict]:
    """The saved result of every checked study."""
    try:
        saved = json.loads((Path(store) / "fidelity" / "map.json").read_text(encoding="utf-8"))
        return [row for row in saved["studies"] if isinstance(row, dict)]
    except (OSError, ValueError, KeyError, TypeError):
        return []


def run_fidelity(store_dir, judge: FidelityJudge, now: str | None = None, *,
                 on_progress: Callable = _noop, study_ids: list[str] | None = None,
                 workers: int = 1) -> dict:
    """Check every study, or only `study_ids` while the others keep their results.
    The counts returned are always those of all studies. `workers` studies are checked
    at the same time; the files are written by this thread, in order."""
    store = Path(store_dir)
    now = now or _now()
    study_files = sorted((store / "studies").glob("s_*.json"))
    rows: list[dict] = []
    if study_ids is not None:
        unknown = sorted(set(study_ids) - {f.stem for f in study_files})
        if unknown:
            raise ValueError(f"no such study in this project: {', '.join(unknown)}")
        study_files = [f for f in study_files if f.stem in set(study_ids)]
        rows = [row for row in load_rows(store) if row.get("study_id") not in set(study_ids)]
    by_study = claims_by_study(store)
    unreadable = 0

    def check(path: Path):
        try:
            study = read_node(path)
        except Exception:
            return None                   # fail-soft: skip unloadable study file
        claims = by_study.get(study.study_id, [])
        return study, claims, *_check(store, study, claims, judge, now)

    with side_by_side(check, study_files, workers) as checked:
        for k, sf in enumerate(study_files, 1):
            on_progress({"phase": "fidelity", "i": k, "n": len(study_files), "item": sf.stem})
            result = next(checked)
            if result is None:
                unreadable += 1
                continue
            study, claims, hf, reason = result
            write_node(study.model_copy(update={"headline_fidelity": hf}), sf)
            rows.append({"study_id": study.study_id, "title": study.title,
                         "year": study.year, "study_type": study.study_type,
                         "verdict": hf.verdict, "reason": reason, "fetched": hf.fetched, "note": hf.note,
                         "checked_at": now, "method": METHOD,
                         "compared_sha256": compared_sha256(study, claims),
                         "headline_claims": [h.model_dump(mode="json") for h in hf.headline_claims]})

    order = {v: i for i, v in enumerate(WORST_FIRST + ("unjudged",))}
    rows.sort(key=lambda r: (order.get(r.get("verdict"), 99), r.get("study_id") or ""))
    counts = {k: 0 for k in (*VERDICTS, "unjudged")}
    reasons = {k: 0 for k in NOT_JUDGED}
    for row in rows:
        counts[row.get("verdict") if row.get("verdict") in counts else "unjudged"] += 1
        if row.get("reason") in reasons:
            reasons[row["reason"]] += 1
    reasons["unreadable"] = unreadable
    fdir = store / "fidelity"
    fdir.mkdir(parents=True, exist_ok=True)
    target = fdir / "map.json"
    temporary = target.with_suffix(".tmp")
    temporary.write_text(json.dumps({"studies": rows, "counts": counts}, indent=2,
                                    ensure_ascii=False) + "\n", encoding="utf-8")
    temporary.replace(target)
    summary = {"studies": len(rows), **counts, **reasons}
    if study_ids is not None:
        summary["rechecked"] = sorted(set(study_ids))
    return summary
