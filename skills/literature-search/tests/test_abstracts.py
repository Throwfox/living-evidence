from lit_search.abstracts import backfill_abstracts

XML = """<PubmedArticleSet>
<PubmedArticle><MedlineCitation><PMID>111</PMID><Article><ArticleTitle>A</ArticleTitle>
<Abstract><AbstractText>Abstract for 111.</AbstractText></Abstract></Article></MedlineCitation></PubmedArticle>
<PubmedArticle><MedlineCitation><PMID>222</PMID><Article><ArticleTitle>B</ArticleTitle>
<Abstract><AbstractText>Abstract for 222.</AbstractText></Abstract></Article></MedlineCitation></PubmedArticle>
</PubmedArticleSet>"""


def test_backfills_by_pmid_and_by_doi_lookup():
    records = [
        {"paper_id": "WOS:1", "abstract": None, "pmid": "111", "source": "wos"},
        {"paper_id": "WOS:2", "abstract": None, "doi": "10.1/b", "source": "wos"},
        {"paper_id": "WOS:3", "abstract": None, "doi": "10.1/none", "source": "wos"},
        {"paper_id": "EMBASE:4", "abstract": "Already here.", "pmid": "999", "source": "embase"},
    ]
    esearch_terms = []

    def get(url, params):
        esearch_terms.append(params["term"])
        return {"esearchresult": {"idlist": ["222"] if "10.1/b" in params["term"] else []}}

    fetched_ids = []

    def get_text(url, params):
        fetched_ids.append(params["id"])
        return XML

    filled = backfill_abstracts(records, get, get_text, sleep=lambda s: None)

    assert filled == 2
    assert records[0]["abstract"] == "Abstract for 111."
    assert records[1]["abstract"] == "Abstract for 222." and records[1]["pmid"] == "222"
    assert records[0]["abstract_source"] == "pubmed"
    assert records[2]["abstract"] is None                 # unresolved stays None -> human review
    assert records[3]["abstract"] == "Already here."      # never overwritten
    assert esearch_terms == ['"10.1/b"[doi]', '"10.1/none"[doi]']
    assert fetched_ids == ["111,222"]                     # one batched efetch


def test_noop_when_nothing_missing():
    def boom(*a, **k):
        raise AssertionError("no network expected")

    assert backfill_abstracts([{"paper_id": "x", "abstract": "a"}], boom, boom, sleep=lambda s: None) == 0
