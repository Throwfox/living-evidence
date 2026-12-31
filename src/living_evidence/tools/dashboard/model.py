"""The dashboard's view model: everything the dashboard pages show, in one plain structure.

Built from what Group by question left (synthesis/synthesis.json) and from the findings and
studies it names. No model is involved and nothing is judged here: a page never decides, it
only draws what is in this structure. The local app and the public site draw the same one;
`public.py` makes the public copy, which holds only what may be published.
"""
from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from living_evidence import RELEASE
from living_evidence.tools.dashboard.networks import data_networks
from living_evidence.tools.dashboard.wording import (
    KIND_NAMES, group_name, length_of_use, lower, number, plain_passage, question_hash,
    question_slug, says_number, slugify, topic_words, upper)
from living_evidence.tools.synthesis.measures import RATIO_FAMILIES, compares_studies

FORMAT = 1
ANY, SAME_WITH_ROLLUP = "any", "with-tirzepatide"
EVERY = "*"        # not a choice on the page: every question of Group by question, whatever the drug
_DESIGNS = {"cohort": "Cohort study", "case_control": "Case-control study", "rct": "Randomised trial",
            "cross_sectional": "Cross-sectional study"}
# Why one estimate of a study was picked over its others (synthesis/primary.py).
PICKED = {
    "level": "it answers the question itself, not a narrower one",
    "analysis_type": "it is the study's main analysis",
    "whole_population": "it covers the whole study population",
    "adjustment": "it is the more fully adjusted one",
    "authors_call_it_primary": "the authors call it primary",
    "reported_in_abstract": "it is the one given in the abstract",
    "earliest_in_paper": "it comes first in the paper",
    "arbitrary": "no rule separated them, so one was taken"}
_ANALYSES = {"main": "Main analysis", "sensitivity": "Sensitivity analysis", "subgroup": "Subgroup analysis"}
_ADJUSTED = {"fully_adjusted": "adjusted", "partly_adjusted": "partly adjusted", "unadjusted": "not adjusted",
             "unclear": "adjustment not clear"}


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


class _Names:
    """What each part of a question's key is called."""

    def __init__(self, synthesis: dict[str, Any]):
        self.labels, self.profile = synthesis.get("labels") or {}, synthesis["profile"]
        self.words = topic_words(self.profile)
        self.rollup = (self.profile.get("rollups") or [None])[0]
        classes = self.labels.get("class") or {}
        # The class the profile is about, without the drugs that are classes of their own.
        self.main = next((key for key, label in classes.items() if label == self.profile.get("index")), None)

    def of(self, kind: str, key: str) -> str:
        if kind == "class" and self.rollup and key == self.rollup["key"]:
            return self.rollup["label"]
        return upper((self.labels.get(kind) or {}).get(key) or key)

    def index(self, key: str) -> str:
        """The studied drugs in a title: "GLP-1 RAs", "semaglutide", "SGLT2 inhibitors + GLP-1 RAs"."""
        words = self.words["index"]
        if key == self.main:
            return words["short"]
        if self.rollup and key == self.rollup["key"]:
            return f"{words['short']} including tirzepatide" if "tirzepatide" in self.rollup["label"].lower() \
                else self.rollup["label"]
        label = str((self.labels.get("class") or {}).get(key) or key)
        parts = [words["short"] if part == self.profile.get("index") else lower(part) for part in label.split(" + ")]
        return " + ".join(parts)

    def index_in_full(self, key: str) -> str:
        words = self.words["index"]
        if key == self.main:
            return f"Any {words['one']}"
        if self.rollup and key == self.rollup["key"]:
            return f"Any {words['one']}, with tirzepatide counted as one,"
        return upper(self.index(key).replace(words["short"], words["full"]))

    def comparator(self, key: str) -> str:
        if key in ("other", "not_coded"):
            return {"other": "other comparators", "not_coded": "a comparator that is not coded"}[key]
        return " + ".join(lower(part) for part in self.of("class", key).split(" + "))


