import json
import pytest
from living_evidence.agent.bioportal import BioPortalCrosswalkClient
from living_evidence.tools.normalize.crosswalk import CrosswalkClient, CrosswalkUnreachable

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
