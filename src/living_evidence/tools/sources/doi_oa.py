"""DOI-based open-access discovery through the Unpaywall v2 API."""
from __future__ import annotations

import ipaddress
import json
import re
import socket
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


class DoiOaInvalidSourceUrl(RuntimeError):
    """A source URL is malformed or targets a non-public resource; do not retry."""


def _public_address(value: str) -> bool:
    address = ipaddress.ip_address(value)
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        address = address.ipv4_mapped
    return address.is_global and not address.is_multicast


def validate_source_url(url: str, *, resolve_dns: bool = False) -> None:
    """Reject non-public HTTP targets without rewriting an advertised URL.

    The static check runs even for injected fetchers, without DNS or network.
    The production transport also checks resolved addresses and every redirect.
    An injected bytes-only fetcher must enforce its own redirect policy.
    """
    if not isinstance(url, str) or not url or any(
            ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in url) or "\\" in url:
        raise DoiOaInvalidSourceUrl("malformed source URL")
    try:
        parsed = urllib.parse.urlsplit(url)
        host = (parsed.hostname or "").rstrip(".").lower()
        port = parsed.port
    except ValueError as exc:
        raise DoiOaInvalidSourceUrl("malformed source URL") from exc
    if parsed.scheme.lower() not in {"http", "https"}:
        raise DoiOaInvalidSourceUrl("source URL must use HTTP(S)")
    if not host or parsed.username is not None or parsed.password is not None or port == 0:
        raise DoiOaInvalidSourceUrl("source URL has an invalid host, port, or credentials")
    if "%" in host:
        raise DoiOaInvalidSourceUrl("escaped or scoped source host is not allowed")
    try:
        host = host.encode("idna").decode("ascii").rstrip(".")
    except UnicodeError as exc:
        raise DoiOaInvalidSourceUrl("invalid source host") from exc
    try:
        public = _public_address(host)
    except ValueError:
        # libc accepts integer, abbreviated, octal, and hexadecimal IPv4 forms.
        # Reject these ambiguous spellings instead of treating them as DNS names.
        try:
            socket.inet_aton(host)
        except OSError:
            pass
        else:
            raise DoiOaInvalidSourceUrl("non-standard numeric source host is not allowed")
        if ("." not in host or any(host == name or host.endswith("." + name) for name in (
                "localhost", "local", "localdomain", "internal", "home", "home.arpa", "lan")) or
                not all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?", label)
                        for label in host.split("."))):
            raise DoiOaInvalidSourceUrl("source host is not a public DNS name")
    else:
        if not public:
            raise DoiOaInvalidSourceUrl("source address is not public")
    if resolve_dns:
        addresses = socket.getaddrinfo(host, port or (443 if parsed.scheme == "https" else 80),
                                       type=socket.SOCK_STREAM)
        if not addresses or any(not _public_address(item[4][0]) for item in addresses):
            raise DoiOaInvalidSourceUrl("source host resolves to a non-public address")


class _PublicSourceRedirectHandler(urllib.request.HTTPRedirectHandler):
    def http_error_302(self, req, fp, code, msg, headers):
        # urllib rejects some schemes before redirect_request, using a generic
        # HTTPError. Classify those as invalid sources rather than retrying 302.
        location = headers.get("location") or headers.get("uri")
        if location:
            validate_source_url(urllib.parse.urljoin(req.full_url, location))
        return super().http_error_302(req, fp, code, msg, headers)

    http_error_301 = http_error_303 = http_error_307 = http_error_308 = http_error_302

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        validate_source_url(newurl, resolve_dns=True)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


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


class FetchedBytes(bytes):
    """Bytes-compatible response retaining the verified final redirect URL."""

    def __new__(cls, data: bytes, *, final_url: str):
        response = super().__new__(cls, data)
        response.final_url = final_url
        return response