def _merge_rollup(questions: list[dict], rollup: dict | None) -> list[dict]:
    """The questions of a wider group (GLP-1 RAs with tirzepatide) that bring several of the
    questions together. Where only one question falls under it, that question stands for it."""
    if not rollup:
        return []
    members, together = set(rollup["members"]), defaultdict(list)
    for question in questions:
        if set(question["key"]["index_class"].split("+")) <= members:
            key = {**question["key"], "index_class": rollup["key"]}
            together[tuple(sorted(key.items()))].append(question)
    merged = []
    for key, parts in together.items():
        rows = [{**row, "index_class": q["key"]["index_class"]} for q in parts for row in q["studies"]]
        kinds = {kind: len({r["study_id"] for r in rows for p in r["picks"] if p["family"] == kind})
                 for kind in RATIO_FAMILIES}
        merged.append({"key": dict(key), "studies": rows, "parts": parts,
                       "n_studies": len({r["study_id"] for r in rows}),
                       "by_family": {kind: n for kind, n in kinds.items() if n}})
    return merged


def _exposure(index_class: str, members: set[str]) -> str | None:
    """"main" when a question is about these drugs, "mixed" when they are counted together
    with other drugs, None when it is about something else."""
    parts = set(index_class.split("+"))
    return "main" if parts <= members else "mixed" if parts & members else None


def _sentence_with(abstract: str, value: float, interval: list[float] | None) -> str | None:
    for sentence in re.split(r"(?<=[.!?])(?<!vs\.)(?<!e\.g\.)(?<!i\.e\.)(?<!approx\.)\s+(?=[A-Z(\[])", abstract):
        if says_number(sentence, value) and all(says_number(sentence, bound) for bound in interval or [value]):
            return sentence.strip()
    return None


def abstract_status(abstract: str | None, reported: dict[str, Any], match: dict[str, Any] | None) -> dict[str, str] | None:
    """Whether the abstract gives this number: "same", "different" or "not", with its words.

    `match` is what the completeness check found for this one finding, if anything. A number
    counts as the same without it when one sentence prints it with its interval."""
    value, interval = reported.get("value"), reported.get("interval")
    if not (abstract or "").strip() or value is None:
        return None
    if interval and (sentence := _sentence_with(abstract, value, interval)):
        return {"status": "same", "quote": sentence}
    if match and match.get("status") in ("same", "different"):
        return {"status": match["status"], "quote": (match.get("text") or "").strip()}
    return {"status": "not", "quote": ""}


def _which(analysis: str | None, within: str | None) -> str:
    """What the paper calls an analysis: its name when it is written as words."""
    analysis, within = (analysis or "").strip(), (within or "").strip()
    text = analysis if " " in analysis else within or analysis.replace("_", " ")
    return text if len(text) <= 120 else text[:119].rsplit(" ", 1)[0] + "…"


def _short_arm(label: str | None) -> str:
    text = re.sub(r"\s*\(.*", "", label or "").strip()
    return text if len(text) <= 70 else text[:69].rsplit(" ", 1)[0] + "…"


def _where(claim, estimate: dict[str, Any]) -> dict[str, str]:
    """Where in the paper a number was read: the kind of place, its name when the paper gives
    one, and for running text the heading it stands under."""
    from living_evidence.tools.claims.repeats import place
    if claim.finding is None:
        return {"kind": "", "text": "Not recorded"}
    if claim.added_by_hand and claim.added_by_hand.place != "full text":
        return {"kind": "text", "text": f"The {claim.added_by_hand.place}"}
    kind = place(claim)
    span = next((s for s in claim.evidence or [] if s.field == "finding"), None)
    heading = ((span.section if span else "") or "").strip().lstrip("# ").strip()
    if kind == "figure or table image":
        return {"kind": "figure", "text": "A figure or table"}
    if kind.startswith("table"):
        named = estimate.get("table") or (kind if kind != "table" else "")
        return {"kind": "table", "text": upper(named) if named else "A table"}
    # A PDF's text can file a sentence under the wrong heading, so it is a pointer only.
    if heading and len(heading) <= 80 and not re.match(r"table|fig", heading, re.I):
        return {"kind": "text", "text": f"Text, near the heading “{re.sub(r'^[0-9.|/ ]+', '', heading) or heading}”"}
    return {"kind": "text", "text": "Text"}


def _now(change: dict[str, Any]) -> str:
    """What a recorded correction changed a field to (review/reviews_io.py: parse_correction)."""
    if change.get("ci"):
        return f"{change['value']} ({change['ci'][0]}–{change['ci'][1]})" if "value" in change else "–".join(map(str, change["ci"]))
    return str(change.get("text") or change.get("value") or "")


