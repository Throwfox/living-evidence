"""The dashboard's pages, drawn from the view model with one set of templates.

`mode` is "internal" (the local app and the project's dashboard.html) or "public" (the
exported site). A public page is given the public copy of the model (public.py), so what may
not be published is not there to be drawn.
"""
from __future__ import annotations

import base64
import gzip
import hashlib
import json
import re
from collections import Counter, defaultdict
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlencode

from living_evidence.tools.dashboard.model import ANY, PICKED, SAME_WITH_ROLLUP, list_counts, listed, several_studies
from living_evidence.tools.dashboard.wording import KIND_NAMES, lower, number, upper
from living_evidence.tools.file_memory import remembered
from living_evidence.tools.synthesis.measures import RATIO_FAMILIES

SITE = Path(__file__).with_name("site")
ASSETS = SITE / "assets"
PAGE_SIZE = 50
_ANALYSIS = {"main": "Main analysis", "sensitivity": "Sensitivity analysis", "subgroup": "Subgroup analysis",
             "unclear": "Type of analysis not clear"}
_ADJUSTED = {"fully_adjusted": "adjusted", "partly_adjusted": "partly adjusted", "unadjusted": "not adjusted",
             "unclear": "adjustment not clear"}
_ABSTRACT = {"same": "Same value in the abstract", "different": "Different value in the abstract",
             "not": "Not reported in the abstract"}
_DESIGNS = {"cohort": "Cohort", "case_control": "Case-control", "rct": "Randomised trial", "cross_sectional": "Cross-sectional"}
_DIRECTION = {"wording": "Direction from the paper's wording", "from_study_design": "Direction from the study's design",
              "from_other_findings": "Direction inferred from other results", "unknown": "Direction unknown"}


def asset_version() -> str:
    """Changes with the styles and scripts, so a browser never keeps an old one."""
    digest = hashlib.sha256()
    for name in ("styles.css", "plot.js", "app.js", "tour.css", "tour.js"):
        digest.update((ASSETS / name).read_bytes())
    return digest.hexdigest()[:10]


def tour_data(name: str, *, drug: str = "", here: str = "", base: str = "") -> dict[str, Any]:
    """One guided tour of site/tour.json as the page's script takes it: "dashboard", or "steps"
    with the page it is on (`here`) and the address before every stop's page (`base`)."""
    text = json.loads((SITE / "tour.json").read_text(encoding="utf-8"))
    stops = [{**stop, "text": stop["text"].replace("{drug}", drug)} for stop in text[name]["stops"]]
    return {**text[name], "stops": stops, "name": name, "buttons": text["buttons"], "here": here, "base": base,
            "whole": name == "steps"}


def _data_uri(path: Path, kind: str) -> str:
    return f"data:{kind};base64,{base64.b64encode(path.read_bytes()).decode('ascii')}"


class Links:
    """Where each page is. The app's pages have fixed addresses, the public site's are
    relative, and the single file keeps every page behind its own #."""
    app = ""
    inline: dict[str, str] | None = None

    def table(self, name: str) -> str:
        return name                            # beside the page that lists the tables

    def index(self, query: str = "") -> str:
        raise NotImplementedError


class AppLinks(Links):
    def __init__(self, store: str):
        self.app = f"/store/{store}"
        self.base = f"{self.app}/dashboard"

    def index(self, query=""):
        return self.base + (f"?{query}" if query else "")

    def question(self, slug):
        return f"{self.base}/q/{slug}"

    def about(self, part=""):
        return f"{self.base}/about" + (f"#{part}" if part else "")

    def findings(self, query=""):
        return f"{self.base}/findings" + (f"?{query}" if query else "")

    def data(self):
        return self.about("cite")

    def asset(self, name):
        return f"/dashboard-assets/{name}?v={asset_version()}"


class DemoLinks(AppLinks):
    """In the app's public copy: the public pages, with a way to the steps they came from."""

    def __init__(self, store: str):
        super().__init__(store)
        self.steps, self.app = self.app, ""

    def data(self):
        return f"{self.base}/data"

    def table(self, name):
        return f"{self.base}/data/{name}"


