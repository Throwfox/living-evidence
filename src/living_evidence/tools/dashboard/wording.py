"""The words on the dashboard pages: numbers, titles, names of groups and short excerpts.

Pure functions. What belongs to one topic (its drugs, comparisons and cancers, and what
people call them) is in words/<profile name>.json; a profile without such a file still
works, with its own labels only.
"""
from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any

WORDS = Path(__file__).with_name("words")
KIND_NAMES = {"HR": "hazard ratio", "RR": "risk ratio", "OR": "odds ratio", "IRR": "incidence rate ratio"}
KEY_PARTS = ("population", "index_class", "comparator_class", "outcome", "outcome_type")


def topic_words(profile: dict[str, Any]) -> dict[str, Any]:
    name = str(profile.get("name") or "")
    path = WORDS / f"{name}.json"
    found = json.loads(path.read_text(encoding="utf-8")) if re.fullmatch(r"[\w-]+", name) and path.is_file() else {}
    label = profile.get("index") or "the drug"
    return {"topic": profile.get("title") or name or "this topic", "filler": [], "together": [],
            "index": {"full": label, "one": label, "short": label, "arm": label}, **found}


def number(value: float | None) -> str:
    """A ratio as it is printed on the pages: two decimals, or as many as a small one needs."""
    if value is None:
        return "—"
    if 0 < abs(value) < 0.01:
        return f"{value:.2g}"
    step = "1" if abs(value) >= 100 else "0.1" if abs(value) >= 10 else "0.01"
    # Half goes up, as in the papers: 1.065 is 1.07, though a float holds a little less.
    return str(Decimal(repr(float(value))).quantize(Decimal(step), ROUND_HALF_UP))


def lower(text: str) -> str:
    """The text as it reads inside a sentence: "Liver cancer" becomes "liver cancer", DPP-4 stays."""
    return text[0].lower() + text[1:] if re.match(r"[A-Z](?:[a-z]|-[a-z])", text or "") and not text.startswith("Hodgkin") else text


def upper(text: str) -> str:
    return text[:1].upper() + text[1:]


def slugify(text: str) -> str:
    plain = unicodedata.normalize("NFKD", text.replace("+", " and ")).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", plain.lower().replace("'", "")).strip("-")


def question_hash(key: dict[str, str]) -> str:
    """What identifies a question's page: its key and nothing else, so that the address stays
    the same however many studies are added and however the page is worded."""
    return hashlib.sha1("|".join(key[part] for part in KEY_PARTS).encode("utf-8")).hexdigest()[:8]


def question_slug(key: dict[str, str], words: str) -> str:
    """Readable words, then the hash that names the page."""
    readable = slugify(words)
    if len(readable) > 72:
        readable = readable[:72].rsplit("-", 1)[0]
    return f"{readable}-{question_hash(key)}"


def slug_hash(slug: str) -> str | None:
    found = re.search(r"(?:^|-)([0-9a-f]{8})$", slug or "")
    return found.group(1) if found else None


# ---- excerpts from a paper ------------------------------------------------------------------

def plain_passage(text: str | None) -> str:
    """A quote as running text: a table row loses its rules, a heading its marks."""
    text = re.sub(r"\*\*|__|<br\s*/?>", " ", text or "")
    text = re.sub(r"^\s*#+\s*", "", text)
    text = re.sub(r"\s*\|\s*(?:\|\s*)*", " | ", text).strip(" |") if "|" in text else text
    return re.sub(r"\s+", " ", text).strip()


def says_number(text: str, value: float | None) -> bool:
    """Whether the text prints this number, to the precision the text uses."""
    return value is not None and any(abs(float(token) - value) < 0.005 for token in
                                     re.findall(r"\d+(?:\.\d+)?", text.replace("·", ".").replace(",", " ")))


