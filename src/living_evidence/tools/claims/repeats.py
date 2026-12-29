"""The same estimate recorded more than once in one study.

A paper prints one estimate in its abstract, its results, a table and a figure, and
each is extracted. Two findings of a study are

- a *repeat* when comparison, population, outcome, measure, value, interval, time
  window and analysis are the same in other words;
- *rounded* when they differ only in the number of decimals printed;
- *no_interval* when they are the same but only one gives the interval, which is kept;
- a *conflict* when everything but one bound of the interval is the same;
- *possible* when the numbers match but the descriptions leave a doubt. These are
  listed and never set aside.

The wording almost always differs, so descriptions are compared by what limits them:
drugs, "without insulin", age, sex, BMI, a subgroup or sensitivity analysis. A limit
that stands on one side only is a doubt, not a match. Calls no model.
"""
from __future__ import annotations

import math
import re
from collections import defaultdict
from dataclasses import dataclass
from typing import Any, Iterable

from living_evidence.tools.synthesis.measures import (
    is_subdistribution, is_unadjusted, measure_family)

SAME, UNSURE, DIFFERENT = 0, 1, 2
IMAGE_SECTION = "read from images"

_CLASSES = {
    "glp1": r"glp[\s-]*1[\s-]*(?:r[\s-]*as?|receptor[\s-]*(?:agonists?|analog(?:ue)?s?)|agonists?|"
            r"analog(?:ue)?s?|based\s+\w+)?|glucagon[\s-]*like[\s-]*peptide[\s-]*1"
            r"(?:[\s-]*(?:receptor)?[\s-]*(?:agonists?|analog(?:ue)?s?))?",
    "sglt2": r"sglt[\s-]*2?[\s-]*(?:i\b|inhibitors?)|sodium[\s-]*glucose[\s-]*(?:co[\s-]*transporter|"
             r"transport(?:er)?)[\s-]*(?:protein[\s-]*)?2?[\s-]*(?:inhibitors?)?",
    "dpp4": r"dpp[\s-]*(?:4|iv)[\s-]*(?:i\b|inhibitors?)?|dipeptidyl[\s-]*peptidase[\s-]*(?:4|iv)?"
            r"[\s-]*(?:inhibitors?)?",
    "su": r"sulf?phonylureas?|sulfonylureas?|\bsus?\b", "tzd": r"thiazolidinediones?|\btzds?\b",
    "insulin": r"(?:long[\s-]*acting |basal )?insulins?\b|\blais?\b", "metformin": r"metformin",
    "agi": r"(?:alpha|α)[\s-]*glucosidase(?: inhibitors?)?", "glinide": r"meglitinides?|\bglinides?\b",
    "surgery": r"(?:metabolic|bariatric)(?: and bariatric| bariatric)? surgery|sleeve gastrectomy|"
               r"gastric bypass|\bmbs\b",
}
_DRUGS = {
    "glp1": "semaglutide liraglutide dulaglutide exenatide lixisenatide albiglutide tirzepatide "
            "loxenatide pramlintide",
    "sglt2": "canagliflozin dapagliflozin empagliflozin ertugliflozin henagliflozin",
    "dpp4": "sitagliptin saxagliptin linagliptin alogliptin vildagliptin",
    "su": "glyburide glipizide glimepiride gliclazide glibenclamide tolbutamide gliquidone",
    "tzd": "pioglitazone rosiglitazone",
}
_DRUG_CLASS = {drug: cls for cls, names in _DRUGS.items() for drug in names.split()}
# Limits on who or what is meant. Words of one line exclude each other.
_LIMITS = {
    "sex": {"f": r"\bwom[ae]n\b|\bfemales?\b|postmenopausal", "m": r"\bm[ae]n\b|\bmales?\b"},
    "race": {"white": r"\bwhites?\b|caucasian", "black": r"\bblacks?\b|african american",
             "asian": r"\basians?\b", "nonhisp": r"(?:not|non)[\s-]*hispanic",
             "hisp": r"(?<!not )(?<!non-)(?<!non )hispanic"},
    "diabetes": {"t1": r"type 1 diabetes|\bt1dm?\b", "none": r"without (?:type 2 )?diabetes|non-?diabetic"},
    "weight": {"obese": r"obes(?:e|ity)(?![\s-]*(?:related|associated))", "over": r"overweight"},
    "liver": {"masld": r"masld|nafld|steato\w+", "mash": r"\bmash\b|\bnash\b", "cirrhosis": r"cirrho\w+",
              "fibrosis": r"fibrosis", "hepatitis": r"hepatitis"},
    "habits": {"alcohol": r"alcohol", "smoke": r"smok\w+|tobacco"},
    "amount": {"high": r"\bhigh(?:est|er)?\b", "low": r"\blow(?:est|er)?\b", "long": r"long[\s-]*term|prolonged",
               "short": r"short[\s-]*term", "cumulative": r"cumulative", "current": r"\bcurrent\b",
               "past": r"\b(?:past|former|discontinu\w+)\b", "ever": r"\bever\b(?!.*never)",
               "continuous": r"continuous|persistent"},
    "combined": {"mono": r"monotherapy|\balone\b|\bonly\b", "plus": r"combin\w+|\bplus\b|\bdual\b|add-on"},
    "stage": {"early": r"\bearly\b", "late": r"\b(?:late|advanced|metastatic)\b", "resected": r"resect\w+"},
    "family": {"family": r"family history of \w+ cancer"},
}
_CONDITIONS = {
    "kidney": r"kidney disease|\bckd\b|egfr|renal (?:disease|failure|impairment)", "heart": r"heart failure",
    "vascular": r"cardiovascular|coronary|ischa?emic|myocardial|atheroscl\w+", "pressure": r"hypertension",
    "lipids": r"(?:hyper|dys)lipid\w+", "hba1c": r"hba1c|glyc(?:a?emic|ated)", "hiv": r"\bhiv\b",
    "pancreas": r"pancreatitis", "sleep": r"sleep apn\w+", "mental": r"mental illness|depression",
}
# Axes of _LIMITS that describe who takes a drug, not how it is taken.
_ABOUT_PEOPLE = ("sex", "race", "diabetes", "weight", "liver", "habits", "stage", "family")
_ANALYSIS = {
    "role": {"sensitivity": r"sensitivity|excluding|exclusion of|\blag\w*|restricted|negative control|e-value",
             "subgroup": r"sub-?group|stratif\w+|subphenotype|interaction"},
    "adjustment": {"crude": r"unadjusted|crude|univaria\w+|before matching|\buor\b|\buhr\b"},
    "principle": {"pp": r"per[\s-]*protocol|as[\s-]*treated|on[\s-]*treatment",
                  "itt": r"intention[\s-]*to[\s-]*treat|\bm?itt\b"},
    "covariates": {"added": r"adjusted for|adjusting for|additional\w* adjust\w+"},
    "method": {"iptw": r"\biptw\b|inverse probability|overlap weight\w*", "competing": r"competing|fine[\s-]*gray"},
}
# Who could enter the study at all: no earlier cancer or diagnosis. Not a subgroup.
_ELIGIBILITY = re.compile(
    r"(?:without|with no|no|excluding|who had no|free of|never|not? having)\b[^,;()]*?"
    r"(?:prior|previous|history|cancers?|malignanc\w+|neoplasm\w*|tumou?rs?|carcinoma|oacs?)\b[^,;()]*",
    re.IGNORECASE)
