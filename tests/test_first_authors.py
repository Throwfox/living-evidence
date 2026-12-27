"""First authors are looked up once at PubMed and used to name studies."""
import json

import pytest

from living_evidence.tools.dashboard.render import read_model
from living_evidence.tools.extract.results import study_identities
from living_evidence.tools.schema.mdio import write_node
from living_evidence.tools.schema.models import Study, VenueType
from living_evidence.tools.sources.first_authors import FILE, look_up_first_authors, read_first_authors

NAMES = {"1": "<Author><LastName>García-Vega</LastName></Author><Author><LastName>Second</LastName></Author>",
         "2": "<Author><CollectiveName>The Study Group</CollectiveName></Author>", "3": ""}


@pytest.fixture
def project(tmp_path):
    (tmp_path / "studies").mkdir()
    (tmp_path / "claims").mkdir()
    for pmid in NAMES:
        write_node(Study(venue_type=VenueType.peer_reviewed_journal, study_type="primary", study_id=f"s_{pmid}", title=f"T{pmid}", year=2025, identifiers={"pmid": pmid}),
                   tmp_path / "studies" / f"s_{pmid}.json")
    write_node(Study(venue_type=VenueType.peer_reviewed_journal, study_type="primary", study_id="s_x", title="no PMID"), tmp_path / "studies" / "s_x.json")
    return tmp_path


def _pubmed(urls):
    def fetch(url):
        urls.append(url)
        return ("<PubmedArticleSet>" + "".join(
            f"<PubmedArticle><MedlineCitation><PMID>{p}</PMID><Article><AuthorList>{a}</AuthorList></Article>"
            "</MedlineCitation></PubmedArticle>" for p, a in NAMES.items()) + "</PubmedArticleSet>").encode()
    return fetch


def test_names_are_saved_and_not_asked_for_again(project):
    urls = []
    assert look_up_first_authors(project, fetch=_pubmed(urls)) == {
        "looked_up": 3, "found": 2, "not_found": ["3"], "known": 2}
    assert read_first_authors(project) == {"1": "García-Vega", "2": "The Study Group"}
    assert json.loads((project / FILE).read_text(encoding="utf-8"))["source"] == "PubMed"
    look_up_first_authors(project, fetch=_pubmed(urls))
    assert len(urls) == 2 and "id=3&" in urls[1]           # only the one without a name


def test_studies_are_named_by_them(project):
    assert study_identities(project)["s_1"]["first_author"] is None
    look_up_first_authors(project, fetch=_pubmed([]))
    assert study_identities(project)["s_1"]["first_author"] == "García-Vega"


def test_a_failed_lookup_changes_nothing(project):
    def offline(url):
        raise OSError("offline")
    with pytest.raises(OSError):
        look_up_first_authors(project, fetch=offline)
    assert not (project / FILE).exists()


def test_building_the_dashboard_in_the_web_app_works_offline(tmp_path):
    from tests.test_dashboard_synthesis import _real_store
    project = _real_store(tmp_path)
    from types import SimpleNamespace
    from living_evidence.webapp import pipeline
    control = SimpleNamespace(on_progress=lambda event: None)

    def offline(url):
        raise OSError("offline")
    pipeline.runner("dashboard", project, {}, project / "c.json", pubmed_fetch=offline)(control)
    assert (project / "dashboard.html").is_file() and not read_first_authors(project)
    pipeline.runner("dashboard", project, {}, project / "c.json", pubmed_fetch=_pubmed([]))(control)
    named = {s["pmid"]: s["name"] for s in read_model(project / "dashboard.html")["studies"]}
    assert named["1"] == "García-Vega 2025" and named["3"] == "Title of s_3 2025"
