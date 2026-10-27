import json
import urllib.error
import pytest
from living_evidence.agent.bioportal import BioPortalCrosswalkClient
from living_evidence.tools.normalize.crosswalk import (
    CrosswalkClient, CrosswalkNotConfigured, CrosswalkUnreachable,
)

_CANNED = {"collection": [
    {"@id": "http://purl.bioontology.org/ontology/RXNORM/1991302",
     "prefLabel": "semaglutide",
     "links": {"ontology": "https://data.bioontology.org/ontologies/RXNORM"}},
    {"@id": "http://purl.bioontology.org/ontology/RXNORM/9999",
     "prefLabel": "semaglutide (lower rank)",
     "links": {"ontology": "https://data.bioontology.org/ontologies/RXNORM"}},
    {"@id": "http://purl.bioontology.org/ontology/ATC/A10BJ06",
     "prefLabel": "semaglutide",
     "links": {"ontology": "https://data.bioontology.org/ontologies/ATC"}},
    {"@id": "http://purl.bioontology.org/ontology/MEDDRA/123",
     "prefLabel": "noise",
     "links": {"ontology": "https://data.bioontology.org/ontologies/MEDDRA"}},
]}


def test_is_client_and_parses_top_hit_per_ontology():
    seen = {}
    def fetch(url, headers):
        seen["url"] = url; seen["headers"] = headers
        return json.dumps(_CANNED).encode()
    c = BioPortalCrosswalkClient("KEY", fetch=fetch)
    assert isinstance(c, CrosswalkClient)
    out = c.lookup("semaglutide", ("RXNORM", "ATC"))
    assert out == {"RXNORM": "1991302", "ATC": "A10BJ06"}   # top RXNORM hit; MEDDRA not requested
    # apikey in Authorization header, not the URL
    assert "KEY" not in seen["url"]
    assert seen["headers"]["Authorization"] == "apikey token=KEY"


def test_exact_search_returns_review_evidence_and_sets_exact_parameter():
    seen = {}
    payload = {"collection": [{
        "@id": "http://purl.bioontology.org/ontology/SNOMEDCT/73211009",
        "prefLabel": "Diabetes mellitus",
        "synonym": ["Diabetes"],
        "definition": ["A metabolic disorder."],
        "notation": ["73211009"],
        "cui": ["C0011849"],
        "semanticType": ["T047"],
        "obsolete": False,
        "links": {"ontology": "https://data.bioontology.org/ontologies/SNOMEDCT"},
    }]}

    def fetch(url, headers):
        seen["url"] = url
        return json.dumps(payload).encode()

    c = BioPortalCrosswalkClient("KEY", fetch=fetch)
    out = c.search("Diabetes mellitus", ("SNOMEDCT",), require_exact_match=True)
    assert len(out) == 1
    assert out[0]["ontology"] == "SNOMEDCT"
    assert out[0]["code"] == "73211009"
    assert out[0]["pref_label"] == "Diabetes mellitus"
    assert out[0]["synonyms"] == ["Diabetes"]
    assert "require_exact_match=true" in seen["url"]
    assert "include=" in seen["url"]


def test_get_concept_dereferences_verified_identifier():
    seen = {}
    payload = {
        "@id": "http://purl.bioontology.org/ontology/SNOMEDCT/271075006",
        "prefLabel": "Urine albumin/creatinine ratio measurement",
        "synonym": ["Urine albumin/creatinine ratio"],
        "cui": ["C0455271"],
    }

    def fetch(url, headers):
        seen["url"] = url
        seen["headers"] = headers
        return json.dumps(payload).encode()

    c = BioPortalCrosswalkClient("KEY", fetch=fetch)
    out = c.get_concept("SNOMEDCT", "271075006")
    assert out["code"] == "271075006"
    assert out["pref_label"] == "Urine albumin/creatinine ratio measurement"
    assert out["synonyms"] == ["Urine albumin/creatinine ratio"]
    assert "/ontologies/SNOMEDCT/classes/" in seen["url"]
    assert "271075006" in seen["url"]
    assert "KEY" not in seen["url"]
    assert seen["headers"]["Authorization"] == "apikey token=KEY"


def test_get_concept_treats_missing_verified_identifier_as_not_found():
    def fetch(url, headers):
        raise urllib.error.HTTPError(url, 404, "not found", {}, None)

    c = BioPortalCrosswalkClient("KEY", fetch=fetch)
    assert c.get_concept("SNOMEDCT", "missing") is None


def test_transport_error_raises_unreachable():
    def boom(url, headers):
        raise OSError("down")
    c = BioPortalCrosswalkClient("KEY", fetch=boom)
    with pytest.raises(CrosswalkUnreachable):
        c.lookup("x", ("RXNORM",))


def test_bad_json_raises_unreachable():
    c = BioPortalCrosswalkClient("KEY", fetch=lambda u, h: b"not json {")
    with pytest.raises(CrosswalkUnreachable):
        c.lookup("x", ("RXNORM",))


def test_template_placeholder_is_not_reported_as_transport_outage():
    c = BioPortalCrosswalkClient("REPLACE_ME", fetch=lambda *_: pytest.fail(
        "placeholder credentials must not trigger a network request"))
    with pytest.raises(CrosswalkNotConfigured):
        c.lookup("x", ("RXNORM",))


def test_valid_json_with_wrong_shape_raises_unreachable():
    c = BioPortalCrosswalkClient("KEY", fetch=lambda u, h: b"[]")
    with pytest.raises(CrosswalkUnreachable):
        c.lookup("x", ("RXNORM",))


@pytest.mark.parametrize("payload", [
    {},
    {"collection": {}},
    {"collection": ["not-an-object"]},
])
def test_malformed_collection_is_not_misreported_as_valid_no_match(payload):
    c = BioPortalCrosswalkClient(
        "KEY", fetch=lambda u, h: json.dumps(payload).encode())
    with pytest.raises(CrosswalkUnreachable):
        c.lookup("x", ("RXNORM",))