def _default_fetch(url: str) -> bytes:
    validate_source_url(url, resolve_dns=True)
    request = urllib.request.Request(  # noqa: S310
        url, headers={
            "User-Agent": "LivingEvidence/1.0 (research full-text resolver)",
            "Accept": "text/html,application/pdf;q=0.9,*/*;q=0.8",
        })
    opener = urllib.request.build_opener(_PublicSourceRedirectHandler())
    with opener.open(request, timeout=30) as response:  # noqa: S310
        final_url = response.geturl()
        validate_source_url(final_url, resolve_dns=True)
        return FetchedBytes(response.read(), final_url=final_url)


class _LandingPdfParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.links: list[str] = []
        self.typed_pdf_links: list[str] = []
        self.base_href: str | None = None

    def handle_starttag(self, tag: str, attrs) -> None:
        values = {str(key).lower(): value for key, value in attrs if value is not None}
        if tag.lower() == "base" and self.base_href is None and "href" in values:
            self.base_href = values["href"]
        if tag.lower() == "meta" and values.get("name", "").lower() == "citation_pdf_url":
            if values.get("content"):
                self.links.append(values["content"])
        if tag.lower() == "link" and values.get("href"):
            if values.get("type", "").split(";", 1)[0].strip().lower() == "application/pdf":
                # Repository bitstream/download URLs often have no extension.
                # The explicit MIME declaration is stronger than a suffix hint.
                self.typed_pdf_links.append(values["href"])
            elif ("alternate" in values.get("rel", "").lower() and
                  values["href"].lower().split("?")[0].endswith(".pdf")):
                self.links.append(values["href"])
        if tag.lower() == "a" and values.get("href", "").lower().split("?")[0].endswith(".pdf"):
            self.links.append(values["href"])


def pdf_urls_from_landing(raw: bytes, landing_url: str, *,
                          rejected: list[dict] | None = None) -> list[str]:
    """Extract public HTTP(S) PDF links; optionally collect rejected URL reasons."""
    parser = _LandingPdfParser()
    parser.feed(raw.decode("utf-8", "replace"))
    document_url = getattr(raw, "final_url", None) or landing_url
    try:
        validate_source_url(document_url)
    except DoiOaInvalidSourceUrl as exc:
        if rejected is not None:
            rejected.append({"url": document_url, "error": str(exc)})
        return []
    try:
        base_url = (urllib.parse.urljoin(document_url, parser.base_href)
                    if parser.base_href is not None else document_url)
    except ValueError as exc:
        if rejected is not None:
            rejected.append({"url": parser.base_href, "error": str(exc)})
        return []
    result: list[str] = []
    for value in [*parser.typed_pdf_links, *parser.links]:
        resolved = None
        try:
            resolved = urllib.parse.urljoin(base_url, value)
            validate_source_url(resolved)
        except (DoiOaInvalidSourceUrl, ValueError) as exc:
            record = {"url": resolved if resolved is not None else value, "error": str(exc)}
            if rejected is not None and record not in rejected:
                rejected.append(record)
            continue
        if resolved not in result:
            result.append(resolved)
    return result[:32]


def _retry(fetch: Callable[[str], bytes], url: str, *, attempts: int,
           sleep: Callable[[float], None], parse=None):
    validate_source_url(url)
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
    invalid_source_urls: list[dict] = []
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
            if not landing_url:
                continue
            try:
                validate_source_url(str(landing_url))
            except DoiOaInvalidSourceUrl as exc:
                saw_invalid_url = True
                invalid_source_urls.append({"url": str(landing_url), "error": str(exc)})
                continue
            if str(landing_url) not in seen_landing_urls:
                seen_landing_urls.add(str(landing_url))
                landing_candidates.append({
                    "landing_url": str(landing_url),
                    "license": license_name,
                    "host_type": location.get("host_type"),
                    "version": location.get("version"),
                })
            continue
        try:
            validate_source_url(str(pdf_url))
        except DoiOaInvalidSourceUrl as exc:
            saw_invalid_url = True
            invalid_source_urls.append({"url": str(pdf_url), "error": str(exc)})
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
    if invalid_source_urls:
        base["invalid_source_urls"] = invalid_source_urls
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
