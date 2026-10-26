"""DOI-based open-access discovery through the Unpaywall v2 API."""
from __future__ import annotations

import json
import re
import time
import urllib.parse
import urllib.error
import urllib.request
from html.parser import HTMLParser
from collections.abc import Callable
from typing import Any

from living_evidence.tools.sources.fulltext_identity import normalize_doi

_API = "https://api.unpaywall.org/v2"


class DoiOaTransientError(RuntimeError):
    """The OA metadata or document request failed and can be retried later."""


class DoiOaNotFound(RuntimeError):
    """The exact DOI or selected document URL does not exist."""


class DoiOaAccessDenied(RuntimeError):
    """The publisher permanently refused this automated document request."""


def _parse_metadata(raw: bytes) -> dict[str, Any]:
    value = json.loads(raw)
    if not isinstance(value, dict):
        raise ValueError("Unpaywall response must be a JSON object")
    best = value.get("best_oa_location")
    locations = value.get("oa_locations")
    is_oa = value.get("is_oa")
    if is_oa is not None and not isinstance(is_oa, bool):
        raise ValueError("Unpaywall is_oa must be a boolean or null")
    if best is not None and not isinstance(best, dict):
        raise ValueError("Unpaywall best_oa_location must be an object or null")
    if locations is not None and (
            not isinstance(locations, list) or
            any(not isinstance(item, dict) for item in locations)):
        raise ValueError("Unpaywall oa_locations must be a list of objects")
    return value


def _default_fetch(url: str) -> bytes:
    request = urllib.request.Request(  # noqa: S310
        url, headers={
            "User-Agent": "LivingEvidence/1.0 (research full-text resolver)",
            "Accept": "text/html,application/pdf;q=0.9,*/*;q=0.8",
        })
    with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310
        return response.read()


class _LandingPdfParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.links: list[str] = []

    def handle_starttag(self, tag: str, attrs) -> None:
        values = {str(key).lower(): value for key, value in attrs if value is not None}
        if tag.lower() == "meta" and values.get("name", "").lower() == "citation_pdf_url":
            if values.get("content"):
                self.links.append(values["content"])
        if tag.lower() == "link" and (
                values.get("type", "").lower() == "application/pdf" or
                "alternate" in values.get("rel", "").lower()):
            if values.get("href", "").lower().split("?")[0].endswith(".pdf"):
                self.links.append(values["href"])
        if tag.lower() == "a" and values.get("href", "").lower().split("?")[0].endswith(".pdf"):
            self.links.append(values["href"])


def pdf_urls_from_landing(raw: bytes, landing_url: str) -> list[str]:
    """Extract auditable HTTP(S) PDF links from licensed repository HTML."""
    parser = _LandingPdfParser()
    parser.feed(raw.decode("utf-8", "replace"))
    result: list[str] = []
    for value in parser.links:
        resolved = urllib.parse.urljoin(landing_url, value)
        if (urllib.parse.urlparse(resolved).scheme.lower() in {"http", "https"} and
                resolved not in result):
            result.append(resolved)
    return result[:32]


def _retry(fetch: Callable[[str], bytes], url: str, *, attempts: int,
           sleep: Callable[[float], None], parse=None):
    last: Exception | None = None
    for index in range(attempts):
        try:
            raw = fetch(url)
            return parse(raw) if parse is not None else raw
        except urllib.error.HTTPError as exc:
            if exc.code in {404, 410, 422}:
                raise DoiOaNotFound(f"HTTP {exc.code}") from exc
            if exc.code in {401, 403}:
                raise DoiOaAccessDenied(f"HTTP {exc.code}") from exc
            last = exc
            if index < attempts - 1:
                sleep(0.5 * (2 ** index))
        except (OSError, ValueError) as exc:
            last = exc
            if index < attempts - 1:
                sleep(0.5 * (2 ** index))
    raise DoiOaTransientError(str(last))


def _license_is_explicitly_open(value: str | None) -> bool:
    value = re.sub(r"[\s_]+", "-", str(value or "").strip().lower())
    if value in {"cc0", "public-domain", "public domain", "pd", "odc-by", "odbl"}:
        return True
    bases = ("cc-by", "cc-by-sa", "cc-by-nd", "cc-by-nc",
             "cc-by-nc-sa", "cc-by-nc-nd")
    return any(value == base or re.fullmatch(re.escape(base) + r"-\d+(?:\.\d+)?", value)
               for base in bases)


