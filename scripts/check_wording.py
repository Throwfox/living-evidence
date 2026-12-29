#!/usr/bin/env python3
"""Flags wording that reads as written by a machine in the texts people read: the dashboard,
the public site, the tours, the app's pages and the README's introduction.

    python scripts/check_wording.py            # every place, one line each; exit code 1 if any
    python scripts/check_wording.py FILE...    # only these files

It looks for stock words (delve, seamless, ...), "not only ... but also", dashes that join
clauses, and stock openers and closers. Terms that are right in this project are listed with
their reason in scripts/wording_allowed.json. tests/test_wording.py runs it, so CI fails on a
new one.
"""
from __future__ import annotations

import ast
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator

ROOT = Path(__file__).resolve().parents[1]
ALLOWED = Path(__file__).with_name("wording_allowed.json")
# Where the texts are. Everything else in the repository is code, data or notes for developers.
READ = (
    "src/living_evidence/tools/dashboard/site/templates/*.html",
    "src/living_evidence/tools/dashboard/site/assets/*.js",
    "src/living_evidence/tools/dashboard/site/tour.json",
    "src/living_evidence/tools/dashboard/words/*.json",
    "src/living_evidence/tools/dashboard/*.py",
    "src/living_evidence/tools/dashboard/template.html",
    "src/living_evidence/tools/review/template.html",
    "src/living_evidence/tools/claims/added.py",
    "src/living_evidence/tools/fidelity/results.py",
    "src/living_evidence/tools/step_names.py",
    "src/living_evidence/tools/step_summary.py",
    "src/living_evidence/webapp/**/*.py",
    "src/living_evidence/webapp/templates/**/*.html",
    "README.md",
    "docs/demo-server.md",
    "docs/public-site.md",
)
NOT_READ = {"src/living_evidence/webapp/drafting.py"}        # instructions to a model, not to a person
README_ENDS = "## Setup"                       # what follows is reference for people installing it

WORDS = (
    r"delv(?:e|es|ed|ing)", r"seamless(?:ly)?", r"robust(?:ly|ness)?", r"leverag(?:e|es|ed|ing)", r"comprehensive(?:ly)?",
    r"crucial(?:ly)?", r"pivotal", r"landscapes?", r"tapestr(?:y|ies)", r"underscor(?:e|es|ed|ing)", r"showcas(?:e|es|ed|ing)",
    r"streamlin(?:e|es|ed|ing)", r"empower(?:s|ed|ing|ment)?", r"cutting[- ]edge", r"state[- ]of[- ]the[- ]art", r"ground-?breaking",
    r"game[- ]chang(?:er|ers|ing)", r"world[- ]class", r"best[- ]in[- ]class", r"next[- ]gen(?:eration)?", r"revolutioni[sz](?:e|es|ed|ing)",
    r"transformative", r"holistic(?:ally)?", r"synerg(?:y|ies|istic)", r"unleash(?:es|ed|ing)?", r"unlock(?:s|ed|ing)? (?:the|new|your|insights?)",
    r"elevat(?:e|es|ing) your", r"harness(?:es|ed|ing)?", r"foster(?:s|ed|ing)?", r"facilitat(?:e|es|ed|ing)", r"utili[sz](?:e|es|ed|ing)",
    r"myriad", r"plethora", r"intricat(?:e|ely|ies)", r"nuanced", r"meticulous(?:ly)?", r"testament to", r"realm", r"embark(?:s|ed|ing)?",
    r"multifaceted", r"vibrant", r"boasts?", r"effortless(?:ly)?", r"powerful", r"enduring", r"furthermore", r"moreover", r"additionally",
    r"ever[- ](?:evolving|changing)", r"deep dives?", r"rich insights?", r"actionable insights?", r"front door", r"paradigm(?: shift)?s?",
)
STAGED = (
    r"it(?:'|’)?s (?:important|worth) (?:to note|noting|to mention|mentioning)", r"it is (?:important|worth) (?:to note|noting|to mention|mentioning)",
    r"let(?:'|’)?s (?:dive|explore|take a look|get started)", r"dive (?:in|into|deeper)", r"in today(?:'|’)?s (?:world|fast|digital)",
    r"in the (?:world|realm) of", r"when it comes to", r"here(?:'|’)?s (?:the thing|what you need to know|why)", r"at its core",
    r"what really matters", r"look no further", r"whether you(?:'|’)?re", r"in (?:conclusion|summary),", r"to sum up,", r"at the end of the day",
    r"(?:^|(?<=[.!?] ))(?:overall|ultimately|importantly|notably),", r"i hope this helps", r"(?:please )?(?:don(?:'|’)?t|do not) hesitate to",
    r"feel free to", r"let me know if", r"happy (?:reading|exploring)", r"the possibilities are endless", r"great question",
)
RULES = (
    ("stock word", re.compile(rf"\b(?:{'|'.join(WORDS)})\b", re.I)),
    ("stock phrase", re.compile("|".join(STAGED), re.I)),
    ("not only ... but also", re.compile(r"\bnot (?:only|just|merely|simply)\b[^.;:!?]{1,120}\bbut\b", re.I)),
)
OUT, FILLED = "\x00", "\x01"                    # not text; something the page fills in


