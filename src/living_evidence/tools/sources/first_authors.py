"""The first author of each study, looked up at PubMed (free) to name studies the way
people do: "Kanwal 2024". Kept in first-authors.json in the project:

    {"source": "PubMed", "authors": {"39283612": "Kanwal"}}
"""
from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Callable

from living_evidence.tools.sources import pubmed
from living_evidence.tools.sources.fulltext_identity import normalize_pmid

FILE = "first-authors.json"
BATCH = 100


def read_first_authors(store_dir: str | Path) -> dict[str, str]:
    """PMID to first author; empty when none were looked up."""
    try:
        found = json.loads((Path(store_dir) / FILE).read_text(encoding="utf-8"))["authors"]
        return {str(k): v for k, v in found.items() if isinstance(v, str)}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {}


def _first_author(article) -> str | None:
    for author in article.findall("MedlineCitation/Article/AuthorList/Author"):
        name = "".join((author.find("LastName") if author.find("LastName") is not None
                        else author.find("CollectiveName") if author.find("CollectiveName") is not None
                        else ET.Element("none")).itertext()).strip()
        if name:
            return name
    return None


def look_up_first_authors(store_dir: str | Path, *, fetch: Callable[[str], bytes] | None = None,
                          api_key: str | None = None) -> dict[str, Any]:
    """Ask PubMed about the included studies not looked up yet, and save the names."""
    from living_evidence.tools.file_memory import shared_node
    store, known = Path(store_dir), read_first_authors(store_dir)
    pmids = {normalize_pmid((shared_node(p).identifiers or {}).get("pmid"))
             for p in sorted((store / "studies").glob("s_*.json"))} - {None}
    wanted, new = sorted(pmids - known.keys()), {}
    for start in range(0, len(wanted), BATCH):
        payload, _ = pubmed._fetch_efetch(wanted[start:start + BATCH], fetch or pubmed._default_fetch, api_key)
        for article in ET.fromstring(payload).findall("PubmedArticle"):
            pmid = "".join((article.findtext("MedlineCitation/PMID") or "").split())
            if pmid in wanted and (name := _first_author(article)):
                new[pmid] = name
    if new:
        target = store / FILE
        temporary = target.with_suffix(".tmp")
        temporary.write_text(json.dumps({"source": "PubMed", "authors": dict(sorted({**known, **new}.items()))},
                                        indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        temporary.replace(target)
    return {"looked_up": len(wanted), "found": len(new), "not_found": sorted(set(wanted) - new.keys()),
            "known": len(known) + len(new)}
