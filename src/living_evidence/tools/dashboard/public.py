"""The public copy of the dashboard's view model, and the check on what was written from it.

The copy is made by naming what may be published. Anything not named here (internal IDs,
notes, corrections, review state, project and store names) never reaches a public page.
`check` then reads every file of the finished site and refuses it if something slipped in.
"""
from __future__ import annotations

import csv
import io
import json
import re
import shutil
import tempfile
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Iterable

from living_evidence.tools.dashboard.wording import excerpt

PASSAGE_WORDS = 20
STRETCH = 40        # words in a row from a paper that no page may hold, whatever they are used for
_ESTIMATE = ("study", "kind", "value", "low", "high", "analysis", "adjustment", "which", "population", "design",
             "sizes", "total", "where", "outcome", "intervention", "comparator", "networks")
_STUDY = ("name", "author", "year", "title", "pmid", "doi", "design", "data", "networks", "used")
_QUESTION = ("slug", "hash", "key", "level", "outcome", "type", "people", "index", "versus", "title", "subtitle", "comparators",
             "n_studies", "kinds", "several", "studies", "definition", "lists", "ranges", "main_kind")
_ROW = ("study", "kind", "picked", "why", "among", "labels", "notes")
_PROJECT = ("topic", "index", "rollup", "version", "grouped", "searched", "sources")
_COUNTS = ("studies", "findings", "questions", "several", "full_text", "waiting")


def _only(item: dict[str, Any], names: Iterable[str]) -> dict[str, Any]:
    return {name: item[name] for name in names if name in item}


def public_model(model: dict[str, Any], *, passage_words: int = PASSAGE_WORDS) -> dict[str, Any]:
    """What may be published of a view model. Passages keep at most `passage_words` words;
    0 leaves only the place in the paper."""
    renamed = {claim_id: f"e{i}" for i, claim_id in enumerate(model["estimates"], 1)}

    def ids(found: list[str]) -> list[str]:
        return [renamed[i] for i in found if i in renamed]

    estimates = {}
    for claim_id, estimate in model["estimates"].items():
        kept = _only(estimate, _ESTIMATE)
        value = estimate["reported"].get("value")
        # A passage without the number would not show where it comes from.
        kept["passage"] = (excerpt(estimate["passage"], passage_words, value)
                           if estimate["passage_has_number"] else "")
        kept["reported"] = _only(estimate["reported"], ("effect", "value", "interval"))
        kept["in_words"] = excerpt(estimate["in_words"] or "", passage_words)
        kept["data"] = estimate["data"]
        added = estimate.get("by_hand")
        kept["by_hand"] = {"place": added["place"]} if added else None          # the note stays inside
        found = estimate["abstract"]
        kept["abstract"] = found and {"status": found["status"], "quote": excerpt(found["quote"], passage_words, value)}
        estimates[renamed[claim_id]] = kept
    questions = []
    for question in model["questions"]:
        kept = _only(question, _QUESTION)
        kept["rows"] = [{**_only(row, _ROW), "estimate": renamed[row["estimate"]]} for row in question["rows"]]
        kept["without"] = [{"study": item["study"], **{name: ids(item[name]) for name in
                                                       ("other", "direction_unknown", "invalid", "in_words")}}
                           for item in question["without"]]
        questions.append(kept)
    return {"format": model["format"], "project": {**_only(model["project"], _PROJECT), "stale": None},
            "counts": _only(model["counts"], _COUNTS), "studies": [_only(s, _STUDY) for s in model["studies"]],
            "estimates": estimates, "questions": questions, "vocabulary": model["vocabulary"],
            "phrases": model["phrases"], "filler": model["filler"]}


# ---- the privacy check ----------------------------------------------------------------------

