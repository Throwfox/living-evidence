"""What a step's Simple view says: one line on where the step stands, and what needs a
person, ranked by its effect on the dashboard. Reads what is saved; runs nothing.

Text between ** is important. An item's `actions` say what a person can do about it:
"term" (decide a wording), "abstract" (review or flag a study's abstract check), "open" (the article
at its publisher or in PubMed), "see" (a list on a step's page), "study" (a study's own page) or
"redo" (one study's step again, which asks before it costs anything).
"""
from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote

from living_evidence.tools.sources.fulltext_identity import normalize_doi, normalize_pmid
from living_evidence.tools.sources.fulltext_reasons import shared_reasons
from living_evidence.tools.step_names import step_title
from living_evidence.tools.synthesis.measures import compares_studies

STEPS = ("protocol", "find", "fulltext", "extract", "fidelity", "code", "label", "synthesize", "dashboard", "refresh")
_TITLES = {"protocol": "Protocol", "find": "Find & screen", "fulltext": "Full text", "extract": "Extract", "dashboard": "Dashboard",
           "refresh": "Refresh"}


def title(key: str) -> str:
    return _TITLES.get(key) or step_title(key)


def count(n: int, one: str, many: str | None = None) -> str:
    return f"{n:,} {one if n == 1 else many or one + 's'}"


def _studies(n: int) -> str:
    return count(n, "study", "studies")


def _share(part: int, whole: int) -> str:
    return f"{part / whole:.0%}" if whole else "0%"


def name(study: dict[str, Any] | None) -> str:
    """First author, year and PMID, as reports name a study."""
    if not study:
        return "A study"
    who = " ".join(str(v) for v in (study.get("first_author"), study.get("year")) if v)
    pmid = f"PMID {study['pmid']}" if study.get("pmid") else ""
    return f"{who} ({pmid})" if who and pmid else who or pmid or study.get("title") or study["study_id"]


_FINDING_IDS = re.compile(r"\s*\((?:c_[0-9a-f]{6,}[\s,;/&]*(?:and\s+)?)+\)")
_FINDING_ID = re.compile(r"\b(?:(the)\s+)?(?:(findings?)\s+)?c_[0-9a-f]{6,}\b((?:(?:\s*[,/&]\s*|\s+)(?:and\s+)?c_[0-9a-f]{6,}\b)*)", re.I)


def without_ids(text: str | None) -> str:
    """A model's sentence without the internal numbers of the findings it speaks of."""
    def plain(found: re.Match) -> str:
        first = (found.group(1) or found.group(2) or "")[:1]
        return ("The" if first.isupper() else "the") + (" findings" if found.group(3) else " finding")
    return _FINDING_ID.sub(plain, _FINDING_IDS.sub("", text or ""))


def _short(text: str | None, limit: int = 110) -> str:
    text = without_ids(" ".join((text or "").split()))
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0].rstrip(" .,;:") + "…"