@dataclass(frozen=True)
class Hit:
    file: str
    line: int
    rule: str
    text: str

    def __str__(self) -> str:
        return f"{self.file}:{self.line}: {self.rule}: {self.text}"


# ---- the texts of each kind of file, as (line, text) ----------------------------------------

def _hide(text: str, with_: str) -> str:
    return re.sub(r"[^\n]", with_, text)


_LITERAL = re.compile(r""""(?:[^"\\\n]|\\.)*"|'(?:[^'\\\n]|\\.)*'""")
_SCRIPT = re.compile(r"""//[^\n]*|/\*.*?\*/|(?<=[(,=:\[!&|?{};\s])/(?![/*\s])(?:[^/\\\n\[]|\\.|\[(?:[^\]\\\n]|\\.)*\])+/[a-z]*|"""
                     r"""`(?:[^`\\]|\\.)*`|"(?:[^"\\\n]|\\.)*"|'(?:[^'\\\n]|\\.)*'""", re.S)
_SHOWN = re.compile(r"""\b(?:title|alt|placeholder|aria-label|content|data-title)=(?:"([^"]*)"|'([^']*)')""")


def _line(text: str, at: int) -> int:
    return text.count("\n", 0, at) + 1


def _script(source: str, first: int = 1) -> Iterator[tuple[int, str]]:
    for found in _SCRIPT.finditer(source):
        if found.group(0)[0] in "\"'`":
            line, text = first + _line(source, found.start()) - 1, re.sub(r"\$\{[^}]*\}", FILLED, found.group(0)[1:-1])
            text = re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m.group(1), 16)), text)
            if re.search(r"</?\w+[^>]*>", text):                              # a piece of a page
                yield from ((line + at - 1, said) for at, said in _html(text))
            else:
                yield line, text


def _html(source: str) -> Iterator[tuple[int, str]]:
    def drop(pattern: str, text: str) -> str:
        return re.sub(pattern, lambda m: _hide(m.group(0), OUT), text, flags=re.S | re.I)

    text = drop(r"\{#.*?#\}|<!--.*?-->|<style\b.*?</style>", source)
    for found in re.finditer(r"<script\b([^>]*)>(.*?)</script>", text, re.S | re.I):
        if "json" not in found.group(1):
            yield from _script(found.group(2), _line(text, found.start(2)))
    text = drop(r"<script\b.*?</script>", text)
    for found in re.finditer(r"\{\{.*?\}\}|\{%.*?%\}", text, re.S):          # texts given to a macro
        for said in _LITERAL.finditer(found.group(0)):
            yield _line(text, found.start() + said.start()), said.group(0)[1:-1]
    text = re.sub(r"\{\{.*?\}\}", lambda m: _hide(m.group(0), FILLED), text, flags=re.S)
    text = drop(r"\{%.*?%\}", text)
    for found in re.finditer(r"<[a-zA-Z/!][^<>]*>", text):
        for shown in _SHOWN.finditer(found.group(0)):
            yield _line(text, found.start() + shown.start()), shown.group(1) or shown.group(2) or ""
    text = drop(r"<[a-zA-Z/!][^<>]*>", text)
    for found in re.finditer(rf"[^{OUT}]+", text):
        said = found.group(0)
        if said.strip():
            yield _line(text, found.start() + len(said) - len(said.lstrip())), said.strip()


