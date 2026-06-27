"""Regex extractors for PMID, DOI, NBK IDs, and ISBN."""
from __future__ import annotations

import re
from typing import Optional

PMID_RE = re.compile(r"(?:pmid[:\s]*)?(\d{4,9})", re.IGNORECASE)
PMID_URL_RE = re.compile(r"pubmed\.ncbi\.nlm\.nih\.gov/(\d+)", re.IGNORECASE)
DOI_RE = re.compile(r"\b(10\.\d{4,9}/[^\s\]\)\}>,]+)", re.IGNORECASE)
NBK_RE = re.compile(r"\b(NBK\d+)\b", re.IGNORECASE)
ISBN13_RE = re.compile(r"\b(97[89](?:[\s\-]?\d){10})\b")
ISBN10_RE = re.compile(r"\b((?:\d[\s\-]?){9}[\dXx])\b")


def extract_pmid(text: str) -> Optional[str]:
    if not text:
        return None
    m = PMID_URL_RE.search(text)
    if m:
        return m.group(1)
    # Prefer PMID:NNN format; if absent, accept bare 4–9 digit standalone integer
    explicit = re.search(r"pmid[:\s]+(\d{4,9})", text, re.IGNORECASE)
    if explicit:
        return explicit.group(1)
    stripped = text.strip()
    if stripped.isdigit() and 4 <= len(stripped) <= 9:
        return stripped
    return None


def extract_doi(text: str) -> Optional[str]:
    if not text:
        return None
    m = DOI_RE.search(text)
    if not m:
        return None
    doi = m.group(1).rstrip(".,;)]}>")
    return doi


def extract_nbk_id(text: str) -> Optional[str]:
    if not text:
        return None
    m = NBK_RE.search(text)
    return m.group(1).upper() if m else None


def extract_isbn(text: str) -> Optional[str]:
    if not text:
        return None
    m = ISBN13_RE.search(text)
    if m:
        return re.sub(r"[\s\-]", "", m.group(1))
    m = ISBN10_RE.search(text)
    if m:
        candidate = re.sub(r"[\s\-]", "", m.group(1)).upper()
        # Disambiguate from arbitrary 10-digit numbers: require ISBN keyword nearby OR check digit X
        if "ISBN" in text.upper() or candidate.endswith("X"):
            return candidate
    return None


def extract_all(text: str) -> dict:
    hints: dict = {}
    pmid = extract_pmid(text)
    if pmid:
        hints["pmid"] = pmid
    doi = extract_doi(text)
    if doi:
        hints["doi"] = doi
    nbk = extract_nbk_id(text)
    if nbk:
        hints["nbk_id"] = nbk
    isbn = extract_isbn(text)
    if isbn:
        hints["isbn"] = isbn
    return hints
