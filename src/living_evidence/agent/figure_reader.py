"""Copying the numbers printed in a figure or an image-only table.

Two models read the same image independently. A number reaches the paper's text
only where both copied the same digits; where they differ the cell is marked and
left for a person. Nothing is ever read off an axis, a marker or a colour.

`agree` and `render` are plain functions; `FigureReader` makes the model calls.
"""
from __future__ import annotations

import base64
import json
import re
import time
from collections import Counter
from collections.abc import Callable
from typing import Any

from living_evidence.agent.openrouter_judge import _default_post

READ_VERSION = "figure-read-v2"
DISAGREE = "[the two readers disagree]"
_ENDPOINT = "https://openrouter.ai/api/v1/chat/completions"

SYSTEM = """You copy one figure or table image from a published clinical study into rows of text. Copy only what is printed in the image.

Return ONLY one JSON object, nothing before or after it:
{"kind": "table" | "forest_plot" | "curve" | "heatmap" | "diagram" | "other", "numbers_printed": true or false, "rows": [{"panel": "", "row_label": "", "cells": {"<column name>": "<text as printed>"}}], "notes": ""}

Rules:
- Copy every number exactly as printed, digit for digit, with all its decimals. Do not round, complete, correct or recompute anything.
- Keep an estimate and its interval together in one cell as printed, for example "0.625 (0.609, 0.641)".
- One row for each printed line, in the order of the image. Put the heading a row stands under (panel title, outcome, subgroup block) in "panel".
- An estimate printed as text inside a figure, for example "HR = 0.61 (95% CI, 0.42-0.89)" beside a survival curve, is a printed number: copy it as a row, with the panel it belongs to.
- Every row must hold at least one printed number. Do not return rows that only describe what is drawn.
- If a character cannot be read with certainty, put "?" in its place and name the row in "notes". Never guess a digit.
- Never read a value off an axis, a marker, a line, a bar or a colour. If the image shows its estimates only as markers, curves or colours, with no printed numbers for them, set "numbers_printed" to false and return no rows.
- Numbers on an axis, sample sizes in a flow diagram and numbers-at-risk under a curve are not estimates: leave them out unless the image is a table."""

_NUMBER = re.compile(r"(?<![\d.])-?\d+(?:\.\d+)?")
_DASHES = str.maketrans({"−": "-", "–": "-", "—": "-", "‐": "-", "‑": "-", "‒": "-", "·": "."})


def numbers(text: Any) -> list[str]:
    """The numbers in a piece of text, as printed. A dash between two numbers is a
    range sign, not a minus."""
    return _NUMBER.findall(str(text or "").translate(_DASHES))


def _clean(value: Any) -> str:
    return " ".join(str(value or "").split())


def _rows(answer: dict[str, Any] | None) -> list[dict[str, Any]]:
    out = []
    for row in (answer or {}).get("rows") or []:
        if not isinstance(row, dict):
            continue
        cells = row.get("cells") if isinstance(row.get("cells"), dict) else {}
        out.append({"panel": _clean(row.get("panel")), "row_label": _clean(row.get("row_label")),
                    "cells": {_clean(k): _clean(v) for k, v in cells.items() if _clean(v)}})
    return out


def _cell_numbers(row: dict[str, Any]) -> Counter:
    return Counter(n for value in row["cells"].values() for n in numbers(value))


_THOUSANDS = re.compile(r"(?<![\d.,])\d{1,3}(?:[ ,\u00a0\u2009\u202f]\d{3})+(?![\d])")
_SUBSCRIPTS = str.maketrans("₀₁₂₃₄₅₆₇₈₉", "0123456789")
_CONFIDENCE = re.compile(r"\b9\d(?:\.\d)?\s*%\s*(?:CI|confidence)", re.I)
_SIZE = re.compile(r"\bn\s*=\s*(\d+)", re.I)
# A digit that belongs to a name: GLP-1, DPP4, IL-6, HbA1c.
_NAME = re.compile(r"\b([A-Za-z]*[A-Z]{2,})-?(\d{1,2})(?![\d.])|\b((?:Hb)?A)(1)(?=c)")