class PublicLinks(Links):
    def __init__(self, depth: int):
        self.root = "../" * depth

    def index(self, query=""):
        return (self.root or "./") + (f"?{query}" if query else "")

    def question(self, slug):
        return f"{self.root}q/{slug}/"

    def about(self, part=""):
        return f"{self.root}about/" + (f"#{part}" if part else "")

    def data(self):
        return f"{self.root}data/"

    def asset(self, name):
        return f"{self.root}assets/{name}"


class FileLinks(Links):
    def __init__(self) -> None:
        font = _data_uri(ASSETS / "fonts" / "HankenGrotesk-Variable.woff2", "font/woff2")
        css = (ASSETS / "styles.css").read_text(encoding="utf-8").replace("fonts/HankenGrotesk-Variable.woff2", font)
        self.inline = {"css": css + (ASSETS / "tour.css").read_text(encoding="utf-8"),
                       "plot": (ASSETS / "plot.js").read_text(encoding="utf-8"),
                       "app": (ASSETS / "app.js").read_text(encoding="utf-8"),
                       "tour": (ASSETS / "tour.js").read_text(encoding="utf-8"),
                       "favicon": _data_uri(ASSETS / "favicon.svg", "image/svg+xml")}

    def index(self, query=""):
        return "#/" + (f"?{query}" if query else "")

    def question(self, slug):
        return f"#/q/{slug}"

    def about(self, part=""):
        return "#/about"

    data = about


@lru_cache(maxsize=1)
def _templates():
    try:
        from jinja2 import Environment, FileSystemLoader, StrictUndefined
    except ImportError as exc:            # an installation from before the pages used templates
        raise RuntimeError('the dashboard needs Jinja2: run  pip install -e .  again') from exc
    return Environment(loader=FileSystemLoader(SITE / "templates"), autoescape=True, undefined=StrictUndefined,
                       trim_blocks=True, lstrip_blocks=True)


def _month(day: str | None, *, long: bool = False) -> str:
    """"Dec 2026", or "December 2026"; a date that cannot be read is given as it is."""
    try:
        return date.fromisoformat(str(day)[:10]).strftime("%B %Y" if long else "%b %Y") if day else ""
    except ValueError:
        return str(day)


def _day(day: str | None) -> str:
    try:
        found = date.fromisoformat(str(day)[:10])
    except (TypeError, ValueError):
        return str(day or "")
    return f"{found.day} {found:%B %Y}"


def _island(data: Any) -> str:
    """JSON for a <script> element: "</" would end it early."""
    return json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")


def _figure(value: float | None) -> str:
    """A number for the drawing scripts and the tables: exact enough, without a long tail."""
    return "" if value is None else f"{value:.6g}"


def _plural(n: int, one: str, many: str | None = None) -> str:
    return f"{n:,} {one if n == 1 else many or one + 's'}"