def _estimate(claim, estimate: dict[str, Any], study, context: dict[str, Any]) -> dict[str, Any]:
    """One finding, as the pages show it."""
    analysis, attributes, rwe = estimate.get("analysis") or {}, claim.estimate_attributes, claim.rwe
    kind_of = analysis.get("analysis_type") or "unclear"
    adjustment = analysis.get("adjustment") or "unclear"
    labels, arms = estimate.get("labels") or {}, claim.intervention.label if claim.intervention else ""
    analysis_id = attributes.analysis_id if attributes else None
    within = attributes.analysis_population if attributes else None
    reviewed = context["corrections"].get((claim.review_keys or {}).get("estimate") or "")
    fixed = (reviewed or {}).get("field_corrections") or {}
    use = length_of_use(arms, analysis_id, within) if kind_of == "subgroup" else None
    part = group_name(analysis_id, within, labels.get("population")) if kind_of == "subgroup" and not use else None
    # A person can say which part of the population an estimate is for (`reviews record`).
    if "estimate_attributes.analysis_population" in fixed:
        part = group_name(None, _now(fixed["estimate_attributes.analysis_population"]) or within, None)
    counts = rwe.counts if rwe else None
    sizes = [{"n": n, "who": _short_arm(who)} for n, who in (
        (counts.n_exposed if counts else None, labels.get("intervention")),
        (counts.n_comparator if counts else None, labels.get("comparator"))) if n]
    features = [f for f in (rwe.design_features if rwe else None) or [] if f]
    quote = plain_passage(estimate.get("source_quote") or estimate.get("quote"))
    reported, value, interval = estimate.get("reported") or {}, estimate.get("value"), estimate.get("interval")
    in_paper = [{"result": o["result"], "place": o["place"], "note": o.get("note") or ""}
                for o in context["two_values"].get(claim.claim_id, [])]
    corrected = [{"field": path.split(".")[-1], "was": change.get("was"), "now": _now(change)}
                 for path, change in fixed.items() if path.startswith("finding.")]
    return {
        "id": claim.claim_id, "study": context["order"][claim.study_id], "kind": estimate.get("family") if value is not None else None,
        "value": value, "low": interval[0] if interval else None, "high": interval[1] if interval else None,
        "analysis": kind_of, "adjustment": adjustment, "analysis_name": " · ".join(
            dict.fromkeys(t.strip() for t in (analysis_id, within) if t and t.strip())),
        "drug": estimate.get("index_drug"), "comparator_drug": estimate.get("comparator_drug"),
        "duration": use, "part": part, "part_by_hand": "estimate_attributes.analysis_population" in fixed,
        "which": _which(analysis_id, within) if kind_of in ("sensitivity", "subgroup") else "",
        "outcome_named": estimate.get("specific_outcome"),
        "population": labels.get("population") or "", "intervention": labels.get("intervention") or "",
        "comparator": labels.get("comparator") or "", "outcome": labels.get("outcome") or "",
        "data": (rwe.data_source_name if rwe else None) or "", "region": (rwe.data_source_region if rwe else None) or "",
        "design": upper(", ".join(features)) or _DESIGNS.get(study.study_design or "", ""),
        "sizes": sizes, "total": sum(s["n"] for s in sizes) if len(sizes) == 2 else None,
        "where": _where(claim, estimate), "passage": quote, "passage_has_number": says_number(quote, reported.get("value")),
        "reported": reported, "in_words": estimate.get("in_words"), "inverted": bool(estimate.get("inverted")),
        "subdistribution": bool(estimate.get("subdistribution")), "direction": estimate.get("direction_source"),
        "population_basis": estimate.get("population_basis"), "invalid": bool(estimate.get("invalid_value")),
        "abstract": abstract_status(study.body, reported, context["in_abstract"].get(claim.claim_id)) if value is not None else None,
        "also_printed": in_paper, "corrected": corrected, "review_note": (reviewed or {}).get("note") or "",
        "by_hand": {"place": added.place, "note": added.note or ""} if (added := claim.added_by_hand) else None,
        "source_check": claim.extraction_check.status if claim.extraction_check else None, "bin": estimate.get("bin"),
        "networks": data_networks(rwe.data_source_name if rwe else None),
    }


def _search_record(store: Path) -> dict[str, Any]:
    """When and where the literature was searched, as far as the project says."""
    from living_evidence.tools.find.results import flow
    try:
        found = flow(store)
    except Exception:                       # a project without a readable screening record
        return {"date": None, "sources": None}
    return {"date": found.get("search_date") or None, "sources": found.get("sources") or None}


