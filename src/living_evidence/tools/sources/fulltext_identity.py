"""Deterministic identity checks for candidate full-text documents.

Automated downloads must contain an exact PMID or DOI belonging to the target
study.  Titles corroborate that match and can expose an obvious conflict, but a
title match alone never authorizes extraction.  Manually placed text files are
treated as user-attested; even those are rejected when they expose a conflicting
PMID or DOI.  Only an upload that a person confirmed for the study, after being
shown such a conflict, is accepted whatever it prints.
"""
from __future__ import annotations

import difflib
import re
from functools import lru_cache
import xml.etree.ElementTree as ET
from typing import Any

from living_evidence.tools.ingest.match import (
    extract_dois, extract_pmids, identifier_header,
)


def normalize_doi(value: str | None) -> str | None:
    if not value:
        return None
    value = str(value).strip().lower()
    value = re.sub(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", "", value)
    value = value.rstrip(".,;:)]}>")
    return value or None


def normalize_pmid(value: str | None) -> str | None:
    if not value:
        return None
    match = re.search(r"\d+", str(value))
    return match.group(0) if match else None


def normalize_pmcid(value: str | None) -> str | None:
    if not value:
        return None
    match = re.search(r"(?:PMC)?\s*(\d+)", str(value), re.I)
    return match.group(1) if match else None


def _localname(tag: str) -> str:
    return tag.split("}")[-1]


def _norm_title(value: str | None) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(value or "").lower()).strip()


@lru_cache(maxsize=4096)                 # slow, and always the same for the same two texts
def title_similarity(expected: str | None, candidate: str | None) -> float | None:
    a, b = _norm_title(expected), _norm_title(candidate)
    if not a or not b:
        return None
    return round(difflib.SequenceMatcher(None, a, b, autojunk=False).ratio(), 4)


@lru_cache(maxsize=4096)
def title_header_coverage(expected: str | None, header: str | None) -> float | None:
    """Fraction of the expected title recoverable in first-page text."""
    title, page = _norm_title(expected), _norm_title(header)
    if not title or not page:
        return None
    matcher = difflib.SequenceMatcher(None, title, page, autojunk=False)
    matched = sum(block.size for block in matcher.get_matching_blocks())
    return round(matched / len(title), 4)


def jats_metadata(raw: bytes) -> dict[str, Any]:
    """Return identifiers/title embedded in JATS, without trusting its wrapper."""
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        return {"parse_error": "invalid_xml", "pmids": [], "dois": [],
                "pmcids": [], "title": None, "has_body_content": False}
    pmids: set[str] = set()
    dois: set[str] = set()
    pmcids: set[str] = set()
    title = None
    has_body_content = False
    for element in root.iter():
        tag = _localname(element.tag)
        if tag == "body" and " ".join("".join(element.itertext()).split()):
            has_body_content = True
        if tag == "article-title" and title is None:
            title = " ".join("".join(element.itertext()).split()) or None
        if tag != "article-id":
            continue
        kind = (element.attrib.get("pub-id-type") or "").lower()
        value = "".join(element.itertext()).strip()
        if kind == "pmid" and (norm := normalize_pmid(value)):
            pmids.add(norm)
        elif kind == "doi" and (norm := normalize_doi(value)):
            dois.add(norm)
        elif kind in {"pmc", "pmcid"} and (norm := normalize_pmcid(value)):
            pmcids.add(norm)
    return {"pmids": sorted(pmids), "dois": sorted(dois),
            "pmcids": sorted(pmcids), "title": title,
            "has_body_content": has_body_content}


def text_metadata(text: str, *, title: str | None = None) -> dict[str, Any]:
    """Read identifiers from the document header, not its reference list.

    A wrong paper can cite the requested DOI deep in its references. Restricting
    automated PDF identity evidence to the header prevents that citation from
    becoming a false exact match. The header is the one the PDF filing step
    uses (`identifier_header`: the first two pages, at most 8,000 characters,
    never past a reference list), so a PDF that was filed for a study is also
    accepted when it is read.
    """
    first_page = identifier_header(text)
    return {"pmids": sorted(set(extract_pmids(first_page))),
            "dois": sorted(set(extract_dois(first_page))),
            "pmcids": [], "title": title, "header_text": first_page,
            "identifier_scope": "unstructured_header"}