# IDs of this system's own records: findings, studies, questions, chunks, review keys.
_IDS = re.compile(r"\b(?:c|s|q|ch|t|cf|est|esd|fam|rkv|run|wf)_[0-9a-f]{6,}\b")
_PATHS = re.compile(r"(?:/Users/|/home/|/private/|/var/folders/|/tmp/|file://|\b[A-Za-z]:\\\\?[A-Za-z])")
_KEYS = re.compile(r"\bsk-[A-Za-z0-9_-]{12,}|\b(?:ghp|gho|github_pat|xox[bap]|AKIA)[A-Za-z0-9_-]{12,}|"
                   r"(?:api[_-]?key|secret|password|bearer)\s*[=:]\s*[\"']?[A-Za-z0-9_-]{12,}", re.I)
# Words that judge an author or a paper. Checked in our own text, not in titles and quotes.
BANNED = re.compile(r"\b(?:overclaim\w*|over-claim\w*|errors?|erroneous\w*|wrong\w*|mistakes?|mislead\w*|misreport\w*|"
                    r"exaggerat\w*|unsupported|flawed)\b", re.I)
_INTERNAL = re.compile(r"\b(?:config\.json|openrouter|stores/|state\.json|abstract-review|/redo/)\b|\$\d+\.\d{2}", re.I)
_VOID = {"meta", "link", "input", "br", "hr", "img", "path", "circle", "rect"}