def _label_parts(text: str) -> tuple[dict[str, set[str]], Counter, Counter]:
    """What the digits of a label are: names (their stem and digits), sample sizes,
    and all other numbers. Thousands separators and "95% CI" are writing, not data."""
    text = _clean(text).translate(_DASHES).translate(_SUBSCRIPTS)
    text = _THOUSANDS.sub(lambda m: re.sub(r"\D", "", m.group()), text)
    text = _CONFIDENCE.sub(" CI", text)
    names: dict[str, set[str]] = {}

    def name(match: re.Match) -> str:
        names.setdefault((match[1] or match[3]).upper(), set()).add(match[2] or match[4])
        return " "

    text = _NAME.sub(name, text)
    sizes = Counter(_SIZE.findall(text))
    return names, sizes, Counter(numbers(_SIZE.sub(" ", text)))


def _elsewhere(row: dict[str, Any], other: dict[str, Any]) -> Counter:
    """Numbers this reading prints in its cells or panel beyond the other's cells."""
    def held(r: dict[str, Any]) -> Counter:
        total: Counter = Counter()
        for value in (r["panel"], *r["cells"].values()):
            _names, sizes, rest = _label_parts(value)
            total += sizes + rest
        return total
    return held(row) - held(other)


def _labels_agree(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """Whether two rows with the same numbers in their cells carry labels that differ
    only in how they are written. False when the labels may name different rows, or
    when A's label holds a number B did not copy."""
    (names_a, sizes_a, rest_a), (names_b, sizes_b, rest_b) = (
        _label_parts(a["row_label"]), _label_parts(b["row_label"]))
    if any(names_a[stem] != names_b[stem] for stem in names_a.keys() & names_b.keys()):
        return False
    if (rest_a - rest_b and rest_b - rest_a) or (sizes_a and sizes_b and sizes_a != sizes_b):
        return False
    if ((rest_a - rest_b) + (sizes_a - sizes_b)) - _elsewhere(b, a):
        return False                              # A's label would show an unconfirmed number
    if (rest_b - rest_a) - _elsewhere(a, b):
        return False                              # B saw a number that may tell rows apart
    return not (_cell_numbers(a) - _cell_numbers(b))


def _words(text: str) -> set[str]:
    return set(re.findall(r"[a-z]+", text.lower()))


def agree(answer_a: dict[str, Any] | None, answer_b: dict[str, Any] | None) -> dict[str, Any]:
    """What two readings of one image have in common.

    Rows come from reading A. A row is kept when reading B has a row with the same
    numbers in its label and at least one cell whose numbers B also copied; a cell
    whose numbers B did not copy is replaced by a mark. A label that is only written
    differently (see `_labels_agree`) also passes when B copied every number of the
    row. Everything left out is listed in "disputed".

    Returns {"status", "rows", "disputed"}; status is "read", "no_printed_numbers"
    (both say so) or "readers_disagree" (nothing in common)."""
    rows_a, rows_b = _rows(answer_a), _rows(answer_b)
    rows_a = [r for r in rows_a if _cell_numbers(r)]
    rows_b = [r for r in rows_b if _cell_numbers(r)]
    if not rows_a and not rows_b:
        return {"status": "no_printed_numbers", "rows": [], "disputed": []}
    pairs = []
    for i, a in enumerate(rows_a):
        na = _cell_numbers(a)
        for j, b in enumerate(rows_b):
            shared = sum((na & _cell_numbers(b)).values())
            if shared:
                label = len(_words(a["row_label"] + " " + a["panel"]) & _words(b["row_label"] + " " + b["panel"]))
                pairs.append((shared, label, -abs(i - j), i, j))
    partner: dict[int, int] = {}
    used: set[int] = set()
    for _shared, _label, _near, i, j in sorted(pairs, reverse=True):
        if i not in partner and j not in used:
            partner[i] = j
            used.add(j)
    kept, disputed = [], []
    for i, a in enumerate(rows_a):
        if i not in partner:
            disputed.append({"row_label": a["row_label"], "panel": a["panel"], "reason": "only reader A has this row",
                             "a": a["cells"], "b": None})
            continue
        b = rows_b[partner[i]]
        if (Counter(numbers(a["row_label"])) != Counter(numbers(b["row_label"]))
                and not _labels_agree(a, b)):
            disputed.append({"row_label": a["row_label"], "panel": a["panel"],
                             "reason": "the readers print different numbers in the row label",
                             "a": a["cells"], "b": {"row_label": b["row_label"], **b["cells"]}})
            continue
        left = _cell_numbers(b)
        cells, confirmed, differing = {}, 0, {}
        for name, value in a["cells"].items():
            need = Counter(numbers(value))
            if not need:
                cells[name] = value
            elif all(left[n] >= count for n, count in need.items()):
                left -= need
                cells[name] = value
                confirmed += 1
            else:
                cells[name] = DISAGREE
                differing[name] = value
        if not confirmed:
            disputed.append({"row_label": a["row_label"], "panel": a["panel"], "reason": "no cell with the same numbers",
                             "a": a["cells"], "b": b["cells"]})
            continue
        kept.append({"panel": a["panel"], "row_label": a["row_label"], "cells": cells})
        if differing:
            disputed.append({"row_label": a["row_label"], "panel": a["panel"], "reason": "a cell differs",
                             "a": differing, "b": b["cells"]})
    for j, b in enumerate(rows_b):
        if j not in used:
            disputed.append({"row_label": b["row_label"], "panel": b["panel"], "reason": "only reader B has this row",
                             "a": None, "b": b["cells"]})
    return {"status": "read" if kept else "readers_disagree", "rows": kept, "disputed": disputed}


def render(label: str, caption: str, rows: list[dict[str, Any]]) -> str:
    """One block of text for the paper: it starts with "Table", so the chunker
    treats it as a table, and has no blank line inside."""
    if not rows:
        return ""
    lines = [f"Table read from the image of {_clean(label) or 'a figure'}. Two models copied the image "
             f"independently; a number is shown only where both copied the same digits."]
    if _clean(caption):
        lines.append(f"Caption: {_clean(caption)}")
    for row in rows:
        parts = [part for part in (row["panel"], row["row_label"]) if part]
        parts += [f"{name}: {value}" if name else value for name, value in row["cells"].items()]
        lines.append(" | ".join(parts))
    return "\n".join(lines)


def _first_json(text: str) -> dict[str, Any]:
    start = (text or "").find("{")
    if start < 0:
        raise ValueError("no JSON object in the reply")
    obj, _ = json.JSONDecoder().raw_decode(text[start:])
    if not isinstance(obj, dict):
        raise ValueError("the reply's JSON is not an object")
    return obj


class FigureReader:
    def __init__(self, api_key: str, model_a: str, model_b: str, *,
                 post: Callable[[str, dict, bytes], bytes] = _default_post,
                 sleep: Callable[[float], None] = time.sleep, max_attempts: int = 2):
        self._api_key, self._post, self._sleep = api_key, post, sleep
        self.model_a, self.model_b = model_a, model_b
        self._max_attempts = max(1, int(max_attempts))

    def recipe(self) -> dict[str, str]:
        return {"model_a": self.model_a, "model_b": self.model_b, "prompt_version": READ_VERSION}

    def read(self, model: str, label: str, caption: str, image: bytes, media_type: str) -> dict[str, Any]:
        """One reading: {"model", "answer", "usage", "error", "attempts"}. A reading
        that fails is reported, not raised, so the other images are still read."""
        url = f"data:{media_type};base64,{base64.b64encode(image).decode('ascii')}"
        payload = {"model": model, "temperature": 0, "max_tokens": 6000, "usage": {"include": True},
                   "messages": [{"role": "system", "content": SYSTEM},
                                {"role": "user", "content": [
                                    {"type": "text", "text": f"LABEL: {_clean(label)}\nCAPTION: {_clean(caption)[:1500]}"},
                                    {"type": "image_url", "image_url": {"url": url}}]}]}
        headers = {"Authorization": f"Bearer {self._api_key}", "Content-Type": "application/json"}
        error = "no attempt made"
        for attempt in range(1, self._max_attempts + 1):
            try:
                data = json.loads(self._post(_ENDPOINT, headers, json.dumps(payload).encode("utf-8")))
                choice = data["choices"][0]
                if choice.get("finish_reason") == "length":
                    payload["max_tokens"] = int(payload["max_tokens"]) * 2
                    raise ValueError("the reply was cut off for length")
                content = choice["message"].get("content")
                if isinstance(content, list):
                    content = "".join(p.get("text", "") for p in content if isinstance(p, dict))
                return {"model": model, "answer": _first_json(content), "usage": data.get("usage") or {},
                        "error": None, "attempts": attempt}
            except (OSError, ValueError, KeyError, IndexError, TypeError, AttributeError) as exc:
                error = f"{type(exc).__name__}: {exc}"[:300]
                if attempt < self._max_attempts:
                    self._sleep(1.0)
        return {"model": model, "answer": None, "usage": {}, "error": error, "attempts": self._max_attempts}