_NEGATED = r"(?:without|not(?: \w+){0,2}|\bno\b|\bnon-?|never|but not|except)(?:[\s-]+(?!and\b|or\b)[\w-]+){0,2}[\s-]*$"
_GENERIC_OUTCOME = set("""a an the of in to for and or with any all new newly incident incidence incidences risk
risks development diagnosis diagnosed diagnoses occurrence onset first event events rate rates outcome
primary secondary composite overall total malignant cancer cancers disease diseases during after at follow up
followup over time from by using identified icd codes code related associated s related subtype histological type gland site patients adults""".split())


def _text(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "").replace("–", "-").replace("‐", "-").replace("‑", "-")).lower()


def _arm(label: str) -> tuple[frozenset, frozenset, frozenset]:
    """Drug classes an arm takes, classes it does without, and single drugs named."""
    text, takes, without = _text(label), set(), set()
    for name, pattern in _CLASSES.items():
        for match in re.finditer(pattern, text):
            if match.group().strip():
                (without if re.search(_NEGATED, text[:match.start()]) else takes).add(name)
    drugs = {drug for drug in _DRUG_CLASS if drug in text}
    if re.search(r"\bnon-?\s*(?:users?|use|exposed)|\bnonusers?|never|no (?:prior )?(?:use|treatment)|"
                 r"matched controls|unexposed", text) or (without and not takes and not drugs):
        takes.add("nonuse")
    return frozenset(takes), frozenset(without - takes), frozenset(drugs)


