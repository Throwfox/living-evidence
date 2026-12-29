"""The numeric results a title and abstract print, read by rule.

A result is a ratio or a difference between groups, with or without its interval.
One group's own rate or percentage is told apart ("one_group"): Extract does not
store those, so none can be missing. Numbers are kept as printed, because two of
them are compared at the decimals the abstract gives. Calls no model.
"""
from __future__ import annotations

import re
from typing import Any

_RATIO = (r"(?:(?i:(?:hazards?|odds|risks?|rate|incidence|reporting|proportional|mortality|likelihood)[\s-]+ratios?"
          r"|relative[\s-]+(?:risks?|hazards?|odds))|\b(?:a|c|s|sd|w|m|p|u|i|cs|adj\.?\s?)?-?"
          r"(?:HR|OR|RR|IRR|ROR|SHR|PRR|SIR|SMR|TR)s?\b)")
_DIFFERENCE = r"(?:(?i:\bdifferences?\b|\bbeta\b)|β|\b(?:RD|ARD|MD|WMD|SMD)\b)"
_ONE_GROUP = r"(?i:incidence|prevalence|proportion|percentage|\brates?\b|cumulative|survival|\bmeans?\b|\bmedian)"
_NAME = (r"(?:9[059](?:\.\d)?\s*%?\s*)?(?:C\.?I\.?|CrI|UI|(?i:(?:confidence|compatibility|credible|uncertainty)"
         r"\s+(?:intervals?|limits?)))s?(?![A-Za-z])(?:\s*[(\[]\s*(?:CI|CrI|UI)s?\s*[)\]])?")
_NUMBER = r"[-−–]?(?:\d+(?:[.·]\d+)?|[.·]\d+)"
_VALUE = rf"(?<![\w.·])(?P<value>{_NUMBER})"
_BOUNDS = (rf"(?P<low>{_NUMBER})\s*%?\s*(?:-|–|—|−|‐|‑|to|,|;|and)\s*(?P<high>{_NUMBER})(?![\d]|[.·]\d)")
_PUNCTUATION = r"[\s\[\](){};:,=]*"
_PER = r"per\s+\d[\d,\s]*\s*[A-Za-z][\w-]*(?:[\s-]years?)?"
_P_VALUE = r"(?:[,;]\s*[Pp]\s*(?:-?value)?\s*[<=>≤]\s*0?[.·]\d+)?"
# "0.74 (95% CI, 0.63-0.87)": the interval is named, so a unit or a few words may stand between.
_NAMED = re.compile(_VALUE + rf"(?P<unit>\s*%|\s+{_PER}|\s+[A-Za-z][A-Za-z /-]{{0,24}})?" + _P_VALUE + _PUNCTUATION
                    + _NAME + _PUNCTUATION + r"(?:of|from|was|were|is|ranged from)?" + _PUNCTUATION + _BOUNDS)
# "0.95 [0.85-1.06]" and "(0.81, 0.70-0.94)": only after a ratio has been named.
_BARE = re.compile(_VALUE + r"\s*[\[\](){},;:]+\s*" + _BOUNDS)
_ALONE = re.compile(_RATIO + r"(?P<gap>[^0-9.·;]{0,30})(?P<value>\d*[.·]\d+)(?!\s*%)(?!\d)")
_NEXT = re.compile(r"\s*(?:,|and|to|-|–|—)(?:\s*and)?\s*(?P<value>\d*[.·]\d+)(?!\s*%)(?!\d)")
_OWN = re.compile(rf"{_VALUE}\s*(?:%|{_PER})")
_AFTER_UNIT = re.compile(rf"[\s)\]]*(?:%|{_PER})")
_AFTER_TIME = re.compile(r"[\s)\]]*(?:years?|months?|weeks?|days?|kg|mg)\b", re.I)
_SPLIT = re.compile(r"(?<=[.!?])(?<!vs\.)(?<!e\.g\.)(?<!i\.e\.)(?<!approx\.)\s+(?=[A-Z(\[])")

