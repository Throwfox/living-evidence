"""Which shared database a study used, whatever the paper called it, so that studies which
may include the same patients can be named as such."""
from __future__ import annotations

import re

# (name, how papers write it). Only databases that several studies could draw on.
_NETWORKS = tuple((name, re.compile(pattern, re.IGNORECASE)) for name, pattern in (
    ("TriNetX", r"trinetx|\b(global|u\.?s\.?) collaborative network"),
    ("Medicare", r"(?<!supplemental and )\bmedicare\b(?! supplemental)"),
    ("Optum", r"optum|clinformatics"),
    ("MarketScan", r"market\s?scan"),
    ("CPRD", r"\bcprd\b|clinical practice research datalink"),
    ("Explorys", r"explorys"),
    ("the Veterans Health Administration", r"veterans (health|affairs)"),
    ("the Danish registers", r"\bdanish\b"),
    ("the Scandinavian registers", r"scandinavian|\bnordic\b"),
    ("the Taiwan insurance database", r"taiwan.*(insurance|nhird)|\bnhird\b"),
    ("the Korean insurance database", r"korea.*(insurance|nhis)"),
    ("the French insurance database", r"\bsnds\b"),
    ("Clalit", r"clalit"),
    ("the Shenzhen health database", r"shenzhen"),
    ("the Hong Kong hospital database", r"\bcdars\b|hong kong"),
))


def data_networks(text: str | None) -> list[str]:
    return [name for name, pattern in _NETWORKS if text and pattern.search(text)]