def _corrections(store: Path) -> dict[str, dict[str, Any]]:
    saved = _read_json(store / "reviews" / f"{store.name}.json") or {}
    return {key: entry for key, entry in (saved.get("claims") or {}).items()
            if isinstance(entry, dict) and entry.get("field_corrections")}


def _values(kind: str, pairs: list[tuple[str, str]]) -> list[dict[str, str]]:
    """The values a filter offers, each with the word for it in an address."""
    taken, values = Counter(), []
    for key, label in pairs:
        token = slugify(label) or slugify(key)
        taken[token] += 1
        values.append({"key": key, "label": label, "token": token if taken[token] == 1 else f"{token}-{taken[token]}"})
    return values


def _phrases(names: _Names, vocabulary: dict[str, list[dict[str, str]]]) -> list[list[Any]]:
    """What a reader may type, and the filter value it stands for: [words, filter, [places]]."""
    found: dict[tuple[str, str], set[int]] = {}
    for kind, values in vocabulary.items():
        # The profile names a single drug "drug:semaglutide"; the words file, "semaglutide".
        places = {name: i for i, value in enumerate(values) for name in (value["key"], value["key"].removeprefix("drug:"))}
        for i, value in enumerate(values):
            label = value["label"]
            if " + " not in label and not re.match(r"(?:mixed or )?other\b|not coded", label, re.I):
                found.setdefault((slugify(re.sub(r"\(.*?\)", "", label)).replace("-", " "), kind), set()).add(i)
        spoken = names.words.get(kind) or {}
        for key, phrases in spoken.items():
            for phrase in [*phrases, *(f"{p}s" for p in phrases if not p.endswith("s"))] if key in places else []:
                found.setdefault((slugify(phrase).replace("-", " "), kind), set()).add(places[key])
        for phrases, about, keys in names.words.get("together") or []:
            if about == kind and (listed := {places[key] for key in keys if key in places}):
                for phrase in phrases:
                    found.setdefault((slugify(phrase).replace("-", " "), kind), set()).update(listed)
    for i, kind in enumerate(RATIO_FAMILIES):
        for phrase in (KIND_NAMES[kind], f"{KIND_NAMES[kind]}s", *((kind.lower(),) if kind != "OR" else ())):
            found[phrase, "ratio"] = {i}
    return [[phrase, kind, sorted(places)] for (phrase, kind), places in
            sorted(found.items(), key=lambda item: (-len(item[0][0].split()), -len(item[0][0]), item[0]))]


_AFTER = "after_diagnosis:"


def _titles(key: dict[str, str], names: _Names) -> dict[str, str]:
    outcome, kind = names.of("outcome", key["outcome"]), key["outcome_type"]
    kind_label = names.of("outcome_type", kind)
    index, versus = names.index(key["index_class"]), names.comparator(key["comparator_class"])
    population = names.of("population", key["population"])
    if key["population"] in ("other", "not_coded"):
        people = {"other": "Mixed or other populations", "not_coded": "Population not coded"}[key["population"]]
        among = {"other": "in mixed or other populations", "not_coded": "(the population is not coded)"}[key["population"]]
    else:
        people, among = f"People with {lower(population)}", f"in people with {lower(population)}"
    if kind == "new":
        what = f"New {re.sub(r'^any cancer', 'cancer of any type', lower(outcome))} {among}."
    elif kind == "cancer_death":
        what = f"Death from {lower(outcome)} {among}."
    elif kind.startswith(_AFTER):
        what = f"{upper(kind_label.split(': ', 1)[-1])} after a diagnosis of {lower(outcome)}, {among}."
    elif kind in ("composite", "benign_or_malignant"):       # the outcome's own name says it
        what = f"{outcome} {among}."
    else:
        what = f"{outcome} ({lower(kind_label)}) {among}."
    versus_full = f"{names.index_in_full(key['index_class'])} compared with {versus}."
    return {"outcome": outcome, "type": kind_label, "people": people, "index": index, "versus": versus,
            "title": f"{outcome} with {index} vs {versus}", "subtitle": f"{what} {versus_full}"}


