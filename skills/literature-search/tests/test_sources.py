"""Source-adapter tests.

pubmed/medline/web take an injected HTTP fetcher, so they're fully testable
here. embase/scopus wrap scripts that call requests/httpx directly with no
injected client - only their pure-parsing functions (parse_ris) are covered;
embase.search()/scopus.search() need real credentials and aren't
unit-tested. That's a real gap, not a silent one: fixing it means adding an
injectable client to those two scripts, which is out of scope for this task.
"""
import json

from lit_search.sources import database, embase, medline, pubmed, web, wos

FAKE_XML = """<PubmedArticleSet><PubmedArticle><MedlineCitation>
<PMID>111</PMID><Article><ArticleTitle>Test Title</ArticleTitle>
<Abstract><AbstractText>Some abstract.</AbstractText></Abstract>
<Journal><Title>J Test</Title></Journal>
<ArticleIdList><ArticleId IdType="doi">10.1/xyz</ArticleId></ArticleIdList>
</Article></MedlineCitation></PubmedArticle></PubmedArticleSet>"""


def _fake_get(url, params):
    assert "esearch" in url
    return {"esearchresult": {"idlist": ["111"]}}


def _fake_get_text(url, params):
    assert "efetch" in url
    return FAKE_XML


def test_pubmed_search_and_fetch():
    pmids = pubmed.search("test query", _fake_get)
    assert pmids == ["111"]

    records = pubmed.fetch(pmids, _fake_get_text)
    assert records == [{
        "paper_id": "PMID:111", "title": "Test Title", "abstract": "Some abstract.",
        "journal": "J Test", "year": "", "doi": "10.1/xyz", "source": "pubmed", "round": 1,
    }]


def test_medline_appends_medline_sb_and_sets_source():
    seen_query = {}

    def get(url, params):
        seen_query["term"] = params["term"]
        return {"esearchresult": {"idlist": ["111"]}}

    medline.search("influenza vaccine", get)
    assert seen_query["term"] == "(influenza vaccine) AND medline[sb]"

    records = medline.fetch(["111"], _fake_get_text)
    assert records[0]["source"] == "medline"


def test_web_wraps_pubmed_and_sets_source():
    records = web.fetch(["111"], _fake_get_text)
    assert records[0]["source"] == "web"


def test_embase_parse_ris(tmp_path):
    ris_path = tmp_path / "export.ris"
    ris_path.write_text(
        "TY  - JOUR\nTI  - An Embase Title\nAB  - An abstract.\nAU  - Doe J\nPY  - 2023\n"
        "JO  - Some Journal\nAN  - 12345\nER  -\n",
        encoding="utf-8",
    )
    records = embase.parse_ris(str(ris_path))
    assert len(records) == 1
    assert records[0]["title"] == "An Embase Title"
    assert records[0]["paper_id"] == "EMBASE:12345"


def test_wos_parse_export_json(tmp_path):
    export_path = tmp_path / "wos_export.json"
    export_path.write_text(json.dumps([
        {"UT": "000123456700001", "TI": "A WoS Title", "AB": "abc", "PY": "2022", "SO": "J Foo"},
    ]))
    records = wos.parse_export(str(export_path))
    assert len(records) == 1
    assert records[0]["paper_id"] == "WOS:000123456700001"
    assert records[0]["year"] == 2022


def test_database_search_by_pico_keywords(tmp_path):
    csv_path = tmp_path / "db.csv"
    csv_path.write_text(
        "Id,Title,Population,TreatmentGroup,ComparatorGroup,PrimaryOutcome,DataSourceType,Mentioned\n"
        "1,Study A,adults with diabetes,GLP-1 agonist,placebo,MACE,claims,explicit\n"
        "2,Study B,children with asthma,inhaled steroid,placebo,exacerbation,ehr,no\n",
        encoding="utf-8",
    )
    results = database.search(
        str(csv_path),
        {"P": ["adults"], "I": ["GLP-1"], "C": [], "O": [], "DS": []},
        min_combined=0,
    )
    titles = {r["Title"] for r in results}
    assert "Study A" in titles
    assert "Study B" not in titles