class _Text(HTMLParser):
    """A page's text, with what is quoted from papers kept apart from our own words."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.stack: list[tuple[str, bool, bool]] = []
        self.own: list[str] = []
        self.passages: list[str] = []
        self.paper: list[str] = []             # descriptions and names taken from papers
        self.skip = 0

    def handle_starttag(self, tag, attrs):
        names = dict(attrs)
        for name in ("aria-label", "title", "content", "placeholder"):
            if names.get(name):
                self.own.append(names[name])
        if tag in _VOID:
            return
        paper = "data-paper" in names or bool(self.stack and self.stack[-1][1])
        passage = "data-passage" in names
        if passage:
            self.passages.append("")
        self.stack.append((tag, paper, passage or bool(self.stack and self.stack[-1][2])))
        self.skip += tag in ("script", "style")

    def handle_endtag(self, tag):
        while self.stack:
            name, _, _ = self.stack.pop()
            self.skip -= name in ("script", "style")
            if name == tag:
                break

    def handle_data(self, data):
        if self.skip:
            return
        paper, passage = (self.stack[-1][1], self.stack[-1][2]) if self.stack else (False, False)
        if passage:
            self.passages[-1] += data
        elif paper:
            self.paper.append(data)
        else:
            self.own.append(data)


_PAPER_COLUMNS = {"title", "passage", "population", "data", "design", "outcome_in_paper", "comparison_in_paper",
                  "analysis_in_paper"}


def _runs(text: str, length: int) -> set[int]:
    """Every stretch of `length` words of a text, as numbers to compare."""
    words = [w for w in (re.sub(r"[\W_]+", "", word) for word in text.lower().split()) if w]
    return {hash(tuple(words[i:i + length])) for i in range(len(words) - length + 1)}


def check(folder: str | Path, *, passage_words: int = PASSAGE_WORDS, secrets: Iterable[str] = (),
          full_texts: Iterable[str] = (), titles: Iterable[str] = (), names: Iterable[str] = ()) -> list[str]:
    """What must not be in the public site and is. An empty list means it may be published.

    `secrets` are values that must not appear at all (keys from the settings); `names` are
    the project's own names on this computer; `full_texts` are the papers' texts, of which no
    long stretch may appear, their `titles` apart."""
    folder, found = Path(folder), []
    secrets = [s for s in secrets if s and len(s) >= 8]
    names = [n for n in names if n and len(n) >= 4]
    length = max(passage_words, STRETCH) + 1
    copied: set[int] = set()
    for text in full_texts:
        copied |= _runs(text, length)
    for title in titles:
        copied -= _runs(title, length)

    def look(where: str, text: str, own: str, passages: list[str], paper: list[str]) -> None:
        for what, pattern in (("an internal ID", _IDS), ("a path on this computer", _PATHS), ("a key", _KEYS),
                              ("something from the local app", _INTERNAL)):
            if hit := pattern.search(text):
                shown = "" if what == "a key" else f": {hit.group(0)[:60]}"
                found.append(f"{where}: {what}{shown}")
        found.extend(f"{where}: a value from the settings that must stay private" for s in secrets if s in text)
        found.extend(f"{where}: the project's own name" for n in names if n.lower() in text.lower())
        if hit := BANNED.search(own):
            found.append(f"{where}: the word “{hit.group(0)}”")
        for passage in passages:
            words = len(passage.split())
            if words > passage_words:
                found.append(f"{where}: a passage of {words} words (at most {passage_words})")
        if copied and any(_runs(part, length) & copied for part in (own, *passages, *paper)):
            found.append(f"{where}: a long stretch of a paper's text")

    for path in sorted(p for p in folder.rglob("*") if p.is_file()):
        where = path.relative_to(folder).as_posix()
        if path.suffix in (".woff2", ".png", ".ico"):
            continue
        text = path.read_text(encoding="utf-8")
        if path.suffix == ".html":
            page = _Text()
            page.feed(text)
            data = re.findall(r'<script type="application/json"[^>]*>(.*?)</script>', text, re.S)
            look(where, text, " ".join(page.own), page.passages, page.paper)
            for blob in data:
                json.loads(blob)
        elif path.suffix == ".csv":
            rows = list(csv.DictReader(io.StringIO(text.lstrip("\ufeff"))))
            own = " ".join(str(v) for row in rows for k, v in row.items() if k not in _PAPER_COLUMNS)
            look(where, text, own, [row["passage"] for row in rows if row.get("passage")],
                 [str(row[c]) for row in rows for c in _PAPER_COLUMNS if row.get(c)])
        elif path.suffix in (".js", ".css", ".txt", ".svg", ".json", ".xml", ""):
            for what, pattern in (("an internal ID", _IDS), ("a path on this computer", _PATHS), ("a key", _KEYS)):
                if hit := pattern.search(text):
                    found.append(f"{where}: {what}" + ("" if what == "a key" else f": {hit.group(0)[:60]}"))
        else:
            found.append(f"{where}: a kind of file the site should not hold")
    return found


# ---- the export -----------------------------------------------------------------------------

class ExportRefused(RuntimeError):
    """The site was not written. `problems` says why, one line each."""

    def __init__(self, problems: list[str]):
        super().__init__(problems[0] if len(problems) == 1 else
                         f"{len(problems)} problems, the first: {problems[0]}")
        self.problems = problems


MARK = "site.json"                         # what tells an earlier export from any other folder
_ASSETS = ("styles.css", "plot.js", "app.js", "tour.css", "tour.js", "favicon.svg", "logo-mark.svg",
           "fonts/HankenGrotesk-Variable.woff2", "fonts/OFL.txt")
_HEADERS = """/*
  X-Content-Type-Options: nosniff
  Referrer-Policy: strict-origin-when-cross-origin
/assets/*
  Cache-Control: public, max-age=3600
"""


def default_folder(store: str | Path) -> Path:
    """`public-site/<project>` beside the folder the projects are in; git-ignored."""
    store = Path(store).resolve()
    return store.parent.parent / "public-site" / store.name


def _csv(rows: list[dict[str, Any]], columns: list[str]) -> str:
    def cell(value: Any) -> Any:
        """A text a spreadsheet would take for a formula is given as text."""
        if isinstance(value, str) and re.match(r"[=+@\t\r]|-(?![\d.]+$)", value):
            return "'" + value
        return "" if value is None else value

    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(columns)
    writer.writerows([cell(row.get(c)) for c in columns] for row in rows)
    return "\ufeff" + out.getvalue()


def _tables(model: dict[str, Any]) -> list[tuple[str, str, list[dict[str, Any]], list[str]]]:
    """The three tables: questions, the estimates in them, and the studies."""
    kinds = ("HR", "RR", "OR", "IRR")
    estimates, studies = model["estimates"], model["studies"]
    questions, results = [], []
    for q in model["questions"]:
        entry = {"question": q["slug"], "title": q["title"], "outcome": q["outcome"], "outcome_type": q["type"],
                 "population": q["people"], "drug": q["index"], "compared_with": q["versus"], "studies": q["n_studies"],
                 "several_studies": "yes" if q["several"] else "no"}
        for kind in kinds:
            low, high = q["ranges"].get(kind, (None, None))
            entry.update({f"{kind}_studies": q["kinds"].get(kind, 0), f"{kind}_lowest": low and round(low, 4),
                          f"{kind}_highest": high and round(high, 4)})
        questions.append(entry)
        for row in q["rows"]:
            e = estimates[row["estimate"]]
            s, reported, found = studies[row["study"]], e["reported"], e["abstract"] or {}
            results.append({
                "question": q["slug"], "pmid": s["pmid"], "study": s["name"], "ratio": row["kind"],
                **{name: None if e[name] is None else round(e[name], 4) for name in ("value", "low", "high")},
                "shown_for_study": "yes" if row["picked"] else "no", "analysis": e["analysis"], "adjustment": e["adjustment"].replace("_", " "),
                "labels": "; ".join(label["text"] for label in row["labels"]), "value_in_paper": reported.get("value"),
                "analysis_in_paper": e["which"], "comparison_in_paper": " vs ".join(x for x in (e["intervention"], e["comparator"]) if x),
                "outcome_in_paper": e["outcome"], "population": e["population"], "data": e["data"] or s["data"], "design": e["design"],
                "people": e["total"], "where_in_paper": e["where"]["text"], "passage": e["passage"],
                "in_abstract": {"same": "same value", "different": "different value", "not": "not reported"}.get(found.get("status"), "no abstract"),
                "added_by_hand": "yes" if e.get("by_hand") else "no",
                "notes": " ".join(row["notes"])})
    papers = [{"pmid": s["pmid"], "doi": s["doi"], "first_author": s["author"], "year": s["year"], "title": s["title"],
               "design": s["design"].replace("_", "-"), "data": s["data"]} for s in studies if s.get("used", True)]
    return [("questions.csv", "One row per question: its parts, how many studies it has, and the lowest and highest estimate for each kind of ratio.",
             questions, list(questions[0]) if questions else ["question"]),
            ("estimates.csv", "One row per estimate in a question: the study, the ratio with its interval, the kind of analysis, and where the number is in the paper.",
             results, list(results[0]) if results else ["question"]),
            ("studies.csv", "One row per study: PMID, DOI, first author, year and title.", papers, list(papers[0]) if papers else ["pmid"])]


def _secrets(config: dict[str, Any]) -> list[str]:
    """Values of the settings that must never be published: keys, tokens and addresses."""
    found = []
    for key, value in (config or {}).items():
        if isinstance(value, dict):
            found += _secrets(value)
        elif isinstance(value, str) and re.search(r"key|token|secret|password|email|mailto", key, re.I):
            found.append(value)
    return found


def _full_texts(store: Path) -> list[str]:
    """The stored text of every paper, so that no stretch of one is published."""
    from living_evidence.tools.file_memory import shared_node
    from living_evidence.tools.pipeline.extract_run import local_fulltext
    studies = [shared_node(path) for path in sorted((store / "studies").glob("*.json"))]
    return [text for s in studies if (text := local_fulltext(store / "fulltext", s.study_id, study=s))]


def _write(folder: Path, model: dict[str, Any], settings: dict[str, Any]) -> dict[str, Any]:
    from living_evidence.tools.dashboard.render import ASSETS, Pages, PublicLinks
    pages, sizes = Pages(model, "public", settings=settings), {}

    def put(name: str, text: str) -> None:
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="")

    put("index.html", pages.index(PublicLinks(0)))
    deep, middle = PublicLinks(2), PublicLinks(1)
    for question in model["questions"]:
        put(f"q/{question['slug']}/index.html", pages.question(question, deep))
    put("about/index.html", pages.about(middle))
    tables = _tables(model)
    for name, _, rows, columns in tables:
        put(f"data/{name}", _csv(rows, columns))
        sizes[name] = len(rows)
    put("data/index.html", pages.data(middle, [{"name": n, "text": t, "rows": len(r)} for n, t, r, _ in tables]))
    nowhere = PublicLinks(0)
    nowhere.root = "/"                       # an unknown address can be at any depth
    put("404.html", pages.missing(nowhere))
    for name in _ASSETS:
        target = folder / "assets" / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((ASSETS / name).read_bytes())
    put("_headers", _HEADERS)
    put(MARK, json.dumps({"made_by": "living-evidence export-site", "version": pages.project["version"],
                          "grouped": model["project"]["grouped"], "questions": len(model["questions"]),
                          "studies": model["counts"]["studies"]}, indent=1) + "\n")
    return sizes


def export_site(store: str | Path, out: str | Path | None = None, *, settings: dict[str, Any] | None = None,
                config: dict[str, Any] | None = None) -> dict[str, Any]:
    """Write the public site of a project and check it. The folder is replaced only when the
    check passes, and only when it is empty or holds an earlier export."""
    from living_evidence.tools.dashboard.model import build_model

    store = Path(store).resolve()
    config = config or {}
    settings = dict(settings if settings is not None else config.get("public_site") or {})
    limit = settings.get("passage_words", PASSAGE_WORDS)
    if not isinstance(limit, int) or isinstance(limit, bool) or limit < 0:
        raise ExportRefused(["public_site.passage_words must be a whole number, 0 or more"])
    report = str(settings.get("report_url") or "").strip()
    if report and not re.match(r"(?:https://|mailto:)\S+$", report):
        raise ExportRefused(["public_site.report_url must start with https:// or mailto:"])
    folder = Path(out).expanduser().resolve() if out else default_folder(store)
    if folder == store or folder in store.parents or store in folder.parents:
        raise ExportRefused([f"{folder} belongs to the project; choose another folder"])
    if folder.exists() and (not folder.is_dir() or (any(folder.iterdir()) and not (folder / MARK).is_file())):
        raise ExportRefused([f"{folder} holds something other than an earlier export; choose an empty or new folder"])
    model = build_model(store)
    if model is None:
        raise ExportRefused(["this project has no questions yet: run Group by question first"])
    if model["project"]["stale"]:
        raise ExportRefused([f"the questions were grouped before the latest changes ({', '.join(model['project']['stale'])}). Run Group by question first"])

    folder.parent.mkdir(parents=True, exist_ok=True)
    made = Path(tempfile.mkdtemp(prefix=f".{folder.name}-", dir=folder.parent))
    made.chmod(0o755)
    try:
        tables = _write(made, public_model(model, passage_words=limit), settings)
        quoted = [e["passage"] for e in model["estimates"].values()] + [
            e["abstract"]["quote"] for e in model["estimates"].values() if e["abstract"]]
        # The address people write to is meant to be seen.
        secrets = [s for s in _secrets(config) if s not in report]
        problems = check(made, passage_words=limit, secrets=secrets, names=[store.name],
                         full_texts=[*quoted, *_full_texts(store)], titles=[s["title"] for s in model["studies"]])
        if problems:
            raise ExportRefused(problems)
        if folder.exists():
            shutil.rmtree(folder)
        made.rename(folder)
    finally:
        shutil.rmtree(made, ignore_errors=True)
    files = [p for p in folder.rglob("*") if p.is_file()]
    return {"path": str(folder), "files": len(files), "bytes": sum(p.stat().st_size for p in files),
            "questions": len(model["questions"]), "studies": model["counts"]["studies"], "tables": tables,
            "passage_words": limit, "report_link": bool(report), "privacy_check": "passed"}