def _limits(text: str, table: dict) -> dict[str, set[str]]:
    return {axis: found for axis, words in table.items()
            if (found := {key for key, pattern in words.items() if re.search(pattern, text)})}


def _compare_limits(a: dict, b: dict) -> int:
    level = SAME
    for axis in set(a) | set(b):
        one, two = a.get(axis, set()), b.get(axis, set())
        if one != two:
            level = max(level, DIFFERENT if one and two and not one & two else UNSURE)
    return level


def _numbers(text: str) -> set[float]:
    """Numbers that limit a description; not dates, codes, group sizes or "18 and over"."""
    text = re.sub(r"\([^)]*\bn\s*=[^)]*\)|\bn\s*=\s*[\d ,]+|icd[^);]*|1:\d|[a-z]-?\d+\w*", " ", text)
    text = re.sub(r"\b(?:19|20)\d\d\b|type [12]|(?:january|february|march|april|may|june|july|august|"
                  r"september|october|november|december) \d+|\d+ (?:january|february|march|april|may|"
                  r"june|july|august|september|october|november|december)", " ", text)
    return {float(n) for n in re.findall(r"\d+(?:\.\d+)?", text)} - {18.0, 20.0, 21.0}


def _compare_numbers(a: str, b: str) -> int:
    return SAME if _numbers(a) == _numbers(b) else UNSURE


def _without_names(text: str) -> str:
    """The text without drug names, whose digits (GLP-1, SGLT2) limit nothing."""
    for pattern in _CLASSES.values():
        text = re.sub(pattern, " ", text)
    return text


def _thresholds(text: str) -> set[str]:
    """"BMI ≥ 40", "age >= 65", "HbA1c >8%": the number with its direction."""
    text = text.replace(">=", "≥").replace("<=", "≤")
    return {("<" if sign in "<≤" else ">") + number
            for sign, number in re.findall(r"([<>≥≤])\s*(\d+(?:\.\d+)?)", text)
            if float(number) not in (18, 20, 21)}          # adults


def _conditions(text: str) -> dict[str, set[str]]:
    """Conditions named, and whether with or without: each is an axis of its own."""
    found: dict[str, set[str]] = {}
    for name, pattern in _CONDITIONS.items():
        for match in re.finditer(pattern, text):
            negated = re.search(r"(?:without|\bno|not)(?:[\s_-]+[\w-]+){0,3}[\s_-]*$", text[:match.start()])
            found.setdefault("which", set()).add(name)
            found.setdefault(name, set()).add("without" if negated else "with")
    return found


def _compare_arm(a, b) -> int:
    one, two = (_text(x.label) if x else "" for x in (a, b))
    if one == two:
        return SAME
    if not one or not two:
        return UNSURE
    (takes, without, drugs), (takes2, without2, drugs2) = _arm(one), _arm(two)
    for drug in drugs:                      # a drug alone stands for itself, not for its class
        if _DRUG_CLASS[drug] not in takes and drugs2 and drug not in drugs2:
            return DIFFERENT
    named = takes | {_DRUG_CLASS[d] for d in drugs if "nonuse" not in takes}
    named2 = takes2 | {_DRUG_CLASS[d] for d in drugs2 if "nonuse" not in takes2}
    if "nonuse" in named and "nonuse" in named2:
        # Neither arm takes a study drug; what else is said describes the people.
        return SAME if takes - {"nonuse"} <= {"glp1"} >= takes2 - {"nonuse"} else UNSURE
    level = SAME if ("except" in one) == ("except" in two) else UNSURE
    if named != named2:
        level = DIFFERENT if named and named2 and not (named <= named2 or named2 <= named) else UNSURE
    elif not named and set(re.findall(r"[a-z]{4,}", one)) != set(re.findall(r"[a-z]{4,}", two)):
        level = UNSURE                      # nothing recognised in either: only equal words match
    if drugs != drugs2 and "nonuse" not in named:
        if len(drugs) == 1 or len(drugs2) == 1:
            level = max(level, DIFFERENT if drugs and drugs2 and not drugs & drugs2 else UNSURE)
        elif drugs and drugs2 and not (drugs <= drugs2 or drugs2 <= drugs or len(drugs & drugs2) >= 2):
            level = max(level, UNSURE)
    if without != without2:
        level = max(level, UNSURE if not (without and without2) else DIFFERENT)
    how = {axis: words for axis, words in _LIMITS.items() if axis not in _ABOUT_PEOPLE}
    return max(level, _compare_limits(_limits(one, how), _limits(two, how)),
               _compare_numbers(_without_names(one), _without_names(two)))