def _row_labels(estimate: dict[str, Any], single_drug: str | None) -> list[dict[str, str]]:
    """The caution labels of the design, in its exact wording."""
    found = []
    if single_drug:
        found.append(("single-drug", f"Single drug: {lower(single_drug)}"))
    if estimate["part"]:
        found.append(("subgroup", f"Subgroup: {estimate['part']}"))
    if estimate["duration"]:
        found.append(("duration", f"Duration only: {estimate['duration']}"))
    if estimate["adjustment"] == "unadjusted":
        found.append(("unadjusted", "Unadjusted"))
    if estimate["direction"] == "from_other_findings":
        found.append(("inferred", "Direction inferred"))
    if estimate["corrected"]:
        found.append(("corrected", "Corrected by hand"))
    if estimate["by_hand"]:
        found.append(("by-hand", "Added by hand"))
    if estimate["also_printed"]:
        found.append(("two-values", "Values differ in paper"))
    return [{"kind": kind, "text": text} for kind, text in found]


def _notes(estimate: dict[str, Any], row: dict[str, Any], names: _Names) -> list[str]:
    """What a reader should know about one value, in plain sentences without a verdict."""
    arm, notes, reported = names.words["index"]["arm"], [], estimate["reported"]
    if row.get("narrower"):
        notes.append(f"This study counts {lower(row['narrower'])} only.")
    if row.get("definition"):
        notes.append(f"What this study counts: {row['definition']}")
    if row.get("combined"):
        notes.append(f"The study also reports {row['combined']} together with other outcomes. "
                     "That result is kept as a question of its own.")
    if estimate["inverted"]:
        notes.append(f"The paper gives the ratio the other way round ({reported.get('effect')} {number(reported.get('value'))}). "
                     f"It is turned over here, so that every ratio compares {arm} with the comparator.")
    if estimate["direction"] == "from_other_findings":
        notes.append("The paper does not say beside this number which group the ratio is relative to. "
                     "The direction is taken from the study's other results.")
    elif estimate["direction"] == "from_study_design":
        notes.append("The paper does not say beside this number which group the ratio is relative to. "
                     "The direction is taken from how the study describes its reference group.")
    if estimate["population_basis"] == "drugs":
        notes.append("The paper does not name the condition here. The study's participants were starting diabetes drugs, "
                     "so the result is listed under that condition.")
    elif estimate["population_basis"] == "eligibility":
        notes.append("The condition is taken from the study's eligibility criteria.")
    if estimate["analysis"] == "sensitivity" and row.get("picked"):
        notes.append("The study gives no main result for this question. This is a sensitivity analysis"
                     + (f": {estimate['which']}." if estimate["which"] else "."))
    if estimate["subdistribution"]:
        notes.append("This is a subdistribution hazard ratio, which takes deaths from other causes into account.")
    for other in estimate["also_printed"]:
        notes.append(f"The paper also prints {other['result']} ({other['place']}).")
    if estimate["corrected"]:
        notes.append("A reviewer checked this value against the paper and corrected it by hand.")
    if estimate["by_hand"]:
        notes.append(f"The extraction missed this result. A reviewer added it by hand from the paper's {estimate['by_hand']['place']}.")
    return notes


