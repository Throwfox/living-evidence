"""The figure and table images of a PMC article.

`jats_images` lists the images the article's JATS XML names: every figure, and
every table that exists only as a picture. `open_version` and `fetch_image` get
them from the public PMC Article Dataset bucket, the one `pmc_cloud` already
reads, under the same licence rule: an article is used only when its licence is
explicitly open or allows text mining.
"""
from __future__ import annotations

import json
import time
import urllib.parse
import xml.etree.ElementTree as ET
from collections.abc import Callable
from typing import Any

from living_evidence.tools.sources import doi_oa, pmc, pmc_cloud

_XLINK_HREF = "{http://www.w3.org/1999/xlink}href"
_IMAGE_SUFFIXES = (".jpg", ".jpeg", ".png", ".gif")
_MEDIA_TYPES = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".gif": "image/gif"}


def _text(parent, name: str) -> str:
    for child in parent.iter():
        if pmc._localname(child.tag) == name:
            return pmc._norm(child)
    return ""


def jats_images(xml_bytes: bytes) -> dict[str, Any]:
    """{"pmcid", "version_id", "images": [{"kind", "label", "caption", "href"}]}.

    kind is "figure" or "table"; a table is listed only when it has no rows in
    the XML, so its content can be read from nowhere else."""
    root = ET.fromstring(xml_bytes)
    ids: dict[str, str] = {}
    for element in root.iter():
        if pmc._localname(element.tag) == "article-id" and element.text:
            ids.setdefault(str(element.get("pub-id-type") or ""), element.text.strip())
    pmcid = pmc_cloud._pmcid(ids.get("pmcid") or ids.get("pmc") or ids.get("pmcaid"))
    version = ids.get("pmcid-ver")
    images: list[dict[str, str]] = []
    seen: set[str] = set()
    for element in root.iter():
        tag = pmc._localname(element.tag)
        if tag not in ("fig", "table-wrap"):
            continue
        if tag == "table-wrap" and any(pmc._localname(d.tag) == "table" for d in element.iter()):
            continue
        for graphic in element.iter():
            href = graphic.get(_XLINK_HREF) if pmc._localname(graphic.tag) == "graphic" else None
            if not href or href in seen:
                continue
            seen.add(href)
            images.append({"kind": "figure" if tag == "fig" else "table",
                           "label": _text(element, "label"), "caption": _text(element, "caption"),
                           "href": href})
    return {"pmcid": pmcid, "version_id": version if version and pmcid and version.startswith(pmcid + ".") else None,
            "pmid": ids.get("pmid"), "doi": ids.get("doi"), "images": images}


def open_version(pmcid: str, version_id: str | None, *,
                 fetch: Callable[[str], bytes] = doi_oa._default_fetch,
                 attempts: int = 3, sleep=time.sleep) -> dict[str, Any]:
    """Which copy of the article in the bucket may be read, and under what licence.

    Returns {"allowed", "version_id", "license", "reason"}."""
    requested = pmc_cloud._pmcid(pmcid)
    if not requested:
        return {"allowed": False, "version_id": None, "license": None, "reason": "the article has no PMC id"}
    versions = [version_id] if version_id else []
    if not versions:
        query = urllib.parse.urlencode({"list-type": "2", "prefix": requested + ".", "delimiter": "/"})
        try:
            prefixes = doi_oa._retry(fetch, f"{pmc_cloud._BUCKET}/?{query}", attempts=attempts, sleep=sleep,
                                     parse=lambda raw: pmc_cloud._prefixes(raw, requested))
        except (doi_oa.DoiOaNotFound, OSError, ValueError) as exc:
            return {"allowed": False, "version_id": None, "license": None,
                    "reason": f"the PMC bucket could not be listed: {exc}"[:200]}
        versions = [prefix.rstrip("/") for prefix in reversed(prefixes)]       # newest first
    if not versions:
        return {"allowed": False, "version_id": None, "license": None, "reason": "the article is not in the PMC bucket"}
    last = "no metadata for the article in the PMC bucket"
    for version in versions:
        try:
            row = doi_oa._retry(fetch, f"{pmc_cloud._BUCKET}/metadata/{version}.json", attempts=attempts,
                                sleep=sleep, parse=lambda raw: json.loads(raw))
        except (doi_oa.DoiOaNotFound, OSError, ValueError) as exc:
            last = f"no metadata for {version}: {exc}"[:200]
            continue
        if not isinstance(row, dict) or pmc_cloud._pmcid(row.get("pmcid")) != requested:
            last = f"the metadata of {version} names another article"
            continue
        licence = str(row.get("license_code") or "").strip()
        if doi_oa._license_is_explicitly_open(licence) or licence.upper() == "TDM":
            return {"allowed": True, "version_id": version, "license": licence, "reason": ""}
        last = f"the licence ({licence or 'not stated'}) does not allow reading the images"
        return {"allowed": False, "version_id": version, "license": licence, "reason": last}
    return {"allowed": False, "version_id": None, "license": None, "reason": last}


def fetch_image(version_id: str, href: str, *,
                fetch: Callable[[str], bytes] = doi_oa._default_fetch) -> tuple[bytes, str, str]:
    """(bytes, file name, media type) of one image named in the JATS.

    JATS may name an image with or without its file extension."""
    name = href.rsplit("/", 1)[-1]
    names = [name] if name.lower().endswith(_IMAGE_SUFFIXES) else [name + suffix for suffix in _IMAGE_SUFFIXES]
    error: Exception | None = None
    for candidate in names:
        url = f"{pmc_cloud._BUCKET}/{version_id}/{urllib.parse.quote(candidate)}"
        try:
            raw = fetch(url)
        except Exception as exc:                # the next spelling may exist
            error = exc
            continue
        if raw:
            suffix = "." + candidate.rsplit(".", 1)[-1].lower()
            return raw, candidate, _MEDIA_TYPES.get(suffix, "image/jpeg")
    raise doi_oa.DoiOaNotFound(f"image {name} not found for {version_id}: {error}")