def _python(source: str) -> Iterator[tuple[int, str]]:
    tree = ast.parse(source)
    notes = {id(n.body[0].value) for n in ast.walk(tree) if isinstance(n, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
             and n.body and isinstance(n.body[0], ast.Expr) and isinstance(n.body[0].value, ast.Constant)}
    inside = {id(part) for n in ast.walk(tree) if isinstance(n, ast.JoinedStr) for part in n.values}
    for node in ast.walk(tree):
        if isinstance(node, ast.JoinedStr):
            text = "".join(p.value if isinstance(p, ast.Constant) else FILLED for p in node.values)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in notes | inside:
            text = node.value
        else:
            continue
        if "<" in text and re.search(r"</?\w+[^>]*>", text):                 # a piece of a page
            yield from ((node.lineno + line - 1, said) for line, said in _html(text))
        elif " " in text or "—" in text:
            yield node.lineno, text


def _json(source: str) -> Iterator[tuple[int, str]]:
    key = ""
    for found in re.finditer(r'"((?:[^"\\]|\\.)*)"(\s*:)?', source):
        if found.group(2):
            key = found.group(1)
        elif not key.startswith("_"):
            yield _line(source, found.start()), json.loads(f'"{found.group(1)}"')


def _markdown(source: str) -> Iterator[tuple[int, str]]:
    text = re.sub(r"^```.*?^```[^\n]*$", lambda m: _hide(m.group(0), OUT), source, flags=re.S | re.M)
    text = re.sub(r"`[^`\n]*`", lambda m: _hide(m.group(0), FILLED), text)
    text = re.sub(r"\]\([^)]*\)|<[^<>]*>", lambda m: _hide(m.group(0), OUT), text)
    for found in re.finditer(rf"(?:[^{OUT}|\n]+\n?)+", text):
        if found.group(0).strip():
            yield _line(text, found.start()), found.group(0)


def texts(path: Path) -> Iterator[tuple[int, str]]:
    source = path.read_text(encoding="utf-8")
    if path.name == "README.md" and README_ENDS in source:
        source = source[:source.index(README_ENDS)]
    kind = {".html": _html, ".js": _script, ".py": _python, ".json": _json, ".md": _markdown}[path.suffix]
    return kind(source)


# ---- the check ------------------------------------------------------------------------------

def allowed() -> dict[str, str]:
    """Terms that are right here, each with its reason."""
    return json.loads(ALLOWED.read_text(encoding="utf-8"))["terms"]


def _joins(text: str) -> list[re.Match]:
    """The dashes that join parts of a text. One alone stands for an empty value."""
    return [] if re.fullmatch(rf"\s*(?:—|&mdash;){FILLED}*\s*", text) else list(re.finditer(r"—|&mdash;|&#8212;|(?<=[\w)\x01] )--(?= \w)", text))


def problems(line: int, text: str, terms: dict[str, str] | None = None, used: set[str] | None = None) -> list[tuple[int, str, str]]:
    plain = re.sub(r"[ \t]+", " ", text)
    for term in terms or {}:
        if re.search(re.escape(term), plain, re.I):
            if used is not None:
                used.add(term)
            plain = re.sub(re.escape(term), lambda m: "x" * len(m.group(0)), plain, flags=re.I)

    def around(at: int, end: int) -> tuple[int, str]:
        said = " ".join(plain[max(0, at - 40):end + 40].replace(FILLED, "…").split())
        return line + plain.count("\n", 0, at), re.sub(r"…+", "…", said)

    found = [(*around(m.start(), m.end()), name) for name, rule in RULES for m in rule.finditer(plain)]
    found += [(*around(dash.start(), dash.end()), "dash that joins clauses") for dash in _joins(plain)]
    return [(at, name, said) for at, said, name in found]


def places() -> list[Path]:
    return sorted({p for pattern in READ for p in ROOT.glob(pattern) if p.relative_to(ROOT).as_posix() not in NOT_READ})


def check(files: list[Path] | None = None, *, used: set[str] | None = None) -> list[Hit]:
    files, terms, hits = files or places(), allowed(), []
    for path in files:
        name = path.resolve().relative_to(ROOT).as_posix() if ROOT in path.resolve().parents else str(path)
        hits += [Hit(name, at, rule, said) for line, text in texts(path) for at, rule, said in problems(line, text, terms, used)]
    return sorted(set(hits), key=lambda h: (h.file, h.line, h.rule, h.text))


def main(argv: list[str]) -> int:
    hits = check([Path(a) for a in argv] or None)
    print(*hits, sep="\n") if hits else None
    files = len(argv) or len(places())
    print(f"{len(hits)} place{'' if len(hits) == 1 else 's'} to reword in {files} files." if hits else f"Nothing to reword in {files} files.")
    return 1 if hits else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