def build_model(store_dir: str | Path) -> dict[str, Any] | None:
    """The view model of a project, or None before Group by question has run."""
    from living_evidence.tools.claims.curation import active_claim_paths
    from living_evidence.tools.dashboard.build import _project_name, _synthesis_staleness
    from living_evidence.tools.extract.results import two_values
    from living_evidence.tools.fidelity.results import study_flags
    from living_evidence.tools.fidelity.run import abstract_matches
    from living_evidence.tools.file_memory import shared_node
    from living_evidence.tools.pipeline.extract_run import local_fulltext_path
    from living_evidence.tools.sources.first_authors import read_first_authors

    store = Path(store_dir)
    synthesis = _read_json(store / "synthesis" / "synthesis.json")
    if not isinstance(synthesis, dict) or not synthesis.get("profile"):
        return None
    levels = synthesis.get("levels") or {}       # earlier versions grouped by class only
    if not levels and not synthesis.get("questions"):
        return None
    claims = {}
    for path in active_claim_paths(store):
        try:
            claim = shared_node(path)
        except (OSError, ValueError):
            continue
        claims[claim.claim_id] = claim
    nodes = {}
    for path in sorted((store / "studies").glob("s_*.json")):
        try:
            study = shared_node(path)
        except (OSError, ValueError):
            continue
        nodes[study.study_id] = study
    names, authors, flags = _Names(synthesis), read_first_authors(store), study_flags(store)

    order = {study_id: i for i, study_id in enumerate(sorted(nodes))}
    studies = []
    for study_id in order:
        study, ids = nodes[study_id], nodes[study_id].identifiers or {}
        author = authors.get(str(ids.get("pmid"))) or ""
        title = study.title or ""
        named = author or (title if len(title) <= 40 else title[:39].rsplit(" ", 1)[0] + "…") or "Study"
        studies.append({"id": study_id, "name": f"{named} {study.year}" if study.year else named, "author": author,
                        "year": study.year, "title": title, "pmid": str(ids.get("pmid") or ""),
                        "doi": str(ids.get("doi") or ""), "design": study.study_design or "", "data": "", "networks": [],
                        "flag": (flags.get(study_id) or {}).get("note") if study_id in flags else None,
                        "flagged": study_id in flags})
    # Two studies of one author and year are told apart by their PMID, which every row shows.

    by_study = defaultdict(list)
    for claim in claims.values():
        by_study[claim.study_id].append(claim)
    context = {"order": order, "in_abstract": abstract_matches(store, nodes, by_study), "corrections": _corrections(store),
               "two_values": two_values(store, list(claims.values()))}
    estimates = {claim_id: _estimate(claims[claim_id], estimate, nodes[estimate["study_id"]], context)
                 for claim_id, estimate in synthesis["estimates"].items()
                 if claim_id in claims and estimate["study_id"] in nodes}

    by_class = levels.get("class|group") or synthesis.get("questions") or []
    by_drug = levels.get("drug|group") or []
    class_of_comparator = {}               # which comparison of the class questions a finding is in
    for question in by_class:
        for row in question["studies"]:
            for claim_id in _all_ids(row):
                class_of_comparator[claim_id] = question["key"]["comparator_class"]
    drugs = {q["key"]["index_class"]: names.of("class", q["key"]["index_class"]) for q in by_drug
             if "+" not in q["key"]["index_class"] and not q["key"]["index_class"].endswith(":index")
             and q["key"]["index_class"] != names.main}
    lists = [(ANY, {names.main} if names.main else set())]
    if names.rollup:
        lists.append((SAME_WITH_ROLLUP, set(names.rollup["members"])))

    questions: dict[str, dict[str, Any]] = {}
    composites = synthesis.get("composites") or {}
    combined = defaultdict(set)            # studies that report an outcome only together with others, too
    for question in by_class:
        if question["key"]["outcome"].startswith("composite:"):
            combined[question["key"]["outcome"].split(":", 1)[1]].update(r["study_id"] for r in question["studies"])

    def add(question: dict, level: str) -> dict[str, Any]:
        key = question["key"]
        identity = question_hash(key)
        if identity in questions:
            return questions[identity]
        words, kinds = _titles(key, names), dict(question.get("by_family") or {})
        rows, without = [], []
        composite = composites.get(key["outcome"]) or {}
        parents = [key["comparator_class"]]
        for row in question["studies"]:
            if row["study_id"] not in order:
                continue
            place = order[row["study_id"]]
            if row.get("data_source") and not studies[place]["data"]:      # for findings that name none
                studies[place].update(data=str(row["data_source"]), networks=data_networks(row["data_source"]))
            for claim_id in _all_ids(row) if level == "drug" else ():
                if (parent := class_of_comparator.get(claim_id)) and parent not in parents:
                    parents.append(parent)
            index_class = row.get("index_class") or key["index_class"]
            for pick in row["picks"]:
                shown = [i for i in [pick["primary"], *pick.get("secondary", [])] if i in estimates]
                for claim_id in shown:
                    estimate = estimates[claim_id]
                    drug = estimate["drug"] if level != "drug" else None
                    if level == "rollup" and index_class in names.rollup["members"] and index_class != names.main:
                        drug = names.of("class", index_class)
                    picked = claim_id == pick["primary"]
                    entry = {"study": place, "kind": pick["family"], "estimate": claim_id, "picked": picked,
                             "why": pick.get("decided_by") if picked and len(shown) > 1 else None, "among": len(shown),
                             "narrower": (pick.get("narrower_outcome") if picked else estimate["outcome_named"]) or "",
                             "definition": (composite.get("per_study") or {}).get(str(row.get("pmid"))) or "",
                             "combined": lower(words["outcome"]) if row["study_id"] in combined.get(key["outcome"], ()) else "",
                             "with_tirzepatide": level == "rollup" and "+" in index_class}
                    entry["labels"] = _row_labels(estimate, drug)
                    entry["notes"] = _notes(estimate, entry, names)
                    if entry["with_tirzepatide"]:
                        entry["notes"].insert(0, f"This study counts {names.words['index']['short']} and tirzepatide together.")
                    rows.append(entry)
            if not row["picks"]:
                without.append({"study": place, "other": [i for i in row.get("other_measures", []) if i in estimates],
                                "direction_unknown": [i for i in row.get("direction_unknown", []) if i in estimates],
                                "invalid": [i for i in row.get("invalid_value") or [] if i in estimates],
                                "in_words": [i for i in row.get("in_words", []) if i in estimates]})
        made = {"slug": question_slug(key, " ".join((words["outcome"], words["index"], "vs", words["versus"], words["type"]
                                                     if key["outcome_type"] != "new" else "", words["people"].replace("People with ", "")))),
                "hash": identity, "key": key, "level": level, **words, "comparators": parents,
                "n_studies": question["n_studies"], "kinds": {k: kinds[k] for k in RATIO_FAMILIES if kinds.get(k)},
                "rows": rows, "without": without,
                "studies": sorted({order[r["study_id"]] for r in question["studies"] if r["study_id"] in order}),
                "definition": composite.get("definition") if composite.get("own_wording") else None,
                "definition_reviewed": bool(composite.get("reviewed")), "lists": {}}
        questions[identity] = made
        return made

    for question in by_class:
        made = add(question, "class")
        for name, members in lists[:1]:
            if role := _exposure(question["key"]["index_class"], members):
                made["lists"][name] = role
        if names.rollup and _exposure(question["key"]["index_class"], lists[1][1]) == "mixed":
            made["lists"][SAME_WITH_ROLLUP] = "mixed"
    for merged in _merge_rollup(by_class, names.rollup):
        made = add(merged, "rollup") if len(merged["parts"]) > 1 else add(merged["parts"][0], "class")
        made["lists"][SAME_WITH_ROLLUP] = "main"
    for question in by_drug:
        for key in drugs:
            role = _exposure(question["key"]["index_class"], {key})
            if role:
                add(question, "drug")["lists"][slugify(drugs[key])] = role

    found = list(questions.values())
    for question in found:                 # the ends of the bars, for each kind of ratio
        picked = defaultdict(list)
        for row in question["rows"]:
            if row["picked"]:
                picked[row["kind"]].append(estimates[row["estimate"]]["value"])
        # A finding taken out after the questions were grouped is no longer there to draw.
        question["kinds"] = {kind: len(picked[kind]) for kind in question["kinds"] if picked[kind]}
        question["several"] = max(question["kinds"].values(), default=0) > 1
        question["ranges"] = {kind: [min(values), max(values)] for kind, values in picked.items() if values}
        question["main_kind"] = max(question["kinds"], key=lambda k: (question["kinds"][k], -RATIO_FAMILIES.index(k)),
                                    default=None)
    found.sort(key=in_order)

    vocabulary = {
        "population": _values("population", _used(found, "population", names, "population")),
        "drug": [{"key": key, "label": label, "token": slugify(label)} for key, label in
                 sorted(drugs.items(), key=lambda item: (item[0] in (names.rollup or {}).get("members", ()), item[1]))],
        "comparison": _values("class", sorted(
            {(q["key"]["comparator_class"], names.of("class", q["key"]["comparator_class"])) for q in by_class},
            key=lambda item: ("+" in item[0], item[1].lower()))),
        "outcome": _values("outcome", _used(found, "outcome", names, "outcome")),
        "outcome_type": _values("outcome_type", [(k, names.of("outcome_type", k)) for k in (synthesis["labels"].get("outcome_type") or {})
                                                 if any(q["key"]["outcome_type"] == k for q in found)]),
    }
    from datetime import date
    search, grouped = _search_record(store), str(synthesis.get("generated") or "")[:10]
    counts = synthesis.get("counts") or {}
    has_text = {study_id for study_id, study in nodes.items()
                if local_fulltext_path(store / "fulltext", study_id, study=study) is not None}
    read = {study_id for study_id, claims in by_study.items() if any(c.added_by_hand is None for c in claims)}
    for study in studies:
        study["used"] = study["id"] in by_study
    return {
        "format": FORMAT, "store": store.name,
        "project": {"name": _project_name(store), "topic": names.words["topic"], "index": names.words["index"],
                    "rollup": names.rollup["label"] if names.rollup else None, "version": RELEASE,
                    "grouped": grouped or date.today().isoformat(), "searched": search["date"], "sources": search["sources"],
                    "stale": _synthesis_staleness(store, synthesis), "types": synthesis["labels"].get("outcome_type") or {}},
        "counts": {"studies": counts.get("studies", len(studies)), "findings": counts.get("findings"),
                   "in_questions": counts.get("in_questions"), "questions": counts.get("questions", len(by_class)),
                   "several": counts.get("multi_study_questions"), "full_text": len(has_text & read),
                   # Not on the dashboard yet: nothing was read, because there is no full text.
                   "waiting": len(set(nodes) - has_text - read), "binned": counts.get("binned") or {},
                   "direction": counts.get("direction") or {}},
        "studies": studies, "estimates": estimates, "questions": found, "vocabulary": vocabulary,
        "phrases": _phrases(names, vocabulary), "filler": sorted(names.words.get("filler") or [], key=lambda w: -len(w)),
        "other_levels": _leftovers(synthesis, names, order), "bins": synthesis.get("bins") or {},
        "bin_labels": (synthesis.get("labels") or {}).get("bins") or {},
    }


