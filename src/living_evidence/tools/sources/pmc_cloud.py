"""Licensed PDF/text discovery in the public PMC Article Dataset S3 bucket."""
from __future__ import annotations

import json
import time
import urllib.parse
import xml.etree.ElementTree as ET
from collections.abc import Callable
from typing import Any

from living_evidence.tools.sources import doi_oa
from living_evidence.tools.sources.fulltext_identity import normalize_doi, normalize_pmid

_BUCKET = "https://pmc-oa-opendata.s3.amazonaws.com"


def _default_fetch(url: str) -> bytes:
    """Use the shared bounded-time HTTP transport."""
    return doi_oa._default_fetch(url)


def _pmcid(value: str | None) -> str | None:
    digits = "".join(character for character in str(value or "") if character.isdigit())
    return f"PMC{digits}" if digits else None


def _prefixes(raw: bytes, requested: str) -> list[str]:
    root = ET.fromstring(raw)
    found = []
    for element in root.iter():
        if element.tag.split("}")[-1] != "Prefix" or not element.text:
            continue
        prefix = element.text.strip()
        if prefix.startswith(requested + ".") and prefix.endswith("/"):
            found.append(prefix)
    return sorted(set(found))


def _metadata(raw: bytes) -> dict[str, Any]:
    value = json.loads(raw)
    if not isinstance(value, dict):
        raise ValueError("PMC Cloud metadata must be a JSON object")
    return value


def discover(pmcid: str, *, pmid: str | None = None, doi: str | None = None,
             fetch: Callable[[str], bytes] = _default_fetch,
             attempts: int = 3, sleep=time.sleep) -> dict[str, Any]:
    """Return licensed article-file candidates for an exact PMC identifier."""
    requested = _pmcid(pmcid)
    if not requested:
        return {"disposition": "not_found", "pmcid": None}
    query = urllib.parse.urlencode({
        "list-type": "2", "prefix": requested + ".", "delimiter": "/"})
    lookup_url = f"{_BUCKET}/?{query}"
    try:
        prefixes = doi_oa._retry(
            fetch, lookup_url, attempts=attempts, sleep=sleep,
            parse=lambda raw: _prefixes(raw, requested))
    except doi_oa.DoiOaNotFound:
        return {"disposition": "not_found", "pmcid": requested,
                "lookup_url": lookup_url}
    if not prefixes:
        return {"disposition": "not_found", "pmcid": requested,
                "lookup_url": lookup_url}

    requested_pmid = normalize_pmid(pmid)
    requested_doi = normalize_doi(doi)
    candidates: list[dict[str, Any]] = []
    metadata_rows: list[dict[str, Any]] = []
    saw_ambiguous = saw_identity_mismatch = saw_tdm = False
    tdm_candidates: list[dict[str, Any]] = []
    for prefix in prefixes:
        version_id = prefix.rstrip("/")
        metadata_url = f"{_BUCKET}/metadata/{version_id}.json"
        try:
            row = doi_oa._retry(
                fetch, metadata_url, attempts=attempts, sleep=sleep,
                parse=_metadata)
        except doi_oa.DoiOaNotFound:
            continue
        returned_pmcid = _pmcid(row.get("pmcid"))
        returned_pmid = normalize_pmid(row.get("pmid"))
        returned_doi = normalize_doi(row.get("doi"))
        identity_conflicts = []
        if returned_pmcid != requested:
            identity_conflicts.append("pmcid")
        if requested_pmid and returned_pmid and requested_pmid != returned_pmid:
            identity_conflicts.append("pmid")
        if requested_doi and returned_doi and requested_doi != returned_doi:
            identity_conflicts.append("doi")
        audit = {
            "version_id": version_id, "metadata_url": metadata_url,
            "pmcid": returned_pmcid, "pmid": returned_pmid,
            "doi": returned_doi, "title": row.get("title"),
            "license": row.get("license_code"),
            "is_manuscript": row.get("is_manuscript"),
            "is_pmc_openaccess": row.get("is_pmc_openaccess"),
            "identity_conflicts": identity_conflicts,
        }
        metadata_rows.append(audit)
        if identity_conflicts:
            saw_identity_mismatch = True
            continue
        license_name = row.get("license_code")
        if str(license_name or "").strip().upper() == "TDM":
            saw_tdm = True
            for file_type in ("text", "xml"):
                source_url = row.get(f"{file_type}_url")
                if (source_url and
                        urllib.parse.urlparse(str(source_url)).scheme.lower()
                        in {"http", "https"}):
                    tdm_candidates.append({
                        **audit, "file_type": file_type,
                        "source_url": str(source_url),
                        "use_restriction": "text_mining_only",
                        "redistribution_allowed": False,
                    })
            continue
        if not doi_oa._license_is_explicitly_open(license_name):
            saw_ambiguous = True
            continue
        for file_type in ("pdf", "text"):
            source_url = row.get(f"{file_type}_url")
            if not source_url:
                continue
            if urllib.parse.urlparse(str(source_url)).scheme.lower() not in {"http", "https"}:
                continue
            candidates.append({
                **audit, "file_type": file_type, "source_url": str(source_url),
            })

    if candidates:
        candidates.sort(key=lambda row: (
            row["file_type"] != "pdf",
            str(row.get("is_manuscript") or "").lower() in {"yes", "true", "1"},
            row["version_id"],
        ))
        return {"disposition": "pmc_cloud_candidate", "pmcid": requested,
                "lookup_url": lookup_url, "candidates": candidates,
                "metadata": metadata_rows}
    if saw_identity_mismatch:
        return {"disposition": "identity_mismatch", "pmcid": requested,
                "lookup_url": lookup_url, "metadata": metadata_rows}
    if saw_tdm:
        return {"disposition": "tdm_only", "pmcid": requested,
                "lookup_url": lookup_url, "candidates": tdm_candidates,
                "metadata": metadata_rows,
                "redistribution_allowed": False}
    if saw_ambiguous:
        return {"disposition": "license_ambiguous", "pmcid": requested,
                "lookup_url": lookup_url, "metadata": metadata_rows}
    return {"disposition": "not_found", "pmcid": requested,
            "lookup_url": lookup_url, "metadata": metadata_rows}
