"""The completeness check: per study, is every ratio or difference its title and abstract
print among its extracted findings?

Code compares the numbers (`compare.py`). A model is asked only about the ones code cannot
settle: a number printed without its interval, or one no finding says. Its answers are kept,
so a later run asks again only where the findings changed. Fail-OPEN (model unreachable ->
the rule's reading stands, marked "not settled") and fail-SOFT (an unloadable claim or one
study erroring never aborts the run).

`fidelity/map.json` holds each study with its numbers, `fidelity/matches.json` what the
abstract says about each finding. A check made before 2026-12-29 judged the authors' wording;
its verdicts stay in the file and only its ties between sentences and findings are still read.

The check is part of Extract, which checks each study once its findings are saved
(`check_study`). `run_fidelity` checks studies already extracted.
"""
from __future__ import annotations

import hashlib
import json
import re
from collections import defaultdict
from contextlib import nullcontext
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from living_evidence.tools.fidelity.compare import NOT_SETTLED, STATUSES, compare, matches_by_finding
from living_evidence.tools.fidelity.judge import FidelityJudge, FidelityUnreachable
from living_evidence.tools.fidelity.numbers import read_numbers, words_only
from living_evidence.tools.claims.curation import active_claim_paths
from living_evidence.tools.file_memory import shared_node
from living_evidence.tools.parallel import side_by_side
from living_evidence.tools.progress import _noop
from living_evidence.tools.schema.mdio import read_node

METHOD = "completeness-check-v1"
# Why a study has no numbers compared, or not all of them settled.
REASONS = ("no_full_text", "to_extract", "no_abstract", "no_number", "no_answer")
NOT_CHECKED = ("no_full_text", "to_extract")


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


def _reason_not_checked(store: Path, study, claims: list) -> str | None:
    """Why a study's abstract cannot be compared yet. A study whose full text was read and
    gave no finding can be: every number of its abstract is then missing."""
    from living_evidence.tools.extract.results import reading_state
    if any(claim.added_by_hand is None for claim in claims):
        return None
    return {"waiting": "no_full_text", "to_extract": "to_extract"}.get(reading_state(store, study, False))


def is_checked(store: Path, row: dict | None, study, claims: list, aside=()) -> bool:
    """Whether nothing is left to check for this study: its check is current, or there is
    nothing to compare its abstract with yet."""
    if _reason_not_checked(store, study, claims) is not None:
        return True
    # An older check had no finding to compare with, and a study without full text no number.
    return (row is not None and row.get("reason") not in (*NOT_CHECKED, "no_findings")
            and check_is_current(row, study, claims, aside))


# --- what an earlier answer still says ---------------------------------------------------------

def _older_answers(row: dict, numbers: list[dict], claims: list) -> dict[int, dict]:
    """A check that judged wording tied each sentence to findings. Where such a finding has
    the number printed in the sentence, that settles a number given without its interval."""
    by_id, answers = {c.claim_id: c for c in claims}, {}
    for number in numbers:
        printed = re.compile(rf"(?<![\d.]){re.escape(number['value'])}(?!\d)")
        ids = {cid for s in row.get("headline_claims") or [] if s.get("kind", "result") == "result"
               and printed.search((s.get("text") or "").replace("·", ".")) for cid in s.get("mapped_claim_ids") or []}
        if ids & by_id.keys():
            answer = {"is": "result", "claim_ids": sorted(ids), "how": "earlier check"}
            if compare([number], claims, {number["n"]: answer})[0]["status"] == "matched":
                answers[number["n"]] = answer
    return answers


