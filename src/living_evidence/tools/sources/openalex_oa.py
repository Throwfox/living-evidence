"""DOI-based open-access discovery through the OpenAlex Works API."""
from __future__ import annotations

import json
import time
import urllib.parse
from collections.abc import Callable
from typing import Any

from living_evidence.tools.sources import doi_oa
from living_evidence.tools.sources.fulltext_identity import normalize_doi

_API = "https://api.openalex.org/works"


def _parse_metadata(raw: bytes) -> dict[str, Any]:
    value = json.loads(raw)
    if not isinstance(value, dict):
        raise ValueError("OpenAlex response must be a JSON object")
    locations = value.get("locations")
    if locations is not None and (
            not isinstance(locations, list) or
            any(not isinstance(item, dict) for item in locations)):
        raise ValueError("OpenAlex locations must be a list of objects")
    return value


def discover(doi: str, email: str, *,
             fetch: Callable[[str], bytes] = doi_oa._default_fetch,
             attempts: int = 3, sleep=time.sleep) -> dict[str, Any]:
    """Return every exact-DOI, explicitly licensed OpenAlex PDF location."""
    requested = normalize_doi(doi)
    if not requested:
        return {"disposition": "not_found", "doi": None}
    work_id = "https://doi.org/" + requested
    endpoint = f"{_API}/{urllib.parse.quote(work_id, safe=':/')}"
    params = {"select": "id,doi,display_name,locations,locations_count"}
    if (email or "").strip():
        params["mailto"] = email.strip()
    url = endpoint + "?" + urllib.parse.urlencode(params)
    try:
        payload = doi_oa._retry(
            fetch, url, attempts=attempts, sleep=sleep, parse=_parse_metadata)
    except doi_oa.DoiOaNotFound:
        return {"disposition": "not_found", "doi": requested,
                "lookup_url": endpoint}
    except doi_oa.DoiOaAccessDenied:
        return {"disposition": "access_denied", "doi": requested,
                "lookup_url": endpoint}

    returned = normalize_doi(payload.get("doi"))
    base = {
        "doi": requested,
        "returned_doi": returned,
        "lookup_url": endpoint,
        "openalex_id": payload.get("id"),
        "title": payload.get("display_name"),
        "locations_count": payload.get("locations_count"),
    }
    if returned != requested:
        return {**base, "disposition": "identity_mismatch"}

    candidates: list[dict[str, Any]] = []
    landing_candidates: list[dict[str, Any]] = []
    seen_pdf: set[str] = set()
    seen_landing: set[str] = set()
    invalid_source_urls: list[dict] = []
    saw_oa = saw_ambiguous = saw_invalid = False
    for location in payload.get("locations") or []:
        if location.get("is_oa") is not True:
            continue
        saw_oa = True
        license_name = location.get("license")
        if not doi_oa._license_is_explicitly_open(license_name):
            saw_ambiguous = True
            continue
        source = location.get("source") if isinstance(location.get("source"), dict) else {}
        common = {
            "license": license_name,
            "version": location.get("version"),
            "host_type": source.get("type"),
            "host_name": source.get("display_name"),
            "openalex_location_id": location.get("id"),
        }
        pdf_url = location.get("pdf_url")
        landing_url = location.get("landing_page_url")
        if pdf_url:
            pdf_url = str(pdf_url)
            try:
                doi_oa.validate_source_url(pdf_url)
            except doi_oa.DoiOaInvalidSourceUrl as exc:
                saw_invalid = True
                invalid_source_urls.append({"url": pdf_url, "error": str(exc)})
                continue
            if pdf_url not in seen_pdf:
                seen_pdf.add(pdf_url)
                candidates.append({
                    **common, "pdf_url": pdf_url,
                    "landing_url": landing_url,
                })
        elif landing_url:
            try:
                doi_oa.validate_source_url(str(landing_url))
            except doi_oa.DoiOaInvalidSourceUrl as exc:
                saw_invalid = True
                invalid_source_urls.append({"url": str(landing_url), "error": str(exc)})
                continue
            if str(landing_url) not in seen_landing:
                seen_landing.add(str(landing_url))
                landing_candidates.append({
                    **common, "landing_url": str(landing_url),
                })

    if invalid_source_urls:
        base["invalid_source_urls"] = invalid_source_urls
    if candidates:
        return {**base, "disposition": "openalex_oa_candidate",
                **candidates[0], "candidates": candidates,
                "landing_candidates": landing_candidates}
    if landing_candidates:
        return {**base, "disposition": "oa_landing_only",
                "landing_candidates": landing_candidates}
    if saw_ambiguous:
        return {**base, "disposition": "license_ambiguous"}
    if saw_invalid:
        return {**base, "disposition": "invalid_source_url"}
    return {**base, "disposition": "not_found" if saw_oa else "closed_access"}