_SAYS_A_RESULT = re.compile(
    r"\b(?:associated with|no (?:\w+ ){0,3}(?:association|difference|increase|change|risk)|"
    r"(?:increas|reduc|decreas|elevat)\w* (?:\w+ ){0,3}(?:risks?|incidence|rates?|mortality|odds)|"
    r"(?:lower|higher|similar|comparable|greater) (?:\w+ ){0,3}(?:risks?|incidence|rates?|mortality|odds)|"
    r"did not (?:increase|reduce|decrease|differ|affect))\b", re.I)
_NO_RESULT = re.compile(
    r"\b(?:aim(?:ed|s)?|objectives?|whether|hypothes\w+|unclear|unknown|controversial|debated|limited evidence|"
    r"concerns?|previous(?:ly)?|prior|further|future|warrant\w*|needed|should|"
    r"to (?:evaluate|assess|investigate|examine|determine|compare|explore|estimate)|"
    r"we (?:evaluated|assessed|investigated|examined|compared))\b", re.I)


def _printed(number: str) -> str:
    """A number as the paper prints it, in one notation: "0·74", ".74" and "−1.2"."""
    text = re.sub(r"^[−–]", "-", number).replace("·", ".")
    return re.sub(r"^(-?)\.", r"\g<1>0.", text)


def _decimals(number: str) -> int:
    return len(number.partition(".")[2])


def same_number(printed: str | None, value: float | None, *, percent: bool = False) -> bool:
    """Whether a stored value is the printed one, at the decimals printed. A percentage may
    be stored as a proportion: 0.2% as 0.002."""
    if printed is None or value is None:
        return False
    close = 0.5 * 10 ** -_decimals(printed) + 1e-9
    return any(abs(v - float(printed)) <= close for v in ([value, value * 100] if percent else [value]))


_MEASURES = (                                    # the first that fits, so the longer names come first
    ("SHR", r"(?i:sub-?distribution hazards?[\s-]+ratios?)|\b(?:a?s|sd)HRs?\b|\bSHRs?\b"),
    ("IRR", r"(?i:(?:incidence )?rate[\s-]+ratios?)|\ba?IRRs?\b"),
    ("HR", r"(?i:hazards?[\s-]+ratios?)|\b[a-z]{0,3}HRs?\b"),
    ("ROR", r"(?i:reporting odds[\s-]+ratios?)|\bRORs?\b"),
    ("OR", r"(?i:odds[\s-]+ratios?|relative odds)|\b[a-z]{0,3}ORs?\b"),
    ("RR", r"(?i:risks?[\s-]+ratios?|relative[\s-]+risks?)|\b[a-z]{0,3}RRs?\b"),
    ("Risk difference", r"(?i:risk[\s-]+differences?)|\bA?RDs?\b"),
    ("Mean difference", r"(?i:mean[\s-]+differences?)|\b[WS]?MDs?\b"))


def _measure(lead: str) -> str | None:
    """The measure named last before a number, by the name Extract would store."""
    named = [(m.end(), -order, name) for order, (name, pattern) in enumerate(_MEASURES)
             for m in re.finditer(pattern, lead)]
    return max(named)[2] if named else None


def sentences(text: str | None) -> list[str]:
    return [part.strip() for part in _SPLIT.split(text or "") if part.strip()]


def _kind(sentence: str, before: str, at: int, unit: str, after: str) -> str:
    """What a number with a named interval is, from the words around it."""
    lead = sentence[:at]
    if re.search(_DIFFERENCE, lead[-80:]) and not re.search(_RATIO, lead[-25:]):
        return "difference"
    if re.search(_RATIO, lead[-40:]):
        return "ratio"
    if re.match(r"\s*(?:%|per\b)", unit) or _AFTER_UNIT.match(after):
        return "one_group"
    if re.search(_RATIO, (before + lead)[-220:]):
        return "ratio"
    return "one_group" if re.search(_ONE_GROUP, lead) else "other"