def _answers(row: dict | None, numbers: list[dict], claims: list, *, current: bool) -> dict[int, dict]:
    """The answers of a study's saved check that still hold. An answer that names no finding
    holds while the findings are those it was given for."""
    if row is None:
        return {}
    if "numbers" not in row:
        return _older_answers(row, numbers, claims)
    key = lambda n: (n["value"], n["low"], n["high"], n["text"])        # noqa: E731
    saved = {key(n): n for n in row["numbers"] if n.get("how") in ("model", "earlier check")}
    here, answers = {c.claim_id for c in claims}, {}
    for number in numbers:
        old = saved.get(key(number))
        if old is None:
            continue
        kind = {"one_group": "one_group", "not_a_result": "other"}.get(old["status"], "result")
        if kind == "result" and not (set(old["claim_ids"]) <= here and (old["claim_ids"] or current)):
            continue
        answers[number["n"]] = {"is": kind, "claim_ids": old["claim_ids"], "note": old.get("note"), "how": old["how"]}
    return answers


def checked_numbers(row: dict | None, study, claims: list, aside=(), *, keep_missing: bool = False) -> list[dict]:
    """The numbers of a study's title and abstract compared with its findings as they are
    now, using the answers of its saved check. Calls no model. `keep_missing`: a number no
    finding reported stays so although the findings changed (one was added by hand)."""
    numbers, all_ = read_numbers(study.title, study.body), [*claims, *aside]
    current = keep_missing or (row is not None and check_is_current(row, study, claims, aside))
    return compare(numbers, all_, _answers(row, numbers, all_, current=current))


# --- the run -------------------------------------------------------------------------------------

def _ask(judge, study, open_: list[dict], claims: list) -> dict[int, dict]:
    try:
        answers = judge.settle(study.title or "", study.body or "", open_, [_claim_brief(c) for c in claims])
    except FidelityUnreachable:
        answers = None
    asked = {n["n"] for n in open_}
    return {a["n"]: {"is": a["is"], "claim_ids": [c for c in a.get("claim_ids") or [] if isinstance(c, str)],
                     "note": a.get("note") if isinstance(a.get("note"), str) else None}
            for a in answers or [] if isinstance(a, dict) and a.get("n") in asked
            and a.get("is") in ("result", "one_group", "other")}


def _unsettled(numbers: list[dict]) -> list[dict]:
    return [n for n in numbers if n["how"] == NOT_SETTLED]


def _row(study, claims: list, reason: str | None, numbers: list[dict], now: str) -> dict:
    if reason is None:
        if not (study.body or "").strip():
            reason = "no_abstract"
        elif _unsettled(numbers):
            reason = "no_answer"
        elif not any(n["status"] in ("matched", "different", "missing") for n in numbers):
            reason = "no_number"
    return {"study_id": study.study_id, "title": study.title, "year": study.year, "study_type": study.study_type,
            "reason": reason, "checked_at": now, "method": METHOD, "compared_sha256": compared_sha256(study, claims),
            "numbers": numbers, "words_only": 0 if reason in NOT_CHECKED else words_only(study.body)}


def count_rows(rows: list[dict]) -> dict[str, int]:
    """The numbers of all studies checked. Studies without full text or still to extract are
    counted apart and are in no other count."""
    counts = {"studies": len(rows), "checked": 0, "numbers": 0, **{status: 0 for status in STATUSES},
              "words_only": 0, **{reason: 0 for reason in REASONS}}
    for row in rows:
        if row.get("reason") in counts:
            counts[row["reason"]] += 1
        if row.get("reason") in NOT_CHECKED:
            continue
        counts["checked"] += 1
        counts["words_only"] += row.get("words_only") or 0
        for number in row.get("numbers") or []:
            counts[number["status"]] += 1
    counts["numbers"] = counts["matched"] + counts["different"] + counts["missing"]
    return counts


def _kept_for(store: Path) -> dict[str, str]:
    from living_evidence.tools.claims.repeats_store import read_record
    return {other["claim_id"]: keep for keep, others in read_record(store)["kept"].items() for other in others}


def _aside_by_study(store: Path) -> dict[str, list]:
    from living_evidence.tools.claims.repeats_store import set_aside_claims
    found: dict[str, list] = defaultdict(list)
    for claim in set_aside_claims(store):
        found[claim.study_id].append(claim)
    return found