class Reach:
    """Which findings and studies count in questions with several studies."""

    def __init__(self, store: Path):
        self.main: dict[str, set[str]] = defaultdict(set)       # finding -> questions it is shown in
        self.of_study: dict[str, set[str]] = defaultdict(set)
        try:
            self.built = json.loads((store / "synthesis" / "synthesis.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.built = {}
        for question in self.built.get("questions") or []:
            if not compares_studies(question):
                continue
            for study in question["studies"]:
                self.of_study[study["study_id"]].add(question["id"])
                for pick in study.get("picks") or []:
                    self.main[pick["primary"]].add(question["id"])

    def effect(self, claim_ids) -> tuple[int, int]:
        """(main estimates, questions) among these findings."""
        found = [c for c in claim_ids if c in self.main]
        return len(found), len(set().union(*(self.main[c] for c in found)) if found else ())


def _counts_for(estimates: int, questions: int) -> str:
    return (f"{count(estimates, 'main estimate')} in {count(questions, 'question')}" if estimates
            else "No main estimate")


def _see(text: str, step: str, anchor: str, **query) -> dict[str, Any]:
    return {"text": text, "do": "see", "step": step, "anchor": anchor, "query": query}


def _full_list(text: str, step: str, anchor: str, **query) -> dict[str, Any]:
    """A step's full list, which only its Detailed view has."""
    return _see(f"{text} in Detailed", step, anchor, view="detailed", **query)


def _item(effect: str, title_: str, text: str = "", *, strong: bool = False, detail: str = "",
          actions: list | None = None, id: str | None = None, quote: str = "") -> dict[str, Any]:
    """`quote`: a paper's own words, shown in place of `text`."""
    return {"effect": effect, "strong": strong, "title": title_, "text": text, "detail": detail,
            "actions": actions or [], "id": id, "quote": quote}


def _said(headline: str, lines: list[str], attention: list[dict] | None = None, *,
          progress: float | None = None, **more) -> dict[str, Any]:
    return {"headline": headline, "progress": progress, "lines": [line for line in lines if line],
            "attention": attention or [], **more}


# --- where the saved results come from; a page passes its own remembering `get` --------------

def _load(store: Path, name_: str) -> Any:
    from living_evidence.tools.extract.results import extract_results, study_identities
    if name_ == "screening":
        from living_evidence.tools.find.results import screening_results
        return screening_results(store)
    if name_ == "fulltext":
        return _fulltext(store)
    if name_ == "extract results":
        return extract_results(store)
    if name_ == "repeats":
        from living_evidence.tools.claims.repeats_store import REPEATS_DIR, review_rows
        return review_rows(store) if (store / REPEATS_DIR / "record.json").is_file() else None
    if name_ == "abstract results":
        from living_evidence.tools.fidelity.results import abstract_results
        return abstract_results(store)
    if name_ == "terms":
        from living_evidence.tools.synthesis.results import term_results
        return term_results(store)
    if name_ == "estimates":
        from living_evidence.tools.synthesis.results import estimate_results
        return estimate_results(store)
    if name_ == "statuses":
        from living_evidence.tools.state.io import load_state, state_path
        from living_evidence.tools.state.step_status import step_statuses
        return step_statuses(store, load_state(store) if state_path(store).exists() else None)
    if name_ == "names":
        return study_identities(store)
    raise KeyError(name_)


def _fulltext(store: Path) -> dict[str, Any]:
    from living_evidence.tools.extract.results import study_identities
    from living_evidence.tools.file_memory import shared_node
    from living_evidence.tools.pipeline.extract_run import local_fulltext_path
    studies = study_identities(store)
    missing = [s for key, s in studies.items() if local_fulltext_path(
        store / "fulltext", key, study=shared_node(store / "studies" / f"{key}.json")) is None]
    return {"studies": len(studies), "available": len(studies) - len(missing), "missing_studies": missing}


# --- the steps -------------------------------------------------------------------------------

_PICO = {"population": "population", "intervention": "treatment", "comparator": "comparison", "outcome": "outcome"}


def _protocol(store: Path, get: Callable) -> dict | None:
    from living_evidence.tools.schema.steps import project_query
    from living_evidence.tools.state.io import load_state, state_path
    state = load_state(store) if state_path(store).exists() else None
    protocol = state.protocol if state else None
    if protocol is None:
        return None
    edit = {"text": "Edit protocol", "do": "see", "step": "protocol", "anchor": "", "query": {"edit": 1}}
    attention = [_item("Used by the search and the screening", f"No {word} is written down",
                       "The question can still be searched, but more records off the topic may come back.", actions=[edit])
                 for field, word in _PICO.items() if not getattr(protocol.picos, field)]
    if not (protocol.inclusion or protocol.exclusion):
        attention.append(_item("Used by the screening", "No criteria are written down",
                               "Records are then screened by the question alone.", actions=[edit]))
    if not project_query(store, state):
        attention.append(_item("Needed to search", "No search is saved", actions=[edit]))
    return _said(protocol.research_question or "The protocol has no research question.",
                 [f"Version {protocol.version}, with {count(len(protocol.inclusion), 'reason')} to include a study "
                  f"and {len(protocol.exclusion):,} to leave one out."], attention)


def _find(store: Path, get: Callable) -> dict | None:
    found = get("screening")
    records = found["records"]
    if not records:
        return None
    by = Counter(r["decision"] for r in records)
    included, queued = by["included"], by["citation not verified"]
    unjudged = sum(r["decision"] == "included" and not r["judged"] and not r["manual"] for r in records)
    attention = []
    if queued:
        attention.append(_item(f"{_studies(queued)} not in the project", "The citation could not be verified",
                               "These records are kept aside until their identifiers can be checked.", strong=True,
                               actions=[_see("See them", "find", "records", records="queued")]))
    if unjudged:
        attention.append(_item(f"{_studies(unjudged)} kept without screening", "No reviewer judged these records",
                               "The models did not answer, so the studies were kept.",
                               actions=[_see("See the included records", "find", "records", records="included")]))
    if included == len(records) and not found["searches"]:
        return _said(f"{count(included, 'study is', 'studies are')} in the project.",
                     ["The search ran outside this project, so the records it left out are not known here."],
                     attention)
    return _said(f"{included:,} of {count(len(records), 'record')} found are included ({_share(included, len(records))}).",
                 [f"{by['excluded']:,} were left out as off the topic, each with its reason." if by["excluded"] else ""],
                 attention, progress=included / len(records))


def _full_text(store: Path, get: Callable) -> dict | None:
    found, reach = get("fulltext"), Reach(store)
    if not found["studies"]:
        return None
    names = get("names")
    for_all = shared_reasons(found["missing_studies"])
    rows = sorted(((len(reach.of_study.get(s["study_id"], ())), s) for s in found["missing_studies"]),
                  key=lambda row: -row[0])
    attention = [_item(f"In {count(questions, 'question')} with several studies" if questions else "Not extracted",
                       name(names.get(s["study_id"], s)), _short(s.get("title")), strong=bool(questions),
                       detail="; ".join(r for r in s.get("reasons") or [] if r not in for_all), id=s["study_id"],
                       actions=[article for article in [article_link(names.get(s["study_id"], s))] if article])
                 for questions, s in rows]
    waiting = found.get("pending_extraction") or 0
    return _said(f"{found['available']:,} of {_studies(found['studies'])} have full text "
                 f"({_share(found['available'], found['studies'])}).",
                 [f"**{_studies(waiting)}** not extracted yet." if waiting else "",
                  "Studies without full text are not extracted." if rows else ""],
                 attention, progress=found["available"] / found["studies"], for_all=for_all)


def article_link(study: dict[str, Any]) -> dict[str, Any] | None:
    """Where a study's paper is: at its DOI, or in PubMed without one."""
    doi, pmid = normalize_doi(study.get("doi")), normalize_pmid(study.get("pmid"))
    if doi:
        return {"text": "Open article (DOI)", "do": "open", "url": f"https://doi.org/{quote(doi, safe='/:;()._-')}"}
    return {"text": "Open in PubMed", "do": "open", "url": f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/"} if pmid else None


def _extract(store: Path, get: Callable) -> dict | None:
    found = get("extract results")
    totals = found["totals"]
    if not totals["findings"]:
        return None
    from living_evidence.tools.claims.repeats_store import with_findings
    reach, names, lists = Reach(store), get("names"), get("repeats") or {}
    open_ = [r for r in lists.get("conflicts") or [] if not r["decided"]]
    study_of = _study_of(store, [c for r in open_ for c in r["claim_ids"]])
    by_study: dict[str, list] = defaultdict(list)
    for row in with_findings(store, open_) if open_ else []:
        by_study[study_of.get(row["claim_ids"][0], "")].append(row)
    ranked = []
    for study_id, rows in by_study.items():
        ids = {c for r in rows for c in r["claim_ids"]}
        estimates, questions = reach.effect(ids)
        example = rows[0]["findings"]
        ranked.append(((-estimates, -len(rows)), _item(
            f"Affects {_counts_for(estimates, questions)}" if estimates else "No main estimate affected",
            f"{name(names.get(study_id))}: {count(len(rows), 'result')} printed with two values",
            _short((names.get(study_id) or {}).get("title")), strong=bool(estimates), id=study_id,
            detail="" if len(example) < 2 else f"{_short(example[0]['outcome'], 60)}: "
            + " or ".join(f"{f['result']} ({f['place'] or 'place not recorded'})" for f in example[:2]) + ".",
            actions=[{"text": "See both values", "do": "study", "study_id": study_id, "show": "disagree"}])))
    empty = [s for s in found["studies"] if not s["findings"]]
    ranked += [((1, 0), _item("No findings", f"{name(s)}: nothing was extracted", _short(s["title"]), id=s["study_id"],
                              actions=[{"text": "See the study", "do": "study", "study_id": s["study_id"], "show": "all"}]))
               for s in empty]
    unread = sum(not r["decided"] for key in ("time_window", "possible") for r in lists.get(key) or [])
    return _said(f"{count(totals['findings'], 'finding')} from {_studies(totals['studies'])}.",
                 [f"{count(totals['set_aside'], 'repeated finding')} set aside, so each result counts once."
                  if totals["set_aside"] else "",
                  f"{count(unread, 'possible repeat')} kept in use: they may be the same result printed twice."
                  if unread else ""],
                 [item for _, item in sorted(ranked, key=lambda r: r[0])])


def _study_of(store: Path, claim_ids: list[str]) -> dict[str, str]:
    from living_evidence.tools.claims.curation import active_claim_paths
    from living_evidence.tools.file_memory import shared_node
    wanted = set(claim_ids)
    return {p.stem: shared_node(p).study_id for p in active_claim_paths(store) if p.stem in wanted}


_ABSTRACT = {"overclaim": "the abstract claims more than the findings show",
             "not_in_paper": "the abstract gives a result not found in the paper",
             "caveat_omitted": "the abstract leaves out a caveat",
             "unsupported": "a result in the abstract could not be settled",
             "not_extracted": "a result in the abstract was not extracted",
             "words_only": "a result is given only in words", "unjudged": "the check gave no answer"}


def _abstracts(store: Path, get: Callable) -> dict | None:
    found = get("abstract results")
    studies = found["studies"]
    if not studies:
        return None
    reach, worst = Reach(store), list(_ABSTRACT)
    supported = found["counts"].get("supported", 0)
    ranked = [((False, False, -9999, i), _item(
        "Findings changed since its check", f"{name(s)}: check this abstract again", _short(s["title"]), strong=True,
        id=s["study_id"], detail="Checks this study only; its cost is shown before it runs.",
        actions=[{"text": "Check it again…", "do": "redo", "study_id": s["study_id"], "step": "fidelity"}]))
        for i, s in enumerate(studies) if s["changed"]]
    changed = len(ranked)
    for s in studies:
        if s["changed"] or s["verdict"] == "supported" or (s["review"] or {}).get("reviewed"):
            continue
        questions = len(reach.of_study.get(s["study_id"], ()))
        problem = next(iter(s["problems"]), None) or {}
        place = worst.index(s["verdict"]) if s["verdict"] in worst else len(worst)
        ranked.append(((not questions, place > 1, -questions, place), _item(
            f"In {count(questions, 'question')} with several studies" if questions else "In no question with several studies",
            f"{name(s)}: {_ABSTRACT.get(s['verdict'], s['verdict_text'])}",
            _short(s["title"]), quote=_short(problem.get("text"), 220),
            detail=_short(problem.get("rationale") or s.get("reason"), 260), strong=place < 2 and bool(questions),
            id=s["study_id"], actions=[
                {"text": "Mark reviewed", "do": "abstract", "study_id": s["study_id"], "action": "review"},
                {"text": "Flag on the dashboard", "do": "abstract", "study_id": s["study_id"], "action": "flag"},
                _full_list("See why", "fidelity", f"study-{s['study_id']}", show="all")])))
    return _said(f"{supported:,} of {count(len(studies), 'abstract')} match their findings ({_share(supported, len(studies))}).",
                 [f"**{len(ranked) - changed:,}** to review, {count(found['flagged'], 'study', 'studies')} flagged on the dashboard."
                  if len(ranked) > changed or found["flagged"] else "Nothing is left to review.",
                  f"{count(changed, 'check is', 'checks are')} older than the study's findings. Checking only "
                  f"{'that study' if changed == 1 else 'those studies'} again costs less than running the whole step."
                  if changed else "",
                  "The verdicts are a model's reading. No later step uses them."],
                 [item for _, item in sorted(ranked, key=lambda r: r[0])], progress=supported / len(studies))


_MEANS = {"leave_out": "left without a code", "non_use": "non-use", "placebo": "placebo",
          "usual_care": "usual care"}
_ASK = {"population": "Which population is this?", "outcome": "Which outcome is this?",
        "intervention": "Which drug is this group on?", "comparator": "Who is in this comparison group?"}


def _terms(store: Path, get: Callable, *, effects=None, readings: Callable | None = None) -> dict | None:
    from living_evidence.tools.review.terms import read_term_decisions
    found = get("terms")
    counts, rows = found["counts"], found["terms"]
    if not rows:
        return None
    open_ = [r for r in rows if r["needs_look"]]
    names, attention, taken = get("names"), [], set()
    effect_known = effects is not None and readings is not None
    asked = [r for r in open_ if effects.could_matter(r["facet"], r["label"])] if effect_known else []
    for row, possible in zip(asked, readings(asked) if asked else []):
        choices: dict[str, dict] = {}
        joins = 0
        for means, ids, concept_name in possible:
            effect = effects.of(row["facet"], row["label"], means, ids)
            if means == "concept" and not ids or effect["reading"] in choices:
                continue
            choices[effect["reading"]] = {
                "text": effect["reading"], "do": "term", "facet": row["facet"], "label": row["label"],
                "means": means, "concept_ids": list(ids), "title": concept_name or effect["reading"]}
            joins = max(joins, len(effect["joins"]))
        if not joins:
            continue
        taken.add((row["facet"], row["label"]))
        studies = effects.studies(row["facet"], row["label"])
        attention.append((-joins, -row["findings"], _item(
            f"Adds {'a study' if len(studies) == 1 else _studies(len(studies))} to {count(joins, 'question')}",
            f"“{_short(row['label'], 140)}”: {_ASK[row['facet']][0].lower() + _ASK[row['facet']][1:]}",
            ", ".join(name(names.get(s)) for s in studies) + f". {row['how_text'][0].upper()}{row['how_text'][1:]}.",
            detail="Choose what the wording means, or leave it out. "
                   f"{count(row['findings'], 'finding uses', 'findings use')} it.",
            actions=[*choices.values(), {"text": "Leave out", "do": "term", "facet": row["facet"],
                                         "label": row["label"], "means": "leave_out", "concept_ids": []}])))
    attention.sort(key=lambda item: item[:2])
    others = [{k: r[k] for k in ("facet", "label", "findings", "how_text")} for r in open_
              if (r["facet"], r["label"]) not in taken]
    decided = [{"facet": d["facet"], "label": d["label"], "note": d.get("note"),
                "reading": _MEANS.get(d["means"]) or "; ".join(d.get("names") or []) or "a standard term"}
               for d in read_term_decisions(store).values()]
    return _said(f"{counts['coded']:,} of {count(counts['all'], 'term')} have a standard code ({_share(counts['coded'], counts['all'])}).",
                 [f"{count(len(open_), 'term has', 'terms have')} none"
                  + (f", and **{len(attention):,} of those {'affects' if len(attention) == 1 else 'affect'} questions with "
                     "several studies**." if attention else
                     ". None of them would add a study to a question with several studies." if effect_known else ".")
                  if open_ else "",
                  "The vocabulary index is not available here, so their effect on the questions is not known."
                  if open_ and not effect_known else "",
                  f"{count(found['without_codes'], 'finding')} not coded yet." if found["without_codes"] else ""],
                 [item for *_, item in attention], progress=counts["coded"] / counts["all"],
                 others=others, others_checked=effect_known, decided=decided, total=counts["all"])


def _estimates(store: Path, get: Callable) -> dict | None:
    found = get("estimates")
    rows = found["estimates"]
    if not rows:
        return None
    reach = Reach(store)
    clear = sum(not r["needs_look"] for r in rows)
    by_study: dict[str, list] = defaultdict(list)
    for row in rows:
        if row["needs_look"] and row["claim_id"] in reach.main:
            by_study[row["study_id"]].append(row)
    ranked = []
    for study_id, some in by_study.items():
        estimates, questions = reach.effect(r["claim_id"] for r in some)
        reasons = Counter(reason for r in some for reason in r["needs_look"])
        first = some[0]
        ranked.append(((-questions, -estimates), _item(
            _counts_for(estimates, questions), f"{name(first)}: {', '.join(reasons)}", _short(first["title"]),
            detail=f"For example {_short(first['outcome'], 70)}: {first['result']}.", id=study_id,
            actions=[_full_list("See them", "label", "estimates", estimates="look",
                                                q=first["pmid"] or first["title"])])))
    main = sum(len(v) for v in by_study.values())
    return _said(f"{clear:,} of {count(len(rows), 'estimate')} are fully classified ({_share(clear, len(rows))}).",
                 [f"{count(len(rows) - clear, 'estimate has', 'estimates have')} something the paper leaves unclear, and "
                  f"**{count(main, 'is a main estimate', 'are main estimates')}** in questions with several studies."
                  if clear < len(rows) else "",
                  "An unclear type or adjustment is marked on the dashboard; it is never guessed."
                  if clear < len(rows) else ""],
                 [item for _, item in sorted(ranked, key=lambda r: r[0])], progress=clear / len(rows),
                 total=len(rows))


_LEFT_OUT = {
    "not_coded": ("A wording has no standard code", _full_list("See the terms", "code", "terms", terms="look")),
    "direction_unknown": ("It is not known which group the ratio is relative to",
                          _full_list("See the estimates", "label", "estimates", estimates="look")),
    "invalid_value": ("The value cannot be right", _full_list("See the studies", "extract", "studies")),
    "no_comparator": ("No comparison group is recorded", _full_list("See the studies", "extract", "studies")),
}
_LEFT_OUT_ON_PURPOSE = {"outside_question": "about other outcomes", "benign_or_precursor": "about benign or precursor conditions",
                        "within_class": "comparing drugs of the same class", "negative_control": "negative controls"}


def _questions(store: Path, get: Callable) -> dict | None:
    built = Reach(store).built
    if not built:
        return None
    counts = built["counts"]
    bins = counts.get("binned") or {}
    several = sum(map(compares_studies, built.get("questions") or []))
    attention = [_item(f"Leaves out {count(bins[key], 'finding')}", text,
                       {"not_coded": "Findings with a term that has no code join no question."}.get(key, ""),
                       actions=[action]) for key, (text, action) in _LEFT_OUT.items() if bins.get(key)]
    attention.sort(key=lambda i: -int(i["effect"].split()[2].replace(",", "")))
    purpose = [f"{bins[k]:,} {text}" for k, text in _LEFT_OUT_ON_PURPOSE.items() if bins.get(k)]
    return _said(f"{count(counts['questions'], 'question')}, {several:,} of them with several studies.",
                 [f"{counts['in_questions']:,} of {count(counts['findings'], 'finding')} answer a question.",
                  f"Left out on purpose: {', '.join(purpose)}." if purpose else "",
                  "Several studies means at least two with the same kind of ratio. One estimate is picked per "
                  "study. Nothing is pooled."],
                 attention, progress=counts["in_questions"] / counts["findings"] if counts["findings"] else None)


def _waiting(get: Callable, *, before: str | None = None) -> list[dict]:
    items = []
    for key, status in get("statuses").items():
        if key == before:
            break
        if key != "protocol" and status in ("to run", "out of date"):
            items.append(_item(status.capitalize(), title(key),
                               "Something it rests on changed since it ran." if status == "out of date" else
                               "Some of its work has not been done yet.", strong=status == "out of date",
                               actions=[_see(f"Open {title(key)}", key, "step-action")]))
    return items


def _dashboard(store: Path, get: Callable) -> dict | None:
    if not (store / "dashboard.html").is_file():
        return None
    built = Reach(store).built
    counts = built.get("counts") or {}
    status = get("statuses").get("dashboard")
    return _said("The dashboard is up to date." if status == "done" else "The dashboard is out of date.",
                 [f"It shows {count(counts['questions'], 'question')} from {_studies(counts['studies'])}, "
                  f"{sum(map(compares_studies, built.get('questions') or [])):,} of them with several studies." if counts else "",
                  "Each question has its own page, with its studies side by side and the source of every number."],
                 _waiting(get, before="dashboard"))


def _refresh(store: Path, get: Callable) -> dict | None:
    from living_evidence.tools.state.io import load_state, state_path
    searched = load_state(store).watermarks.get("pubmed") if state_path(store).exists() else None
    waiting = _waiting(get)
    return _said(f"Last searched {searched}." if searched else "Refresh has not run in this project yet.",
                 ["Refresh looks for records added since then." if searched else "",
                  "Every step after the search is up to date." if not waiting else ""], waiting)


_BUILD = {"protocol": _protocol, "find": _find, "fulltext": _full_text, "extract": _extract, "fidelity": _abstracts, "label": _estimates,
          "synthesize": _questions, "dashboard": _dashboard, "refresh": _refresh}


def step_summary(store_dir: str | Path, key: str, *, get: Callable[[str], Any] | None = None, effects=None,
                 readings: Callable | None = None) -> dict[str, Any] | None:
    """None when the step has left nothing to sum up yet.

    `effects` (TermEffects) and `readings` (for a list of terms, each one's possible meanings
    as (means, concept ids, name)) are for Standardize terms; without them its terms are listed unranked."""
    store = Path(store_dir)
    get = get or (lambda wanted: _load(store, wanted))
    if key == "code":
        return _terms(store, get, effects=effects, readings=readings)
    return _BUILD[key](store, get)


def as_text(said: dict[str, Any] | None) -> str:
    if said is None:
        return "Nothing to sum up yet: this step has no results."
    lines = [said["headline"], *said["lines"]]
    if said["attention"]:
        lines += ["", "Needs your attention"]
        for item in said["attention"]:
            lines += [f"- {item['title']} [{item['effect']}]", *(f"  {t}" for t in (f"“{item['quote']}”" if item["quote"] else item["text"], item["detail"]) if t)]
    return "\n".join(lines).replace("**", "")