def _all_ids(row: dict[str, Any]) -> list[str]:
    found = [i for pick in row["picks"] for i in (pick["primary"], *pick.get("secondary", []))]
    for name in ("other_measures", "direction_unknown", "invalid_value", "in_words"):
        found += row.get(name) or []
    return found


def _used(questions: list[dict], part: str, names: _Names, kind: str) -> list[tuple[str, str]]:
    listed = Counter(q["key"][part] for q in questions)
    if part == "population":
        return [(key, names.of(kind, key)) for key, _ in listed.most_common()]
    return sorted(((key, names.of(kind, key)) for key in listed), key=lambda item: (":" in item[0], item[1].lower()))


def in_order(question: dict[str, Any]) -> tuple:
    """Most studies first; then most studies with one kind of ratio; then by title."""
    return (-question["n_studies"], -max(question["kinds"].values(), default=0), question["title"].lower(), question["hash"])


def _leftovers(synthesis: dict[str, Any], names: _Names, order: dict[str, int]) -> list[dict[str, Any]]:
    """Questions of the finer levels that have no page of their own (a single cancer within a
    group, a drug that the paper does not name), for the local app's list of all findings."""
    found = []
    for level, questions in (synthesis.get("levels") or {}).items():
        if level == "class|group":
            continue
        for q in questions:
            words = _titles(q["key"], names)
            found.append({"level": level, "title": words["title"], "type": words["type"], "people": words["people"],
                          "hash": question_hash(q["key"]), "n_studies": q["n_studies"], "kinds": q.get("by_family") or {},
                          "findings": sorted({i for row in q["studies"] for i in _all_ids(row)})})
    return found