def discover(doi: str, email: str, *, fetch: Callable[[str], bytes] = _default_fetch,
             attempts: int = 3, sleep: Callable[[float], None] = time.sleep
             ) -> dict[str, Any]:
    """Return an explicit OA disposition and a licensed direct-PDF candidate."""
    requested = normalize_doi(doi)
    if not requested:
        return {"disposition": "not_found", "doi": None}
    if not (email or "").strip():
        return {"disposition": "doi_oa_not_configured", "doi": requested}
    endpoint = f"{_API}/{urllib.parse.quote(requested, safe='')}"
    url = endpoint + "?" + urllib.parse.urlencode({"email": email.strip()})
    try:
        payload = _retry(fetch, url, attempts=attempts, sleep=sleep,
                         parse=_parse_metadata)
    except DoiOaNotFound:
        return {"disposition": "not_found", "doi": requested,
                "lookup_url": endpoint}
    except DoiOaAccessDenied:
        return {"disposition": "access_denied", "doi": requested,
                "lookup_url": endpoint}
    returned = normalize_doi(payload.get("doi"))
    base = {"doi": requested, "returned_doi": returned, "lookup_url": endpoint,
            "title": payload.get("title"), "is_oa": bool(payload.get("is_oa"))}
    if returned != requested:
        return {**base, "disposition": "identity_mismatch"}
    if not payload.get("is_oa"):
        return {**base, "disposition": "closed_access"}

    locations = []
    if isinstance(payload.get("best_oa_location"), dict):
        locations.append(payload["best_oa_location"])
    locations.extend(x for x in (payload.get("oa_locations") or [])
                     if isinstance(x, dict) and x not in locations)
    if not locations:
        return {**base, "disposition": "not_found"}

    candidates: list[dict[str, Any]] = []
    landing_candidates: list[dict[str, Any]] = []
    saw_ambiguous_license = False
    saw_invalid_url = False
    seen_pdf_urls: set[str] = set()
    seen_landing_urls: set[str] = set()
    for location in locations:
        license_name = location.get("license")
        if not _license_is_explicitly_open(license_name):
            saw_ambiguous_license = True
            continue
        pdf_url = location.get("url_for_pdf")
        if not pdf_url and str(location.get("url") or "").lower().split("?")[0].endswith(".pdf"):
            pdf_url = location.get("url")
        landing_url = location.get("url_for_landing_page")
        if not pdf_url:
            if (landing_url and
                    urllib.parse.urlparse(str(landing_url)).scheme.lower()
                    in {"http", "https"} and
                    str(landing_url) not in seen_landing_urls):
                seen_landing_urls.add(str(landing_url))
                landing_candidates.append({
                    "landing_url": str(landing_url),
                    "license": license_name,
                    "host_type": location.get("host_type"),
                    "version": location.get("version"),
                })
            continue
        if urllib.parse.urlparse(str(pdf_url)).scheme.lower() not in {"http", "https"}:
            saw_invalid_url = True
            continue
        pdf_url = str(pdf_url)
        if pdf_url in seen_pdf_urls:
            continue
        seen_pdf_urls.add(pdf_url)
        candidates.append({
            "pdf_url": pdf_url,
            "landing_url": landing_url,
            "license": license_name,
            "host_type": location.get("host_type"),
            "version": location.get("version"),
        })
    if candidates:
        # Retain the historical top-level candidate fields for callers and
        # audit readers while exposing every safe alternative to the resolver.
        return {**base, "disposition": "doi_oa_candidate", **candidates[0],
                "candidates": candidates,
                "landing_candidates": landing_candidates}
    if landing_candidates:
        return {**base, "disposition": "oa_landing_only",
                "landing_candidates": landing_candidates}
    if saw_ambiguous_license:
        return {**base, "disposition": "license_ambiguous"}
    if saw_invalid_url:
        return {**base, "disposition": "invalid_source_url"}
    return {**base, "disposition": "not_found"}


def download_pdf(url: str, *, fetch: Callable[[str], bytes] = _default_fetch,
                 attempts: int = 3,
                 sleep: Callable[[float], None] = time.sleep) -> bytes:
    return _retry(fetch, url, attempts=attempts, sleep=sleep)
