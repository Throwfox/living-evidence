"""BioPortal REST crosswalk client (agent/ layer).

Looks up a term against the BioPortal search API and returns the top class's
VERIFIED code per requested ontology. Ids come ONLY from the API response — never
invented. Network via an injected `fetch(url, headers)` so it is testable offline.
Any transport/parse failure raises CrosswalkUnreachable (per-entry fail-soft).

The apikey is sent in the Authorization header (not the URL query) per the
no-secrets-in-URLs convention.
"""
from __future__ import annotations

import json
import urllib.parse
import urllib.request
from collections.abc import Callable

from living_evidence.tools.normalize.crosswalk import CrosswalkUnreachable

_SEARCH = "https://data.bioontology.org/search"


def _default_fetch(url: str, headers: dict[str, str]) -> bytes:
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=30) as resp:  # noqa: S310 (https only)
        return resp.read()


def _acronym(ontology_link: str | None) -> str | None:
    # links.ontology e.g. "https://data.bioontology.org/ontologies/SNOMEDCT"
    if not ontology_link:
        return None
    acr = ontology_link.rstrip("/").rsplit("/", 1)[-1]
    return acr.upper() or None         # uppercase acronym (consistent crosswalk keys)


def _code_from_id(at_id: str | None) -> str | None:
    # "@id" e.g. ".../ontology/RXNORM/1991302" or "http://snomed.info/id/73211009"
    if not at_id:
        return None
    return at_id.rstrip("/").rsplit("/", 1)[-1] or None


class BioPortalCrosswalkClient:
    def __init__(self, api_key: str,
                 fetch: Callable[[str, dict], bytes] = _default_fetch,
                 pagesize: int = 20):
        self._api_key = api_key
        self._fetch = fetch
        self._pagesize = pagesize

    def lookup(self, term: str, ontologies) -> dict[str, str]:
        want = [o.upper() for o in ontologies]      # acronyms are uppercase
        params = {"q": term, "ontologies": ",".join(want),
                  "suggest": "false", "pagesize": str(self._pagesize)}
        url = f"{_SEARCH}?{urllib.parse.urlencode(params)}"
        headers = {"Authorization": f"apikey token={self._api_key}",
                   "Accept": "application/json"}
        try:
            raw = self._fetch(url, headers)
            data = json.loads(raw)
        except (OSError, ValueError) as exc:
            raise CrosswalkUnreachable(f"bioportal error: {exc}") from exc
        out: dict[str, str] = {}
        for item in (data.get("collection") or []):
            if not isinstance(item, dict):
                continue
            ont = _acronym((item.get("links") or {}).get("ontology"))
            if ont is None or ont not in want or ont in out:
                continue                          # first (top-ranked) hit per ontology wins
            code = _code_from_id(item.get("@id"))
            if code:
                out[ont] = code
        return out