def _group(claim) -> str:
    """The analysis' own name for its people ("Age >= 65", "no heart failure")."""
    e = claim.estimate_attributes
    return _text(" ; ".join(str(x) for x in ((e.analysis_id, e.analysis_population) if e else ()) if x)
                 ).replace("_", " ")


def _compare_population(a, b) -> int:
    who = {axis: _LIMITS[axis] for axis in _ABOUT_PEOPLE}
    one, two = (_ELIGIBILITY.sub(" ", _text(c.population.label)) for c in (a, b))
    all1, all2 = one + " ; " + _group(a), two + " ; " + _group(b)
    level = SAME if one == two else max(
        _compare_numbers(_without_names(one), _without_names(two)),
        SAME if _arm(one)[1] == _arm(two)[1] else UNSURE)
    return max(level, _compare_limits(_limits(all1, who), _limits(all2, who)),
               _compare_limits(_conditions(all1), _conditions(all2)),
               SAME if _thresholds(all1) == _thresholds(all2) else UNSURE)


def _outcome_words(text: str) -> set[str]:
    text = re.sub(r"neoplasms?|malignanc(?:y|ies)|tumou?rs?|carcinomas?", "cancer", text)
    text = re.sub(r"mortality|deaths?", "death", text).replace("oesoph", "esoph").replace("ovary", "ovarian")
    text = re.sub(r"\bhcc\b", "hepatocellular", text).replace("uterus", "uterine")
    return set(re.findall(r"[a-z]+", text)) - _GENERIC_OUTCOME


def _compare_outcome(a, b) -> int:
    one, two = _text(a.label), _text(b.label)
    if one == two:
        return SAME
    base, base2 = (re.sub(r"\([^)]*\)", " ", x) for x in (one, two))
    words, words2 = _outcome_words(base), _outcome_words(base2)
    if words == words2:
        inside, inside2 = (_outcome_words(" ".join(re.findall(r"\(([^)]*)\)", x))) for x in (one, two))
        inside, inside2 = ({w for w in x if len(w) > 4} - words for x in (inside, inside2))
        # A long list spells a composite out; a short remark can name a subtype.
        short = [x for x in (inside, inside2) if 0 < len(x) < 4]
        return UNSURE if inside != inside2 and short else SAME
    if not words or not words2:
        return UNSURE
    return UNSURE if words <= words2 or words2 <= words else DIFFERENT


def _months(text: str) -> set[float]:
    found = set()
    for low, high, unit in re.findall(
            r"(\d+(?:\.\d+)?)(?:\s*(?:-|to|±)\s*(\d+(?:\.\d+)?))?[\s-]*(year|yr|month|week|day)", text):
        scale = {"year": 12, "yr": 12, "month": 1, "week": 12 / 52, "day": 12 / 365}[unit]
        found |= {float(n) * scale for n in (low, high) if n}
    return found


def _compare_time(a: str, b: str) -> int:
    """A window stated on one side only is no difference; two stated ones must agree."""
    one, two = _months(a), _months(b)
    if not one or not two:
        return SAME
    return SAME if any(abs(x - y) <= 0.05 * max(x, y) for x in one for y in two) else UNSURE


def _one_time_window(a, b) -> bool:
    """True when only one of the two says how long people were followed."""
    return bool(_months(_time_text(a))) != bool(_months(_time_text(b)))


def _analysis_text(claim) -> str:
    e, f = claim.estimate_attributes, claim.finding
    return _text(" ; ".join(str(x) for x in (
        (e.analysis_id, e.analysis_population, e.estimator) if e else ()) if x) + f" ; {f.effect or ''}").replace("_", " ")


