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
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable

from living_evidence.tools.normalize.crosswalk import (
    CrosswalkNotConfigured, CrosswalkUnreachable,
)

_SEARCH = "https://data.bioontology.org/search"
_ONTOLOGIES = "https://data.bioontology.org/ontologies"
_PLACEHOLDER_KEYS = {"replace_me", "changeme", "your_api_key", "bioportal_api_key"}


def is_configured_api_key(value: str | None) -> bool:
    """Return false for missing and known template placeholder credentials."""
    return bool(value and value.strip()
                and value.strip().casefold() not in _PLACEHOLDER_KEYS)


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


def _concept_evidence(item: dict, ontology: str | None = None) -> dict | None:
    """Convert a BioPortal class payload to the shared evidence shape."""
    ont = ontology or _acronym((item.get("links") or {}).get("ontology"))
    code = _code_from_id(item.get("@id"))
    if not ont or not code:
        return None
    return {
        "ontology": ont.upper(),
        "code": code,
        "id": item.get("@id"),
        "pref_label": item.get("prefLabel"),
        "synonyms": item.get("synonym") or [],
        "definitions": item.get("definition") or [],
        "notation": item.get("notation"),
        "cui": item.get("cui") or [],
        "semantic_types": item.get("semanticType") or [],
        "obsolete": bool(item.get("obsolete", False)),
    }


class BioPortalCrosswalkClient:
    def __init__(self, api_key: str,
                 fetch: Callable[[str, dict], bytes] = _default_fetch,
                 pagesize: int = 20):
        self._api_key = api_key
        self._fetch = fetch
        self._pagesize = pagesize

    @property
    def configured(self) -> bool:
        """Return credential state without exposing the credential itself.

        Cache and audit identities use this boolean so a fallback decision made
        while BioPortal was not configured cannot suppress a later live lookup.
        """
        return is_configured_api_key(self._api_key)

    def lookup(self, term: str, ontologies) -> dict[str, str]:
        evidence = self.search(term, ontologies)
        out: dict[str, str] = {}
        for item in evidence:
            ont = item["ontology"]
            code = item["code"]
            if ont not in out:
                out[ont] = code
        return out

    def search(self, term: str, ontologies, *, require_exact_match: bool = False,
               pagesize: int | None = None) -> list[dict]:
        """Return auditable BioPortal concept evidence for ``term``.

        The result preserves preferred labels, synonyms, definitions, ontology
        acronyms, and API-verified identifiers.  ``lookup`` remains the compact
        crosswalk interface used by normalization; vocabulary-review workflows
        use this richer method to distinguish exact matches from related hits.
        """
        if not is_configured_api_key(self._api_key):
            raise CrosswalkNotConfigured("bioportal api key is not configured")
        want = [o.upper() for o in ontologies]      # acronyms are uppercase
        params = {"q": term, "ontologies": ",".join(want),
                  "suggest": "false",
                  "require_exact_match": "true" if require_exact_match else "false",
                  "include": "prefLabel,synonym,definition,notation,cui,semanticType",
                  "pagesize": str(pagesize or self._pagesize)}
        url = f"{_SEARCH}?{urllib.parse.urlencode(params)}"
        headers = {"Authorization": f"apikey token={self._api_key}",
                   "Accept": "application/json"}
        try:
            raw = self._fetch(url, headers)
            data = json.loads(raw)
            if not isinstance(data, dict):
                raise ValueError("BioPortal response root is not an object")
        except (OSError, ValueError) as exc:
            raise CrosswalkUnreachable(f"bioportal error: {exc}") from exc
        out: list[dict] = []
        try:
            collection = data["collection"]
            if not isinstance(collection, list):
                raise TypeError("BioPortal collection is not an array")
            for item in collection:
                if not isinstance(item, dict):
                    raise TypeError("BioPortal collection item is not an object")
                ont = _acronym((item.get("links") or {}).get("ontology"))
                if ont is None or ont not in want:
                    continue
                evidence = _concept_evidence(item, ont)
                if evidence:
                    out.append(evidence)
        except (AttributeError, KeyError, TypeError) as exc:
            raise CrosswalkUnreachable(f"bioportal response shape error: {exc}") from exc
        return out

    def get_concept(self, ontology: str, code: str) -> dict | None:
        """Return metadata for an API-verified ontology/code pair.

        Vocabulary-review enrichment uses this endpoint to re-evaluate concepts
        already returned by an earlier broad search.  The method does not infer
        identifiers; it only dereferences the supplied BioPortal identifier.
        """
        if not is_configured_api_key(self._api_key):
            raise CrosswalkNotConfigured("bioportal api key is not configured")
        ont = str(ontology or "").upper().strip()
        value = str(code or "").strip()
        if not ont or not value:
            return None
        at_id = f"http://purl.bioontology.org/ontology/{ont}/{value}"
        encoded_id = urllib.parse.quote(at_id, safe="")
        params = {
            "include": "prefLabel,synonym,definition,notation,cui,semanticType",
        }
        url = f"{_ONTOLOGIES}/{urllib.parse.quote(ont, safe='')}/classes/{encoded_id}?{urllib.parse.urlencode(params)}"
        headers = {"Authorization": f"apikey token={self._api_key}",
                   "Accept": "application/json"}
        try:
            raw = self._fetch(url, headers)
            data = json.loads(raw)
            if not isinstance(data, dict):
                raise ValueError("BioPortal concept response root is not an object")
            return _concept_evidence(data, ont)
        except urllib.error.HTTPError as exc:
            if exc.code in {404, 410}:
                return None
            raise CrosswalkUnreachable(f"bioportal concept error: {exc}") from exc
        except (OSError, ValueError, TypeError) as exc:
            raise CrosswalkUnreachable(f"bioportal concept error: {exc}") from exc
