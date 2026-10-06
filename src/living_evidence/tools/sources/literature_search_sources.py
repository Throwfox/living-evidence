"""Embase + Web of Science records for `find`, via `skills/literature-search`'s CLI.

The search adapters (Elsevier Embase API, Clarivate WoS Starter API) and their
API keys live in literature-search (keys in its own `.env`). This repo never
imports that package - it shells out to `cli.py search`, the same way
tools/intent/literature_search.py drives the protocol form - and converts the
JSON records into SourceRecords, so they dedup against PubMed (shared PMID /
DOI) and pass through the same design screen, relevance judge and citation
gate as every other publication.

Each extra source fails OPEN: a missing key, rejected key or bad query is
reported per source and never stops the PubMed search. literature-search is
pure stdlib, so it runs on the caller's own interpreter. Callers pass
`runner` (default `subprocess.run`) so this is testable without a subprocess.
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Callable

from living_evidence.tools.schema.models import VenueType
from living_evidence.tools.sources.records import SourceRecord

Runner = Callable[..., Any]

EXTRA_SOURCES = ("embase", "wos")

# Source document types -> PubMed PublicationType vocabulary, which is what
# sources/design.py's deterministic screen reads (editorial/letter/review...).
_EMBASE_PT = {"ar": "Journal Article", "ip": "Journal Article", "re": "Review", "sh": "Review",
              "ed": "Editorial", "le": "Letter", "no": "Comment", "cp": "Congress",
              "er": "Published Erratum"}
_WOS_PT = {"article": "Journal Article", "review": "Review", "editorial material": "Editorial",
           "letter": "Letter", "meeting abstract": "Congress", "proceedings paper": "Congress",
           "correction": "Published Erratum", "news item": "News", "note": "Comment"}
_CONFERENCE_PT = "Congress"


def _pub_types(rec: dict) -> list[str]:
    raw = rec.get("pub_type") or ""
    if rec.get("source") == "embase":
        mapped = [_EMBASE_PT.get(raw.strip().lower())]
    else:
        mapped = [_WOS_PT.get(t.strip().lower()) for t in raw.split(",")]
    return sorted({m for m in mapped if m})


def to_source_record(rec: dict) -> SourceRecord:
    """A literature-search common-format record -> this repo's SourceRecord."""
    pub_types = _pub_types(rec)
    venue = VenueType.conference_abstract if _CONFERENCE_PT in pub_types else VenueType.peer_reviewed_journal
    year = rec.get("year")
    return SourceRecord(
        source=rec.get("source", ""), venue_type=venue.value,
        pmid=str(rec["pmid"]) if rec.get("pmid") else None, doi=rec.get("doi") or None,
        title=rec.get("title") or None, year=int(year) if str(year or "").isdigit() else None,
        abstract=rec.get("abstract") or None, raw_id=rec.get("paper_id") or None,
        pub_types=pub_types,
    )


def _error_line(stderr: str, returncode: int) -> str:
    """literature-search prints one AUTH_FAIL / QUERY_ERROR line - surface that."""
    lines = [ln.strip() for ln in (stderr or "").splitlines() if ln.strip()]
    flagged = [ln for ln in lines if ln.startswith(("AUTH_FAIL", "QUERY_ERROR"))]
    return (flagged or lines or [f"literature-search exited {returncode}"])[-1]


def search_extra_source(source: str, query: str, *, home: Path, retmax: int,
                        runner: Runner = subprocess.run) -> tuple[list[SourceRecord], str | None]:
    """Run one Embase/WoS query. Returns (records, error) and never raises for a
    source failure. WoS Starter returns no abstracts, so WoS records are
    backfilled from PubMed first - the relevance judge needs an abstract."""
    cli = str(Path(home) / "scripts" / "cli.py")
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / f"{source}.json"
        res = runner([sys.executable, cli, "search", "--source", source, "--query", query,
                      "--max-results", str(retmax), "--output", str(out)],
                     capture_output=True, text=True)
        if res.returncode != 0:
            return [], _error_line(res.stderr, res.returncode)
        if source == "wos":
            # Best effort: on failure the records simply keep abstract=None.
            runner([sys.executable, cli, "backfill-abstracts", "--records", str(out)],
                   capture_output=True, text=True)
        recs = json.loads(out.read_text(encoding="utf-8"))
    return [to_source_record(r) for r in recs], None


def fetch_extra_records(queries: Mapping[str, str], *, home: Path | None, retmax: int,
                        runner: Runner = subprocess.run
                        ) -> tuple[list[SourceRecord], dict[str, int], dict[str, str]]:
    """Search every EXTRA_SOURCES entry that has a non-blank query.

    Returns (records, per-source record counts, per-source error messages)."""
    records: list[SourceRecord] = []
    counts: dict[str, int] = {}
    errors: dict[str, str] = {}
    for source in EXTRA_SOURCES:
        query = (queries.get(source) or "").strip()
        if not query:
            continue
        if home is None:
            counts[source] = 0
            errors[source] = "literature_search_home not set in config.json (needed for Embase/WoS)"
            continue
        found, error = search_extra_source(source, query, home=home, retmax=retmax, runner=runner)
        records.extend(found)
        counts[source] = len(found)
        if error:
            errors[source] = error
    return records, counts, errors