class Pages:
    """`marks`: what a person marked, by study, when it is read live; without it, what the
    model says. `notices`: what to tell the reader above every page. `demo`: the line and the
    link shown in the app's public copy, which draws the public pages."""

    def __init__(self, model: dict[str, Any], mode: str, *, settings: dict[str, Any] | None = None,
                 marks: dict[str, dict[str, Any]] | None = None, notices: list[dict[str, str]] | None = None,
                 demo: dict[str, str] | None = None):
        self.model, self.mode, self.marks, self.demo = model, mode, marks, demo
        if notices is None and model["project"].get("stale"):
            notices = [{"text": "The project changed after these questions were grouped. Run Group by question and Dashboard again in the app.",
                        "link": "", "name": ""}]
        self.notices = notices or []
        self.report = str((settings or {}).get("report_url") or "").strip() if mode == "public" else ""
        project = dict(model["project"])
        project["version"] = str((settings or {}).get("version") or project["version"])
        project.update(updated=_month(project.get("searched")), searched_long=_day(project.get("searched")),
                       grouped_long=_day(project["grouped"]), memory=model.get("store") or "public")
        self.project = project
        self.default = listed(model)
        self.tokens = {kind: {v["key"]: (i, v["token"]) for i, v in enumerate(values)}
                       for kind, values in model["vocabulary"].items()}
        self.logo = re.sub(r"<svg ", '<svg aria-hidden="true" ', (ASSETS / "logo-mark.svg").read_text(encoding="utf-8"), count=1)

    def _draw(self, template: str, links: Links, page: str, **context: Any) -> str:
        tour = tour_data("dashboard", drug=self.project["index"]["arm"]) if page == "questions" else None
        html = _templates().get_template(template).render(
            tour=tour, tour_island=_island(tour) if tour else "",
            mode=self.mode, demo=self.demo, links=links, page=page, project=self.project, counts=self.model["counts"], logo=self.logo,
            several=len(self.default), notices=self.notices, report_url=self.report, citation=self._citation("Questions about " + self.project["topic"]),
            **context)
        return re.sub(r"\n\s*\n+", "\n", html)

    def _citation(self, about: str) -> str:
        return f"Living Evidence. {about}. Version {self.project['version']}, {_month(self.project['grouped'], long=True)}."

    # ---- the index ----

    def _versus(self, question: dict[str, Any]) -> str:
        """What follows the outcome in a row: the drug only when it is not the usual class."""
        plain = question["index"] == self.project["index"]["short"] or question["level"] == "rollup"
        return ("" if plain else f"with {question['index']} ") + f"vs {question['versus']}"

    def _measures(self, question: dict[str, Any]) -> str:
        """What studies without a comparable ratio give instead."""
        estimates, found = self.model["estimates"], Counter()
        for item in question["without"]:
            for claim_id in item["other"]:
                found[upper(str(estimates[claim_id]["reported"].get("effect") or "").strip())] += 1
            if item["direction_unknown"]:
                found["Direction unknown"] += 1
        names = {"Rd": "Risk difference", "RD": "Risk difference"}
        merged = list(dict.fromkeys(names.get(k, k[:1] + k[1:].lower() if k.isupper() is False else k) for k, _ in found.most_common()))
        return ", ".join(merged[:2])

    def row(self, question: dict[str, Any], links: Links) -> dict[str, Any]:
        """One row of the index as the page first shows it; the page's script says the same."""
        kinds = sorted(question["kinds"].items(), key=lambda item: (-item[1], RATIO_FAMILIES.index(item[0])))
        n, made = question["n_studies"], {"slug": question["slug"], "href": links.question(question["slug"]),
                                          "outcome": question["outcome"], "versus": self._versus(question),
                                          "about": f"{question['type']} · {question['people']}", "studies": question["n_studies"]}
        if not kinds:
            return {**made, "main": "No ratio", "sub": self._measures(question) or "Results in words", "kind": "", "values": ""}
        if kinds[0][1] == 1 and len(kinds) > 1:
            return {**made, "main": "Different ratios", "sub": " · ".join(f"{k} ({c})" for k, c in kinds), "kind": "", "values": ""}
        kind, count = kinds[0]
        values = [self.model["estimates"][r["estimate"]]["value"] for r in question["rows"] if r["picked"] and r["kind"] == kind]
        low, high = number(min(values)), number(max(values))
        more = " ".join(f"+ {k} ({c})" for k, c in kinds[1:])
        return {**made, "main": f"{kind} {low}" + (f" – {high}" if high != low else ""), "kind": kind,
                "sub": ("1 study" if n == 1 else f"{count} of {n} studies") + (f" {more}" if more else ""),
                "values": ",".join(_figure(v) for v in values)}

    def index_data(self) -> dict[str, Any]:
        """What the index page's script searches and filters. Places in lists stand for names."""
        model = self.model
        rank = {q["hash"]: i for i, q in enumerate(
            sorted(model["questions"], key=lambda q: (q["title"].lower(), q["type"], q["people"], q["hash"])))}
        words = model["project"]["index"]
        questions = []
        for q in model["questions"]:
            if not q["lists"]:
                continue
            key = q["key"]
            entry = {"k": q["slug"], "h": q["title"], "o": q["outcome"], "v": self._versus(q), "a": f"{q['type']} · {q['people']}",
                     "l": {name: 1 if role == "main" else 2 for name, role in q["lists"].items()},
                     "p": self.tokens["population"][key["population"]][0], "g": self.tokens["outcome"][key["outcome"]][0],
                     "t": self.tokens["outcome_type"][key["outcome_type"]][0],
                     "c": [self.tokens["comparison"][c][0] for c in q["comparators"] if c in self.tokens["comparison"]],
                     "s": q["studies"], "r": rank[q["hash"]],
                     "e": [[r["study"], RATIO_FAMILIES.index(r["kind"]), float(_figure(e["value"])), e["analysis"],
                            int(e["adjustment"] in ("fully_adjusted", "partly_adjusted")), int(r["picked"])]
                           for r in q["rows"] for e in (model["estimates"][r["estimate"]],)]}
            if not q["kinds"]:
                entry["m"] = self._measures(q)
            questions.append(entry)
        used = [s for s in model["studies"] if s.get("used", True)]       # the others have no finding yet
        designs = Counter(s["design"] for s in used)
        years = sorted({s["year"] for s in used if s["year"]}, reverse=True)
        return {"page_size": PAGE_SIZE, "arm": words["arm"],
                "rollup": f"Any {words['arm']} or tirzepatide" if model["project"]["rollup"] else "",
                "studies": [[s["name"], s["year"], s["design"] or "none", s["pmid"]] for s in model["studies"]],
                "vocabulary": {kind: [{"label": v["label"], "token": v["token"]} for v in values]
                               for kind, values in model["vocabulary"].items()},
                "designs": [[k or "none", _DESIGNS.get(k, "Not recorded" if not k else upper(k.replace("_", " ")))]
                            for k, _ in designs.most_common()],
                "years": years[1:6], "phrases": model["phrases"], "filler": model["filler"], "questions": questions}

    def index(self, links: Links) -> str:
        outcomes = Counter()
        for q in self.default:
            outcomes[q["key"]["outcome"], q["outcome"]] = max(outcomes[q["key"]["outcome"], q["outcome"]], q["n_studies"])
        suggestions = [{"text": lower(name), "query": f"outcome={self.tokens['outcome'][key][1]}"}
                       for (key, name), _ in outcomes.most_common(4)]
        example = next((q for q in self.default[1:]), None)
        return self._draw("index.html", links, "questions", rows=[self.row(q, links) for q in self.default],
                          also=list_counts(self.model), page_size=PAGE_SIZE, suggestions=suggestions,
                          placeholder="Search a cancer, drug or comparison" + (
                              f", e.g. {lower(example['outcome'])} vs {example['versus'].replace(' inhibitors', '')}" if example else ""),
                          index_data=_island(self.index_data()))

    # ---- a question ----

    def _report_link(self, question: dict[str, Any], study: dict[str, Any], value: str) -> str:
        if not self.report:
            return ""
        subject = f"{question['title']}: {study['name']}"
        if self.report.startswith("mailto:"):
            body = f"Question: {question['title']}\nStudy: {study['name']}, PMID {study['pmid']}\nValue: {value}\n\nWhat should be checked:\n"
            return f"{self.report}{'&' if '?' in self.report else '?'}{urlencode({'subject': subject, 'body': body}, quote_via=quote)}"
        if re.match(r"https://github\.com/[^/]+/[^/]+/issues/new", self.report):
            return f"{self.report}{'&' if '?' in self.report else '?'}{urlencode({'title': subject}, quote_via=quote)}"
        return self.report

    def _source(self, question: dict[str, Any], row: dict[str, Any], n: int, links: Links) -> dict[str, Any]:
        estimate, study = self.model["estimates"][row["estimate"]], self.model["studies"][row["study"]]
        data = estimate["data"] or study.get("data") or ""
        shown = f"{row['kind']} {number(estimate['value'])}"
        # What a combined outcome counts differs by study, so each one's own words are given.
        counted = estimate["outcome"] if question["key"]["outcome_type"].startswith("composite") else ""
        details = [("Outcome", counted, True), ("Population", estimate["population"], True), ("Data", data, True), ("Design", estimate["design"], True),
                   ("Size", ", ".join(f"{s['n']:,} ({s['who']})" if s["who"] else f"{s['n']:,}" for s in estimate["sizes"]), True),
                   ("Analysis", f"{_ANALYSIS[estimate['analysis']]}, {_ADJUSTED[estimate['adjustment']]}", False)]
        notes = list(row["notes"])
        if row.get("why") and row["picked"]:
            notes.append(f"The study gives {row['among']} estimates for this question. This one is shown because {PICKED[row['why']]}.")
        abstract = estimate["abstract"]
        made = {
            "n": n, "study": study, "kind": row["kind"], "value": number(estimate["value"]), "est": _figure(estimate["value"]),
            "low": number(estimate["low"]) if estimate["low"] is not None else "", "high": number(estimate["high"]),
            "lo": _figure(estimate["low"]) if estimate["low"] is not None else None, "hi": _figure(estimate["high"]),
            "picked": row["picked"], "analysis": estimate["analysis"], "size": estimate["total"],
            "adjusted": estimate["adjustment"] in ("fully_adjusted", "partly_adjusted"),
            "labels": [label["text"] for label in row["labels"]], "population": estimate["population"], "data": data,
            "which": " · ".join(x for x in (counted, "" if row["picked"] else estimate["which"] or _ANALYSIS[estimate["analysis"]]) if x),
            "details": [d for d in details if d[1]], "where": estimate["where"]["text"],
            "passage": estimate["passage"], "notes": notes, "tour": False, "reader": "", "actions": None, "internal_notes": [], "report": "",
            "abstract": abstract and {"status": abstract["status"], "text": _ABSTRACT[abstract["status"]], "quote": abstract["quote"]},
        }
        if self.mode == "public":
            made["report"] = self._report_link(question, study, shown)
            return made
        review = (self.marks or {}).get(study["id"]) or {}
        flagged = study["flagged"] if self.marks is None else bool(review.get("flagged"))
        note = (study["flag"] if self.marks is None else review.get("note")) or ""
        if flagged:
            made["internal_notes"].append("A reviewer flagged this study" + (f": {note}" if note else "."))
        elif note:
            made["internal_notes"].append(f"Reviewer's note on this study: {note}")
        for change in estimate["corrected"]:
            made["internal_notes"].append(f"Corrected by hand: {change['field']} from {change['was']} to {change['now']}."
                                          + (f" {estimate['review_note']}" if estimate["review_note"] else ""))
        if (estimate.get("by_hand") or {}).get("note"):
            made["internal_notes"].append(f"On adding it by hand: {estimate['by_hand']['note']}")
        if estimate["part_by_hand"] and estimate["review_note"]:
            made["internal_notes"].append(f"Label added by hand. {estimate['review_note']}")
        made["internal_notes"] += [f"On the second value: {o['note']}" for o in estimate["also_printed"] if o["note"]]
        if not estimate["passage_has_number"]:
            made["internal_notes"].append("The saved passage does not contain this number. Look it up in the paper.")
        if links.app:
            page = f"{links.app}/studies/{study['id']}"
            made.update(reader=f"{page}#{row['estimate']}", actions={
                "review": f"{page}/abstract-review", "back": f"{links.question(question['slug'])}#study={study['pmid']}",
                "check": f"{page}/redo/fidelity", "extract": f"{page}/redo/extract",
                "notes": f"{links.app}/step/extract?view=detailed&abstracts=all#study-{study['id']}",
                "reviewed": bool(review.get("reviewed")), "flagged": flagged})
        return made

    def _without(self, item: dict[str, Any], links: Links) -> dict[str, Any]:
        """A study of the question that has no ratio to draw, and what it gives instead."""
        estimates, study, lines = self.model["estimates"], self.model["studies"][item["study"]], []

        def told(claim_id: str) -> str:
            reported = estimates[claim_id]["reported"]
            interval = reported.get("interval")
            text = f"{upper(str(reported.get('effect') or 'Result'))} {number(reported.get('value'))}" + (
                f" ({number(interval[0])} to {number(interval[1])})" if interval and None not in interval else "")
            return re.sub(r"(?<![\w.])-(?=\d)", "\u2212", text)

        if item["other"]:
            more = len(item["other"]) - 3
            lines.append("Reports: " + "; ".join(told(i) for i in item["other"][:3]) + (f"; and {more} more" if more > 0 else ""))
        if item["direction_unknown"]:
            lines.append("The paper does not say which group the ratio is relative to: "
                         + "; ".join(told(i) for i in item["direction_unknown"][:3]))
        if item["invalid"]:
            lines.append("The number printed cannot be a ratio (zero or below).")
        if item["in_words"]:
            said = [estimates[i]["in_words"] for i in item["in_words"] if estimates[i]["in_words"]]
            lines.append("Reports a result in words" + (f": {said[0]}" if said else "."))
        return {"study": study, "lines": lines, "link": f"{links.app}/studies/{study['id']}" if links.app and self.mode == "internal" else ""}

    def _others(self, question: dict[str, Any]) -> list[dict[str, Any]]:
        """Other questions about the same outcome, of the same list of drugs."""
        drug = next((d for d in (ANY, SAME_WITH_ROLLUP) if d in question["lists"]), next(iter(question["lists"]), None))
        same = [q for q in self.model["questions"] if q["key"]["outcome"] == question["key"]["outcome"] and q is not question
                and drug in q["lists"] and (q["lists"][drug] == "main" or question["lists"].get(drug) == "mixed") and q["kinds"]]
        same.sort(key=lambda q: (not q["several"], q["type"] != question["type"], q["people"] != question["people"], -q["n_studies"]))
        found = []
        for q in same[:8]:
            extra = [lower(q["type"])] if q["type"] != question["type"] else []
            if q["people"] != question["people"]:
                extra.append(lower(q["people"]))
            if q["index"] != question["index"]:
                extra.append(q["index"])
            found.append({"slug": q["slug"], "n": q["n_studies"], "text": f"vs {q['versus']}" + (f", {', '.join(extra)}" if extra else "")})
        return found

    def _messages(self, question: dict[str, Any]) -> list[dict[str, str]]:
        short, found, parts = self.project["index"]["short"], [], question["key"]["index_class"].split("+")
        if question["definition"]:
            found.append({"strong": "Studies count different things here.", "text": question["definition"]})
        if len(parts) > 1 and "mixed" in question["lists"].values():
            others = [p for p in question["index"].split(" + ") if p != short]
            if others == ["tirzepatide"]:
                found.append({"strong": f"These studies count {short} and tirzepatide together.",
                              "text": f"Results describe both, not {short} alone."})
            else:
                found.append({"strong": f"In these studies, {short} were given or counted together with other drugs.",
                              "text": f"Results describe the combination, not {short} alone."})
        kinds = question["kinds"]
        if not kinds:
            found.append({"strong": "No study here gives a ratio that can be compared.",
                          "text": "What each study reports is listed below."})
        elif max(kinds.values()) == 1 and len(kinds) > 1:
            found.append({"strong": "These studies report different kinds of ratios," if question["n_studies"] > 1 else
                          "This study reports different kinds of ratios,",
                          "text": "so they are listed separately and not drawn on one scale."})
        elif max(kinds.values()) == 1:
            found.append({"strong": "", "text": "Only one study has a comparable result for this question, so there is no range to show."})
        return found

    def _overlap(self, question: dict[str, Any]) -> list[str]:
        estimates, using = self.model["estimates"], defaultdict(set)
        for row in question["rows"]:
            if row["picked"]:
                for network in estimates[row["estimate"]]["networks"] or self.model["studies"][row["study"]]["networks"]:
                    using[network].add(row["study"])
        return [f"{len(who)} of these studies use {network}, so they may include some of the same people."
                for network, who in sorted(using.items(), key=lambda item: (-len(item[1]), item[0])) if len(who) > 1]

    def question(self, question: dict[str, Any], links: Links) -> str:
        n, kinds = 0, sorted(question["kinds"], key=lambda k: (-question["kinds"][k], RATIO_FAMILIES.index(k)))
        tabs = []
        for kind in kinds:
            rows = sorted((r for r in question["rows"] if r["kind"] == kind),
                          key=lambda r: (not r["picked"], self.model["estimates"][r["estimate"]]["value"]))
            made = []
            for row in rows:
                n += 1
                made.append(self._source(question, row, n, links))
            # The tour explains a study on one that has a label, when there is one.
            picked = [row for row in made if row["picked"]]
            next((row for row in picked if row["labels"]), (picked or made)[0])["tour"] = True
            low, high = (number(v) for v in question["ranges"][kind])
            one = sum(r["picked"] for r in rows) == 1
            tabs.append({"kind": kind, "name": upper(KIND_NAMES[kind]), "count": sum(r["picked"] for r in rows), "rows": made,
                         "range": low if one or low == high else f"{low} – {high}",
                         "range_text": f"The one {KIND_NAMES[kind]}" if one else f"Lowest to highest {KIND_NAMES[kind]}"})
        reports = [f"{question['kinds'][k]} {'reports' if question['kinds'][k] == 1 else 'report'} "
                   f"{'an' if KIND_NAMES[k][0] in 'aeio' else 'a'} {KIND_NAMES[k]}" for k in kinds]
        without = [self._without(item, links) for item in question["without"]]
        if without:
            reports.append(f"{len(without)} {'has' if len(without) == 1 else 'have'} no comparable ratio" if kinds else "None has a comparable ratio")
        place = next((i for i, q in enumerate(self.default) if q is question), None)
        pager = None if place is None else {
            "at": place + 1, "of": len(self.default), "previous": self.default[place - 1] if place else None,
            "next": self.default[place + 1] if place + 1 < len(self.default) else None}
        arm = self.project["index"]["arm"] if question["index"].startswith(self.project["index"]["short"]) else question["index"]
        words = {**question, "outcome_lower": lower(question["outcome"]), "tabs": tabs, "without": without,
                 "arm": arm if arm != self.project["index"]["arm"] and len(arm) <= 40 else "",
                 "versus_line": f"{arm} vs {question['versus']}",
                 "versus_words": self._versus(question), "reports": ", ".join(reports), "others": self._others(question),
                 "outcome_query": f"outcome={self.tokens['outcome'][question['key']['outcome']][1]}",
                 "messages": self._messages(question), "overlap": self._overlap(question),
                 "citation": self._citation(question["title"] + (f" ({lower(question['people'])}; {lower(question['type'])})"))}
        return self._draw("question.html", links, "questions", q=words, pager=pager)

    def about(self, links: Links) -> str:
        return self._draw("about.html", links, "about")

    def missing(self, links: Links) -> str:
        """What an unknown address shows on the public site."""
        return self._draw("missing.html", links, "missing")

    def data(self, links: Links, files: list[dict[str, Any]]) -> str:
        return self._draw("data.html", links, "data", files=files)

    # ---- all findings, in the local app only ----

    def findings(self, links: AppLinks, params: dict[str, str]) -> str:
        """Every finding in use, with what the questions leave out."""
        model, estimates, studies = self.model, self.model["estimates"], self.model["studies"]
        chosen = {name: (params.get(name) or "").strip() for name in ("q", "where", "analysis", "level", "one")}
        chosen["any"] = any(chosen.values())
        home = {}
        for question in model["questions"]:
            if question["level"] == "class":
                for row in question["rows"]:
                    home[row["estimate"]] = question
                for item in question["without"]:
                    for name in ("other", "direction_unknown", "invalid", "in_words"):
                        home.update(dict.fromkeys(item[name], question))
        labels = model["bin_labels"]
        words = [w for w in re.split(r"\s+", chosen["q"].lower()) if w]

        def text(claim_id: str) -> str:
            e, s = estimates[claim_id], studies[estimates[claim_id]["study"]]
            return " ".join((s["name"], s["pmid"], s["title"], e["intervention"], e["comparator"], e["outcome"], e["population"])).lower()

        finer, one, pool = None, "", list(estimates)
        if chosen["one"]:
            level, _, wanted = chosen["one"].partition(":")
            found = next((q for q in model["other_levels"] if q["level"] == level and q["hash"] == wanted), None)
            pool, one = ([i for i in found["findings"] if i in estimates], found["title"]) if found else ([], "Not found")
        elif chosen["level"]:
            finer = [{**q, "link": links.findings(urlencode({"one": f"{q['level']}:{q['hash']}"})),
                      "ratios": ", ".join(f"{k} ({n})" for k, n in q["kinds"].items()) or "none"}
                     for q in model["other_levels"] if q["level"] == chosen["level"]
                     and all(w in f"{q['title']} {q['type']} {q['people']}".lower() for w in words)]
            finer.sort(key=lambda q: (-max(q["kinds"].values(), default=0), -q["n_studies"], q["title"]))
        rows = [i for i in pool if (not chosen["where"] or (chosen["where"] == "question" and i in home) or estimates[i]["bin"] == chosen["where"])
                and (not chosen["analysis"] or estimates[i]["analysis"] == chosen["analysis"])
                and (finer is not None or all(w in text(i) for w in words))]
        rows.sort(key=lambda i: (studies[estimates[i]["study"]]["name"], estimates[i]["outcome"], i))
        pages = max(1, -(-len(rows) // 100))
        at = min(max(int(params["page"]) if str(params.get("page", "")).isdigit() else 1, 1), pages)

        def line(claim_id: str) -> dict[str, Any]:
            e = estimates[claim_id]
            study, reported = studies[e["study"]], e["reported"]
            interval = reported.get("interval")
            result = (f"{reported.get('effect') or ''} {number(reported.get('value'))}" + (
                f" ({number(interval[0])} to {number(interval[1])})" if interval and None not in interval else "")
                if reported.get("value") is not None else e["in_words"] or "in words")
            return {"study": study, "link": f"{links.app}/studies/{study['id']}#{claim_id}", "result": result.strip(),
                    "here": f"{e['kind']} {number(e['value'])}" if e["inverted"] and e["value"] is not None else "",
                    "by_hand": bool(e.get("by_hand")),
                    "comparison": e["intervention"] + (f" vs {e['comparator']}" if e["comparator"] else ""), "outcome": e["outcome"],
                    "population": e["population"], "analysis": f"{_ANALYSIS[e['analysis']]}, {_ADJUSTED[e['adjustment']]}" if reported.get("value") is not None else "—",
                    "which": e["which"], "direction": _DIRECTION.get(e["direction"] or "", ""), "question": home.get(claim_id),
                    "where": labels.get(e["bin"] or "", upper(str(e["bin"] or "").replace("_", " ")) or "In no question")}

        binned = Counter(e["bin"] for e in estimates.values() if e["bin"])
        places = [("question", "In a question", len(home)), *((k, labels.get(k, k), n) for k, n in binned.most_common())]
        directions = model["counts"]["direction"]
        return self._draw("findings.html", links, "findings", chosen=chosen, places=places, finer=finer, one=one, total=len(rows),
                          several_said=several_studies(model),
                          levels=[("drug|group", "By single drug, also combined or not named"), ("class|specific", "By single cancer within a group"),
                                  ("drug|specific", "By single drug and single cancer")],
                          rows=[line(i) for i in rows[(at - 1) * 100:at * 100]], pages=pages, at=at,
                          directions=", ".join(f"{n:,} {t}" for t, n in (
                              ("from the wording", directions.get("wording")), ("from the study's design", directions.get("from_study_design")),
                              ("inferred from other results", directions.get("from_other_findings")), ("unknown", directions.get("unknown"))) if n),
                          page_link=lambda n: links.findings(urlencode({**{k: v for k, v in chosen.items() if v and k != "any"}, "page": n})))


# ---- the project's dashboard.html -----------------------------------------------------------

def _pack(data: Any) -> str:
    raw = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return base64.b64encode(gzip.compress(raw, 6, mtime=0)).decode("ascii")


def single_file(model: dict[str, Any]) -> str:
    """The whole dashboard as one file that opens without the app. It carries the view model
    too: the app draws its pages from what the Dashboard step last wrote here."""
    pages, links = Pages(model, "internal"), FileLinks()

    def inside(html: str) -> str:
        found = re.search(r'<div id="page">(.*)</div>\s*<footer', html, re.S)
        return found.group(1) if found else ""

    held = {f"/q/{q['slug']}": inside(pages.question(q, links)) for q in model["questions"]}
    held["/about"] = inside(pages.about(links))
    islands = (f'<script type="application/octet-stream" id="le-pages">{_pack(held)}</script>\n'
               f'<script type="application/octet-stream" id="le-model">{_pack(model)}</script>\n')
    html = pages.index(links)
    at = html.index("<script>", html.rindex("</footer>"))         # before the scripts at the end
    return html[:at] + islands + html[at:]


def read_model(path: str | Path) -> dict[str, Any] | None:
    """The view model a dashboard.html carries, or None for one from an earlier version."""
    text = Path(path).read_text(encoding="utf-8")
    found = re.search(r'id="le-model">([A-Za-z0-9+/=]+)</script>', text)
    if not found:
        return None
    model = json.loads(gzip.decompress(base64.b64decode(found.group(1))))
    # A dashboard stays as it was built until the step runs again, so what a later version added
    # can be missing. Its pages still have to open.
    model["counts"].setdefault("waiting", 0)
    for study in model["studies"]:
        study.setdefault("used", True)
    for estimate in model["estimates"].values():
        estimate.setdefault("by_hand", None)
    return model


def dashboard_model(store: Path) -> dict[str, Any] | None:
    """The view model in the project's dashboard, or None when there is none to show."""
    try:
        return remembered(store / "dashboard.html", read_model, "dashboard-model")
    except (OSError, ValueError):
        return None