def excerpt(text: str, limit: int, value: float | None = None) -> str:
    """At most `limit` words of the text, around the number when it is in there."""
    words = text.split()
    if limit <= 0:
        return ""
    if len(words) <= limit:
        return text
    at = next((i for i, word in enumerate(words) if says_number(word, value)), 0) if value is not None else 0
    start = max(0, min(at - limit * 2 // 3, len(words) - limit))
    piece = words[start:start + limit]
    return ("…" if start else "") + " ".join(piece).strip(" |") + ("…" if start + limit < len(words) else "")


# ---- names of analyses ----------------------------------------------------------------------

_LENGTH = (r"(?:≥|≤|>|<|at least|more than|less than|up to|fewer than)?\s*\d+(?:\.\d+)?"
           r"(?:\s*(?:to|-|–)\s*[<≤]?\s*\d+(?:\.\d+)?)?\s*(?:days?|weeks?|months?|years?)")
_USED_FOR = re.compile(rf"(?:duration|exposure|use|used|cumulative|time-on-drug)\b[^,;]{{0,40}}?({_LENGTH})", re.I)
_USED_FOR_AFTER = re.compile(rf"({_LENGTH})\s*(?:cumulative\s*)?(?:duration|of use|of exposure|of treatment)", re.I)
_NOT_ABOUT_USE = re.compile(r"\b(?:lag|age|aged|follow|history|previous|before|after|within|since)\b", re.I)

_METHOD = re.compile(
    r"^(?:primary|secondary|main|exploratory|sub-?group|stratified|sensitivity)?\s*(?:itt|intention[- ]to[- ]treat|"
    r"(?:1:\d+\s*)?propensity[- ]?(?:score)?[- ]?(?:matched|weighted|matching)?|iptw?[- ]?(?:weighted)?|weighted|matched|"
    r"new[- ]users?|new-user active comparator cohort|post-|time-dependent analysis.*|analysis|cohort|population|pairs|all eligible participants)?"
    r"(?:\s*\(1:\d+[^)]*\))?\s*(?:cohorts?|population|pairs|patients|matched|analysis)?\s*(?:(?:of|with)\b|:)?\s*", re.I)


def length_of_use(*texts: str | None) -> str | None:
    """The length of use an estimate is limited to ("≥12 months"), when a text names one."""
    for text in texts:
        for pattern in (_USED_FOR, _USED_FOR_AFTER):
            found = pattern.search(text or "")
            if found and not _NOT_ABOUT_USE.search(found.group(0)):
                return re.sub(r"\s+", " ", re.sub(r"^(≥|≤|>|<)\s+", r"\1", found.group(1).strip()))
        if re.search(r"duration|cumulative|time-on-drug|phase", text or "", re.I):
            found = re.search(rf"(?:≥|≤|>|<)\s*\d[^,;)]*?(?:days?|weeks?|months?|years?)", text)
            if found:
                return found.group(0).strip()
    return None


def group_name(analysis: str | None, population: str | None, fallback: str | None) -> str:
    """Which part of the population an estimate is for, without the words about its method."""
    analysis, population = (analysis or "").strip(), (population or "").strip()
    bare = re.sub(r"\s*\((?:n\s*=|1:\d|N=)[^)]*\)", "", population, flags=re.I).strip()
    if re.fullmatch(r"yes|no", bare, re.I) and analysis:
        about = re.sub(r"^sub-?group analysis\s*(?:by|of|-|–|:)?\s*", "", analysis, flags=re.I)
        return f"{lower(about)}: {bare.lower()}"
    kept = []
    for part in re.split(r"[,;]\s+", bare):
        left = _METHOD.sub("", part.strip(), count=1).strip()
        if left:
            kept.append(left)
    name = ", ".join(kept)
    name = re.sub(r"^(?:patients|participants|people|individuals|women and men)\s+with\s+|^with\s+|^sub-?group\s+(?:of|with|using)\s+", "",
                  name, flags=re.I)
    name = re.sub(r"\s+sub-?group$", "", name, flags=re.I)
    name = re.sub(r"^(?:patients|participants|people)\s+(?=without\b)", "", name, flags=re.I).strip(" .-–")
    if len(name) < 3:
        name = re.sub(r"^(?:sub-?group analysis|stratified)\s*(?:by|of|-|–|:)?\s*", "", analysis.replace("_", " "), flags=re.I)
    name = name if len(name) >= 3 else (fallback or "part of the population")
    return lower(name[:79].rsplit(" ", 1)[0] + "…" if len(name) > 80 else name)