def _compare_analysis(a, b) -> int:
    one, two = _analysis_text(a), _analysis_text(b)
    level = _compare_limits(_limits(one, _ANALYSIS), _limits(two, _ANALYSIS))
    names, names2 = _group(a), _group(b)
    for pattern in (r"\bmodel\s*(\w+)", r"((?:19|20)\d\d\s*-\s*(?:(?:19|20)\d\d)?)", r"\bcohort\s*(\d+)",
                    r"(?:landmark|lag)\D{0,20}(\d+)|(\d+)[\s-]*(?:mo\w*|years?|days?)[\s-]*(?:landmark|lag)"):
        stated, stated2 = ({"".join(m) for m in re.findall(pattern, x)} for x in (names, names2))
        if stated != stated2:
            level = max(level, DIFFERENT if stated and stated2 and not stated & stated2 else UNSURE)
    # A drug named by the analysis but not by its arms: "excluding tirzepatide".
    extra = [{d for d in _DRUG_CLASS if d in names_ and d not in _text(c.intervention.label) + _text(
        c.comparator.label if c.comparator else "")} for names_, c in ((names, a), (names2, b))]
    return max(level, SAME if extra[0] == extra[1] else UNSURE)


def _time_text(claim) -> str:
    e, m = claim.estimate_attributes, claim.estimand
    return _text((e.time_frame if e else None) or (m.time_frame if m else None))


def _measure(effect) -> str:
    family = measure_family(effect)
    crude = "unadjusted " if is_unadjusted(effect) else ""
    if is_subdistribution(effect):
        return crude + "subdistribution"
    # Measures with no family of their own are the same only when named the same.
    return crude + family if family in ("HR", "OR", "RR", "IRR") else re.sub(
        r"\brd\b", "risk difference", re.sub(r"absolute|adjusted|\W+", " ", _text(effect))).strip()


def _decimals(numbers: Iterable[float]) -> int:
    return max((len(repr(float(n)).split(".")[1].rstrip("0")) for n in numbers if n is not None), default=0)


def _near(x: float, y: float) -> bool:
    return math.isclose(x, y, rel_tol=1e-9, abs_tol=1e-12)


def _rounds_to(fine: list[float], coarse: list[float]) -> bool:
    places = _decimals(coarse)
    return places < _decimals(fine) and places >= 1 and all(
        abs(f - c) <= 0.5 * 10 ** -places + 1e-9 for f, c in zip(fine, coarse))


@dataclass(frozen=True)
class Match:
    kind: str                      # repeat | rounded | no_interval | conflict | possible
    doubts: tuple[str, ...] = ()


def compare(a, b) -> Match | None:
    """How two findings of one study relate, or None when they are different results."""
    f, g = a.finding, b.finding
    if a.study_id != b.study_id or not f or not g or f.value is None or g.value is None:
        return None
    if _measure(f.effect) != _measure(g.effect):
        return None
    ci, ci2 = (list(x.ci) if x.ci and len(x.ci) == 2 else None for x in (f, g))
    same_value = _near(f.value, g.value)
    if same_value and (ci == ci2 or (ci and ci2 and all(map(_near, ci, ci2)))):
        kind = "repeat"
    elif ci and ci2 and (_rounds_to([f.value, *ci], [g.value, *ci2]) or
                         _rounds_to([g.value, *ci2], [f.value, *ci])):
        kind = "rounded"
    elif same_value and ci and ci2:
        kind = "conflict" if _near(ci[0], ci2[0]) or _near(ci[1], ci2[1]) else "interval"
    elif same_value:
        kind = "no_interval"
    else:
        return None
    levels = {
        "intervention": _compare_arm(a.intervention, b.intervention),
        "comparator": _compare_arm(a.comparator, b.comparator),
        "population": _compare_population(a, b),
        "outcome": _compare_outcome(a.outcome, b.outcome),
        "time window": _compare_time(_time_text(a), _time_text(b)),
        "analysis": _compare_analysis(a, b),
    }
    if DIFFERENT in levels.values():
        return None
    doubts = tuple(name for name, level in levels.items() if level == UNSURE)
    if kind in ("repeat", "rounded"):
        return Match("possible", doubts) if doubts else Match(kind)
    if doubts:                     # other numbers and another description: two results
        return None
    return Match("possible", ("interval",)) if kind == "interval" else Match(kind)


def place(claim) -> str:
    """Where in the paper the finding was read."""
    span = next((s for s in claim.evidence or [] if s.field == "finding"), None)
    section = _text(span.section if span else "")
    if IMAGE_SECTION in section:
        return "figure or table image"
    table = section.lstrip("# ").split(".")[0] if re.match(r"\W*table", section) else ""
    quote = _text(claim.finding.quote)
    if "|" in quote:               # a row; a PDF's text can file it under any heading
        return table or "table"
    # Running text that a PDF prints right after a table is filed under the table.
    sentence = len(quote) > 60 and re.search(r"\b(?:was|were|is|are|had|showed|demonstrated)\b", quote)
    return "text" if sentence else table or "text"