def saved_counts(store_dir) -> dict[str, int]:
    """The totals saved with the last check, or after a finding was added by hand."""
    try:
        return json.loads((Path(store_dir) / "fidelity" / "map.json").read_text(encoding="utf-8")).get("counts") or {}
    except (OSError, ValueError, AttributeError):
        return {}


def load_rows(store) -> list[dict]:
    """The saved result of every checked study."""
    try:
        saved = json.loads((Path(store) / "fidelity" / "map.json").read_text(encoding="utf-8"))
        return [row for row in saved["studies"] if isinstance(row, dict)]
    except (OSError, ValueError, KeyError, TypeError):
        return []


def _write(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    temporary.replace(path)


def _load_matches(store: Path) -> dict[str, dict]:
    try:
        saved = json.loads((store / "fidelity" / "matches.json").read_text(encoding="utf-8"))["studies"]
        return saved if isinstance(saved, dict) else {}
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def abstract_matches(store_dir, studies: dict[str, Any], by_study: dict[str, list]) -> dict[str, dict[str, Any]]:
    """What the abstract says about each finding in use, for the dashboard: as the last check
    stored it, and worked out again by the same rules where the findings changed since or
    the check is an older one. Calls no model and writes nothing."""
    store = Path(store_dir)
    saved, rows = _load_matches(store), {row.get("study_id"): row for row in load_rows(store)}
    aside, kept_for, found = _aside_by_study(store), _kept_for(store), {}
    for study_id, study in studies.items():
        claims, others = by_study.get(study_id, []), aside.get(study_id, [])
        if not claims:
            continue
        entry = saved.get(study_id)
        if entry and entry.get("compared_sha256") in (compared_sha256(study, claims),
                                                      compared_sha256(study, [*claims, *others])):
            here = {c.claim_id for c in claims}
            found.update({cid: match for cid, match in (entry.get("findings") or {}).items() if cid in here})
        else:
            found.update(matches_by_finding(checked_numbers(rows.get(study_id), study, claims, others),
                                            claims, kept_for))
    return found


def _save(store: Path, rows: list[dict], studies: dict[str, Any], by_study: dict) -> dict[str, int]:
    """Write every study's row, and the match per finding of the studies just checked."""
    rank = {status: i for i, status in enumerate(STATUSES)}
    worst = lambda row: min((rank[n["status"]] for n in row.get("numbers") or []), default=99)       # noqa: E731
    rows = sorted(rows, key=lambda row: (worst(row), row.get("study_id") or ""))
    counts, kept_for = count_rows(rows), _kept_for(store)
    here = {row.get("study_id") for row in rows}
    matches = {study_id: entry for study_id, entry in _load_matches(store).items() if study_id in here}
    by_id = {row.get("study_id"): row for row in rows}
    for study_id, study in studies.items():
        claims, row = by_study.get(study_id, []), by_id[study_id]
        matches[study_id] = {"compared_sha256": row["compared_sha256"],
                             "findings": matches_by_finding(row["numbers"], claims, kept_for)}
    _write(store / "fidelity" / "map.json", {"studies": rows, "counts": counts})
    _write(store / "fidelity" / "matches.json", {"studies": dict(sorted(matches.items()))})
    return counts


def studies_to_check(store_dir, *, studies: dict[str, Any] | None = None,
                     by_study: dict[str, list] | None = None) -> list[str]:
    """The studies whose abstract waits to be compared with their findings. A page that has
    already read the studies and findings passes them."""
    store = Path(store_dir)
    if studies is None:
        studies = {}
        for path in sorted((store / "studies").glob("s_*.json")):
            try:
                studies[path.stem] = shared_node(path)
            except (OSError, ValueError):
                continue
    by_study = claims_by_study(store) if by_study is None else by_study
    rows, aside = {row.get("study_id"): row for row in load_rows(store)}, _aside_by_study(store)
    return [study_id for study_id, study in studies.items()
            if not is_checked(store, rows.get(study_id), study, by_study.get(study_id, []), aside.get(study_id, []))]


def studies_to_ask(store_dir, *, study_ids: list[str] | None = None) -> dict[str, Any]:
    """What a run would ask a model: `studies` it compares, and in `ask` those with a number
    code cannot settle, each as (study, findings, numbers). Calls no model."""
    store, ask, compared = Path(store_dir), [], 0
    rows, by_study, aside = {r.get("study_id"): r for r in load_rows(store)}, claims_by_study(store), _aside_by_study(store)
    for path in sorted((store / "studies").glob("s_*.json")):
        if study_ids is not None and path.stem not in study_ids:
            continue
        try:
            study = shared_node(path)
        except (OSError, ValueError):
            continue
        claims, others = by_study.get(study.study_id, []), aside.get(study.study_id, [])
        if _reason_not_checked(store, study, claims) is not None:
            continue
        compared += 1
        row = rows.get(study.study_id) if study_ids is None else None
        if open_ := _unsettled(checked_numbers(row, study, claims, others)):
            ask.append((study, [*claims, *others], open_))
    return {"studies": compared, "ask": ask}


def _check(store: Path, study, claims: list, aside: list, row: dict | None, judge: FidelityJudge, now: str) -> tuple[dict, bool]:
    """One study compared: its new row, and whether the model was asked. The answers of `row`,
    its saved check, are kept; without one the model is asked afresh."""
    reason = _reason_not_checked(store, study, claims)
    if reason is not None:
        return _row(study, claims, reason, [], now), False
    numbers = checked_numbers(row, study, claims, aside)
    open_ = _unsettled(numbers)
    if open_:
        all_ = [*claims, *aside]
        answers = {**_answers(row, numbers, all_, current=row is not None and check_is_current(row, study, claims, aside)),
                   **_ask(judge, study, open_, all_)}
        numbers = compare(read_numbers(study.title, study.body), all_, answers)
    return _row(study, claims, None, numbers, now), bool(open_)


def _findings_of(store: Path, study_id: str) -> tuple[Any, list, list]:
    """One study as it is saved now, its findings in use and those set aside as repeats.
    Reads only its own findings: it is called once for each study of a run."""
    from living_evidence.tools.claims.repeats_store import set_aside_claims
    study = read_node(store / "studies" / f"{study_id}.json")
    own, claims = set(study.claims), []
    for path in active_claim_paths(store):
        if path.stem in own:
            try:
                claims.append(read_node(path))
            except (OSError, ValueError):
                continue                  # fail-soft: skip unloadable claim files
    return study, claims, set_aside_claims(store, study_id)


def _replace_rows(store: Path, new: dict[str, dict], studies: dict[str, Any], by_study: dict[str, list]) -> dict[str, int]:
    """Put these studies' rows in the saved result; the others keep theirs."""
    kept = [row for row in load_rows(store) if row.get("study_id") not in new
            and (store / "studies" / f"{row.get('study_id')}.json").is_file()]
    if any("numbers" not in row for row in kept):
        everything, aside = claims_by_study(store), _aside_by_study(store)
        kept = [_as_now(store, row, everything, aside) for row in kept]
    return _save(store, [*kept, *new.values()], studies, by_study)


def check_study(store_dir, study_id: str, judge: FidelityJudge, now: str | None = None, *, lock=None) -> bool:
    """Check one study whose findings were just saved. Returns whether the model was asked.
    `lock` guards the files the studies of a run share; the model is asked outside it."""
    store, lock = Path(store_dir), lock or nullcontext()
    with lock:
        study, claims, aside = _findings_of(store, study_id)
    row, asked = _check(store, study, claims, aside, None, judge, now or _now())
    with lock:
        _replace_rows(store, {study_id: row}, {study_id: study}, {study_id: claims})
    return asked


def run_fidelity(store_dir, judge: FidelityJudge, now: str | None = None, *,
                 on_progress: Callable = _noop, study_ids: list[str] | None = None,
                 workers: int = 1) -> dict:
    """Compare every study's abstract with its findings, or only `study_ids` while the others
    keep their results. A run of all keeps the answers a model gave before; `study_ids` are
    asked about afresh. The counts returned are always those of all studies. `workers` studies
    are checked at the same time; the files are written by this thread, in order."""
    store = Path(store_dir)
    now = now or _now()
    study_files = sorted((store / "studies").glob("s_*.json"))
    saved = {row.get("study_id"): row for row in load_rows(store)}
    rows: list[dict] = []
    if study_ids is not None:
        unknown = sorted(set(study_ids) - {f.stem for f in study_files})
        if unknown:
            raise ValueError(f"no such study in this project: {', '.join(unknown)}")
        study_files = [f for f in study_files if f.stem in set(study_ids)]
    by_study, aside = claims_by_study(store), _aside_by_study(store)
    if study_ids is not None:
        rows = [_as_now(store, row, by_study, aside) for key, row in saved.items() if key not in set(study_ids)]
    unreadable = asked = 0
    on_progress = on_progress or (lambda event: None)

    def check(path: Path):
        try:
            study = read_node(path)
        except Exception:
            return None                   # fail-soft: skip unloadable study file
        return study, *_check(store, study, by_study.get(study.study_id, []), aside.get(study.study_id, []),
                              None if study_ids is not None else saved.get(study.study_id), judge, now)

    checked: dict[str, Any] = {}
    try:
        with side_by_side(check, study_files, workers) as results:
            for k, sf in enumerate(study_files, 1):
                on_progress({"phase": "fidelity", "i": k, "n": len(study_files), "item": sf.stem})
                result = next(results)
                if result is None:
                    unreadable += 1
                    continue
                study, row, sent = result
                asked += sent
                checked[study.study_id] = study
                rows.append(row)
    except BaseException:                 # cancelled, or the budget is used up: what is done stays
        if checked:
            here = {row.get("study_id") for row in rows}
            _save(store, [*rows, *(_as_now(store, row, by_study, aside) for key, row in saved.items() if key not in here)],
                  checked, by_study)
        raise
    summary = {**_save(store, rows, checked, by_study), "asked": asked, "unreadable": unreadable}
    if study_ids is not None:
        summary["rechecked"] = sorted(set(study_ids))
    return summary


def _as_now(store: Path, row: dict, by_study: dict, aside: dict) -> dict:
    """A saved row in the present form. One of an older check gets its numbers compared by
    rule; what that check said stays beside them."""
    if "numbers" in row:
        return row
    path = store / "studies" / f"{row.get('study_id')}.json"
    try:
        study = read_node(path)
    except (OSError, ValueError):
        return {**row, "numbers": []}
    claims = by_study.get(study.study_id, [])
    reason = _reason_not_checked(store, study, claims)
    numbers = [] if reason else checked_numbers(row, study, claims, aside.get(study.study_id, []))
    now = _row(study, claims, reason, numbers, row.get("checked_at") or _now())
    return {**row, **now, "method": row.get("method"), "compared_sha256": row.get("compared_sha256")}


def refresh_studies(store_dir, study_ids) -> None:
    """Compare some studies again without a model, after a person added or removed a finding
    or repeats were set aside. What a model said about their other numbers is kept. A study
    never checked stays so."""
    store = Path(store_dir)
    saved = {row.get("study_id"): row for row in load_rows(store)}
    new, studies, by_study = {}, {}, {}
    for study_id in sorted(set(study_ids) & saved.keys()):
        study, claims, aside = _findings_of(store, study_id)
        reason = _reason_not_checked(store, study, claims)
        numbers = [] if reason else checked_numbers(saved[study_id], study, claims, aside, keep_missing=True)
        new[study_id] = _row(study, claims, reason, numbers, _now())
        studies[study_id], by_study[study_id] = study, claims
    if new:
        _replace_rows(store, new, studies, by_study)