def _in_sentence(sentence: str, before: str) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    used: list[tuple[int, int]] = []

    def free(at: int) -> bool:
        return not any(start <= at < end for start, end in used)

    def add(kind: str, value: str, low: str | None, high: str | None, span: tuple[int, int]) -> None:
        own = kind == "one_group"
        found.append({"kind": kind, "measure": None if own else _measure((before + sentence[:span[0]])[-220:]),
                      "value": value, "low": low, "high": high,
                      "percent": kind != "ratio" and "%" in re.sub(_NAME, "", sentence[span[0]:span[1] + 2]), "at": span[0]})
        used.append(span)

    for match in _NAMED.finditer(sentence):
        value, low, high = (_printed(match[name]) for name in ("value", "low", "high"))
        if float(low) <= float(value) <= float(high) and float(low) < float(high):
            add(_kind(sentence, before, match.start("value"), match["unit"] or "", sentence[match.end():]),
                value, low, high, match.span())
    for match in _BARE.finditer(sentence):
        value, low, high = (_printed(match[name]) for name in ("value", "low", "high"))
        if (free(match.start("value")) and all(map(_decimals, (value, low, high)))
                and float(low) <= float(value) <= float(high) and float(low) < float(high)
                and re.search(_RATIO, (before + sentence[:match.start()])[-220:])
                and not _AFTER_TIME.match(sentence[match.end():])):
            add("ratio", value, low, high, match.span())
    for match in _ALONE.finditer(sentence):
        if re.search(r"\b[Pp]\s*(?:-?values?)?\s*[<=>≤]|" + _NAME, match["gap"]):
            continue
        while match is not None:
            if free(match.start("value")):
                add("ratio", _printed(match["value"]), None, None, match.span("value"))
            match = _NEXT.match(sentence, match.end())
    for match in _OWN.finditer(sentence):
        value = _printed(match["value"])
        if (free(match.start("value")) and not re.match(r"\s*" + _NAME, sentence[match.end():])
                and not re.search(r"I\s?[2²]\s*[=:of ]*$|[Hh]eterogeneity\W*$", sentence[:match.start()])):
            add("one_group", value, None, None, match.span())
    return sorted(found, key=lambda item: item["at"])


def read_numbers(title: str | None, abstract: str | None) -> list[dict[str, Any]]:
    """Every numeric result of the title and abstract once, in order: its `kind` ("ratio",
    "difference", "other" or "one_group"), `measure`, `value`, `low` and `high` as printed,
    whether it is a percentage, the sentence it stands in (`text`) and `where` that is."""
    read, before = [], ""
    for where, sentence in [("title", (title or "").strip()), *(("abstract", s) for s in sentences(abstract))]:
        read += [{**item, "text": sentence, "where": where} for item in _in_sentence(sentence, before)]
        before = (before + sentence + " ")[-220:]
    with_interval = {item["value"] for item in read if item["low"] is not None}
    kept, seen = [], set()
    for item in read:
        key = (item["kind"], item["value"], item["low"], item["high"])
        # A number given again without its interval is the same result.
        if key in seen or (item["kind"] == "ratio" and item["low"] is None and item["value"] in with_interval):
            continue
        seen.add(key)
        kept.append({"n": len(kept) + 1, **{k: v for k, v in item.items() if k != "at"}})
    return kept


def words_only(abstract: str | None) -> int:
    """How many sentences of the abstract state a result without printing a number for it.
    Counted by their wording, so it is a rough count."""
    return sum(bool(_SAYS_A_RESULT.search(sentence)) and not _NO_RESULT.search(sentence)
               and not re.search(r"\d[.·]\d|\d\s*%", sentence) for sentence in sentences(abstract))