def _interval_fits(finding) -> bool:
    """False when a ratio cannot belong to its interval: it should lie midway on the
    ratio scale, give or take the rounding of the printed numbers."""
    numbers = [finding.value, *(finding.ci or [])]
    if len(numbers) != 3 or min(numbers) <= 0 or measure_family(finding.effect) == "other":
        return True
    value, low, high = numbers
    rounding = 0.5 * 10 ** -_decimals(numbers) * (1 / value + 0.5 / low + 0.5 / high)
    return abs(math.log(value) - (math.log(low) + math.log(high)) / 2) <= rounding


def _preference(claim, reviewed: set[str]) -> tuple:
    f, e = claim.finding, claim.estimate_attributes
    status = claim.extraction_check.status if claim.extraction_check else None
    span = next((s for s in claim.evidence or [] if s.field == "finding"), None)
    return (not f.ci, claim.content_key not in reviewed, claim.added_by_hand is not None,
            not _interval_fits(f),
            str(getattr(status, "value", status)) in ("mismatch", "unsupported"),
            place(claim) == "figure or table image", -_decimals([f.value, *(f.ci or [])]),
            not (span and span.valid), -sum(bool(x) for x in (
                e.time_frame if e else 0, e.analysis_id if e else 0, claim.comparator)), claim.claim_id)


def _settle(cluster: list, reviewed: set[str]) -> list:
    """Of the intervals in conflict, keep the one a person reviewed; then one the estimate
    can belong to; then the one printed most often; then a table or figure over running
    text; then the order the findings already have."""
    members = [claim for claim, _ in cluster]
    printed = [tuple(c.finding.ci or ()) for c in members]
    keep = min(members, key=lambda c: (
        not c.finding.ci, c.content_key not in reviewed, not _interval_fits(c.finding),
        -printed.count(tuple(c.finding.ci or ())), place(c) == "text", members.index(c)))
    return [(keep, "keep")] + [(c, compare(keep, c).kind) for c in members if c is not keep]


def find_repeats(claims: Iterable, *, reviewed: Iterable[str] = ()) -> dict[str, list]:
    """Groups of findings that are one estimate, with the one to keep, and the pairs that
    might be. A finding joins a group only when it matches every member, so a vaguely
    worded finding cannot tie two subgroups together."""
    reviewed, by_study = set(reviewed), defaultdict(list)
    for claim in claims:
        if claim.finding is not None and claim.finding.value is not None:
            by_study[claim.study_id].append(claim)
    groups, possible = [], []
    for study_id in sorted(by_study):
        rows = sorted(by_study[study_id], key=lambda c: _preference(c, reviewed))
        clusters: list[list[tuple[Any, str]]] = []
        for claim in rows:
            fits = []
            for cluster in clusters:
                matches = [compare(member, claim) for member, _ in cluster]
                if all(m and m.kind != "possible" for m in matches):
                    fits.append((cluster, matches[0].kind))
                    if claim.finding.ci:
                        break
            # Without its interval a finding can fit two results; then it is neither's.
            if len(fits) == 1:
                fits[0][0].append((claim, fits[0][1]))
            else:
                clusters.append([(claim, "keep")])
        for i, cluster in enumerate(clusters):
            if any(kind == "conflict" for _, kind in cluster):
                cluster = clusters[i] = _settle(cluster, reviewed)
            if len(cluster) > 1:
                kept = cluster[0][0]
                groups.append({"study_id": study_id, "keep": kept.claim_id, "others": [
                    {"claim_id": c.claim_id, "kind": kind, "place": place(c),
                     "one_time_window": _one_time_window(kept, c)} for c, kind in cluster[1:]]})
            for other in clusters[i + 1:]:
                match = compare(cluster[0][0], other[0][0])
                if match and match.kind in ("possible", "no_interval"):
                    possible.append({"study_id": study_id, "claim_ids": [
                        cluster[0][0].claim_id, other[0][0].claim_id], "doubts": list(match.doubts) or ["one has no interval"]})
    return {"groups": groups, "possible": possible}