def question_by_address(model: dict[str, Any], slug: str) -> dict[str, Any] | None:
    """The question a page address names. Only the hash at its end counts, so an address
    from before a wording changed still finds its question."""
    from living_evidence.tools.dashboard.wording import slug_hash
    wanted = slug_hash(slug)
    return next((q for q in model["questions"] if q["hash"] == wanted), None) if wanted else None


def listed(model: dict[str, Any], drug: str = ANY, *, single: bool = False, no_ratio: bool = False,
           mixed: bool = False) -> list[dict[str, Any]]:
    """The index page's list for one choice of drug and the "Also show" boxes. The page's own
    script applies the same rule; a test holds the two together."""
    def role(question: dict[str, Any]) -> str | None:
        return question["lists"].get(drug) if drug != EVERY else "main" if question["level"] == "class" else None
    return [q for q in model["questions"] if (part := role(q)) and (mixed or part == "main")
            and (q["several"] or (single if q["kinds"] else no_ratio))]


def list_counts(model: dict[str, Any], drug: str = ANY) -> dict[str, int]:
    """How many questions each part of the index page holds."""
    several = len(listed(model, drug))
    return {"several": several, "single": len(listed(model, drug, single=True)) - several,
            "no_ratio": len(listed(model, drug, no_ratio=True)) - several,
            "mixed": len(listed(model, drug, mixed=True)) - several}


def several_studies(model: dict[str, Any]) -> str:
    """How many questions have several studies, and how many of them the index page lists at first."""
    every, first = list_counts(model, EVERY)["several"], list_counts(model)["several"]
    said = f"{every:,} with several studies" if every else "none with several studies"
    if every == first:
        return said + (", shown first on the dashboard" if every else "")
    alone = f"of them about {model['project']['index']['short']} alone"
    return f"{said}; {first:,} {alone}, shown first on the dashboard" if first else f"{said}; none {alone}"