def check_identity(study, metadata: dict[str, Any], *,
                   automated: bool = True, confirmed: bool = False,
                   candidate_pmcid: str | None = None) -> dict[str, Any]:
    """Evaluate a candidate against a Study and return an auditable decision.
    `confirmed`: a person said that this very file is the study's paper."""
    expected_pmid = normalize_pmid((study.identifiers or {}).get("pmid"))
    expected_doi = normalize_doi((study.identifiers or {}).get("doi"))
    expected_pmcid = normalize_pmcid((study.identifiers or {}).get("pmcid"))
    candidate_pmids = {normalize_pmid(x) for x in metadata.get("pmids", [])}
    candidate_dois = {normalize_doi(x) for x in metadata.get("dois", [])}
    candidate_pmcids = {normalize_pmcid(x) for x in metadata.get("pmcids", [])}
    candidate_pmids.discard(None)
    candidate_dois.discard(None)
    candidate_pmcids.discard(None)

    conflicts: list[str] = []
    allow_header_extras = metadata.get("identifier_scope") == "unstructured_header"
    if (expected_pmid and candidate_pmids and
            (expected_pmid not in candidate_pmids or
             (not allow_header_extras and any(
                 value != expected_pmid for value in candidate_pmids)))):
        conflicts.append("pmid")
    if (expected_doi and candidate_dois and
            (expected_doi not in candidate_dois or
             (not allow_header_extras and any(
                 value != expected_doi for value in candidate_dois)))):
        conflicts.append("doi")
    if expected_pmcid and any(value != expected_pmcid for value in candidate_pmcids):
        conflicts.append("pmcid")
    linked_pmcid = normalize_pmcid(candidate_pmcid)
    if linked_pmcid and any(value != linked_pmcid for value in candidate_pmcids):
        conflicts.append("resolver_pmcid")

    exact = []
    if expected_pmid and expected_pmid in candidate_pmids:
        exact.append("pmid")
    if expected_doi and expected_doi in candidate_dois:
        exact.append("doi")
    if expected_pmcid and expected_pmcid in candidate_pmcids:
        exact.append("pmcid")
    similarity = title_similarity(study.title, metadata.get("title"))
    header_coverage = title_header_coverage(study.title, metadata.get("header_text"))
    if similarity is not None and similarity < 0.50:
        conflicts.append("title")
    if automated and header_coverage is not None and header_coverage < 0.50:
        conflicts.append("title_header")

    validation_error = None
    if metadata.get("parse_error"):
        validation_error = metadata.get("parse_error")
        disposition, allowed = "invalid_fulltext", False
    elif metadata.get("has_body_content") is False:
        validation_error = "missing_body_content"
        disposition, allowed = "invalid_fulltext", False
    elif confirmed:
        disposition, allowed = "identity_verified" if exact and not conflicts else "local_user_attested", True
    elif conflicts:
        disposition, allowed = "identity_mismatch", False
    elif exact:
        disposition, allowed = "identity_verified", True
    elif automated:
        disposition, allowed = "identity_ambiguous", False
    else:
        # A file deliberately named for the study by the user is an explicit
        # attestation, but any identifier conflict above still blocks it.
        disposition, allowed = "local_user_attested", True

    return {
        "disposition": disposition,
        "extraction_allowed": allowed,
        "automated": automated,
        "requested": {"pmid": expected_pmid, "doi": expected_doi,
                      "pmcid": expected_pmcid, "title": study.title},
        "candidate": {"pmids": sorted(candidate_pmids),
                      "dois": sorted(candidate_dois),
                      "pmcids": sorted(candidate_pmcids),
                      "title": metadata.get("title"),
                      "resolver_pmcid": linked_pmcid},
        "exact_identifier_matches": exact,
        "conflicts": sorted(set(conflicts)),
        "title_similarity": similarity,
        "title_header_coverage": header_coverage,
        "error": validation_error,
    }
