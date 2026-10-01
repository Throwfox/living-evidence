"""Tag-level RIS parsing shared by the Embase and WoS export fallbacks."""
from __future__ import annotations

import re

_TAG = re.compile(r"^([A-Z][A-Z0-9])  ?-\s?(.*)$")


def parse_ris_text(text: str) -> list[dict[str, list[str]]]:
    """Return one {tag: [values...]} dict per RIS record (ER-terminated)."""
    blocks: list[dict[str, list[str]]] = []
    cur: dict[str, list[str]] = {}
    last_tag: str | None = None
    for raw in text.lstrip("﻿").splitlines():
        m = _TAG.match(raw)
        if m:
            tag, value = m.group(1), m.group(2).strip()
            if tag == "ER":
                if cur:
                    blocks.append(cur)
                cur, last_tag = {}, None
                continue
            cur.setdefault(tag, []).append(value)
            last_tag = tag
        elif raw.strip() and last_tag:
            cur[last_tag][-1] = f"{cur[last_tag][-1]} {raw.strip()}".strip()
    if cur:
        blocks.append(cur)
    return blocks


def first(block: dict[str, list[str]], *tags: str) -> str | None:
    for tag in tags:
        if block.get(tag):
            return block[tag][0]
    return None
