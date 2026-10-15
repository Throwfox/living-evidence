import urllib.error

from living_evidence.tools.sources.pubmed import fetch_pubmed_ids, search_pubmed
from living_evidence.tools.sources.records import SourceRecord

ESEARCH_JSON = b'{"esearchresult":{"idlist":["40000001"]}}'

EFETCH_XML = b"""<?xml version="1.0"?>
<PubmedArticleSet>
 <PubmedArticle>
  <MedlineCitation>
   <Article>
    <ArticleTitle>Semaglutide and colorectal cancer risk</ArticleTitle>
    <Abstract><AbstractText>We studied incident CRC.</AbstractText></Abstract>
    <Journal><Title>Diabetes Care</Title><JournalIssue><PubDate><Year>2024</Year></PubDate></JournalIssue></Journal>
   </Article>
  </MedlineCitation>
  <PubmedData><ArticleIdList>
   <ArticleId IdType="pubmed">40000001</ArticleId>
   <ArticleId IdType="doi">10.2337/dc24-0001</ArticleId>
  </ArticleIdList></PubmedData>
 </PubmedArticle>
</PubmedArticleSet>"""


def test_search_pubmed_parses_record():
    calls = []

    def fake_fetch(url):
        calls.append(url)
        return ESEARCH_JSON if "esearch" in url else EFETCH_XML

    records = search_pubmed("glp-1 cancer", retmax=1, fetch=fake_fetch, api_key="k")
    assert len(records) == 1
    r = records[0]
    assert isinstance(r, SourceRecord)
    assert r.pmid == "40000001"
    assert r.doi == "10.2337/dc24-0001"
    assert r.title == "Semaglutide and colorectal cancer risk"
    assert r.year == 2024
    assert r.venue_type == "peer-reviewed-journal"
    assert "incident CRC" in r.abstract
    assert any("esearch" in u for u in calls) and any("efetch" in u for u in calls)


def test_search_pubmed_empty_idlist_returns_empty():
    def fake_fetch(url):
        return b'{"esearchresult":{"idlist":[]}}'
    audit = {}
    assert search_pubmed("nothing", retmax=5, fetch=fake_fetch, api_key="k",
                         audit=audit) == []
    assert audit["records"] == {}
    assert audit["retrieved_ids"] == [] and audit["missing_ids"] == []


def test_missing_batch_id_is_retried_and_final_disposition_recorded():
    search = b'{"esearchresult":{"idlist":["40000001","40000002"]}}'
    empty = b"<PubmedArticleSet/>"
    calls = []
    def fake_fetch(url):
        calls.append(url)
        if "esearch" in url:
            return search
        if "id=40000002" in url:
            return empty
        return EFETCH_XML
    audit = {}
    records = search_pubmed("q", fetch=fake_fetch, audit=audit)
    assert [r.pmid for r in records] == ["40000001"]
    assert audit["records"]["40000001"]["final_disposition"] == "retrieved"
    assert audit["records"]["40000002"] == {
        "attempts": 2, "final_disposition": "unresolved_after_retry"}
    assert audit["missing_ids"] == ["40000002"]
    assert sum("efetch" in url for url in calls) == 2


def test_failed_batch_fetch_retries_every_id_and_keeps_id_ledger():
    search = b'{"esearchresult":{"idlist":["40000001","40000002"]}}'
    calls = []

    def fake_fetch(url):
        calls.append(url)
        if "esearch" in url:
            return search
        if "%2C" in url or "," in url:
            raise OSError("bulk request failed")
        pmid = "40000002" if "id=40000002" in url else "40000001"
        return EFETCH_XML.replace(b"40000001", pmid.encode())

    audit = {}
    records = search_pubmed("q", fetch=fake_fetch, audit=audit)
    assert {r.pmid for r in records} == {"40000001", "40000002"}
    assert audit["batch_error"]["type"] == "OSError"
    assert audit["missing_ids"] == []
    assert all(row == {"attempts": 2, "final_disposition": "retrieved",
                       "record_type": "PubmedArticle"}
               for row in audit["records"].values())


def test_unrequested_batch_article_is_audited_and_not_admitted():
    search = b'{"esearchresult":{"idlist":["40000001"]}}'
    wrong = EFETCH_XML.replace(b"40000001", b"99999999")
    calls = {"efetch": 0}

    def fake_fetch(url):
        if "esearch" in url:
            return search
        calls["efetch"] += 1
        return wrong if calls["efetch"] == 1 else EFETCH_XML

    audit = {}
    records = search_pubmed("q", fetch=fake_fetch, audit=audit)
    assert [r.pmid for r in records] == ["40000001"]
    assert audit["records"]["40000001"] == {
        "attempts": 2, "final_disposition": "retrieved",
        "record_type": "PubmedArticle"}
    assert audit["unexpected_records"] == [{
        "pmid": "99999999", "doi": "10.2337/dc24-0001",
        "title": "Semaglutide and colorectal cancer risk",
        "final_disposition": "excluded_unrequested",
    }]


EFETCH_XML_WITH_NCT = b"""<?xml version="1.0"?>
<PubmedArticleSet>
 <PubmedArticle>
  <MedlineCitation>
   <Article>
    <ArticleTitle>GLP-1 RA preprint on a registered trial</ArticleTitle>
    <Abstract><AbstractText>Reports trial results.</AbstractText></Abstract>
    <Journal><JournalIssue><PubDate><Year>2026</Year></PubDate></JournalIssue></Journal>
    <DataBankList>
     <DataBank>
      <DataBankName>ClinicalTrials.gov</DataBankName>
      <AccessionNumberList>
       <AccessionNumber>NCT04000001</AccessionNumber>
       <AccessionNumber>NCT04000002</AccessionNumber>
      </AccessionNumberList>
     </DataBank>
    </DataBankList>
   </Article>
  </MedlineCitation>
  <PubmedData><ArticleIdList>
   <ArticleId IdType="pubmed">42000001</ArticleId>
   <ArticleId IdType="doi">10.64898/2026.01.01.1</ArticleId>
  </ArticleIdList></PubmedData>
 </PubmedArticle>
</PubmedArticleSet>"""


def test_pubmed_parses_databank_nct_and_preprint_venue():
    def fake_fetch(url):
        return b'{"esearchresult":{"idlist":["42000001"]}}' if "esearch" in url else EFETCH_XML_WITH_NCT

    r = search_pubmed("glp-1", retmax=1, fetch=fake_fetch)[0]
    assert r.nct_refs == ["NCT04000001", "NCT04000002"]
    assert r.venue_type == "preprint"   # 10.64898 DOI classified as preprint
    assert r.pmid == "42000001"


# Article with a PubmedData/ReferenceList. The cited references carry their own
# ArticleId entries; a `.//` parse would let the LAST reference's pubmed/doi
# overwrite the article's own identifiers. Guards against that mis-assignment.
EFETCH_XML_WITH_REFS = b"""<?xml version="1.0"?>
<PubmedArticleSet>
 <PubmedArticle>
  <MedlineCitation>
   <PMID>42000777</PMID>
   <Article>
    <ArticleTitle>GLP-1 RA and pancreatic cancer: a 2026 cohort</ArticleTitle>
    <Abstract><AbstractText>Own abstract.</AbstractText></Abstract>
    <Journal><JournalIssue><PubDate><Year>2026</Year></PubDate></JournalIssue></Journal>
   </Article>
  </MedlineCitation>
  <PubmedData>
   <ArticleIdList>
    <ArticleId IdType="pubmed">42000777</ArticleId>
    <ArticleId IdType="doi">10.1000/own.2026</ArticleId>
   </ArticleIdList>
   <ReferenceList>
    <Reference>
     <Citation>Some old paper 2005</Citation>
     <ArticleIdList>
      <ArticleId IdType="pubmed">16083707</ArticleId>
      <ArticleId IdType="doi">10.1016/j.gastro.2005.05.007</ArticleId>
     </ArticleIdList>
    </Reference>
    <Reference>
     <Citation>Another ref 2015</Citation>
     <ArticleIdList>
      <ArticleId IdType="pubmed">26922535</ArticleId>
      <ArticleId IdType="doi">10.1016/j.pharep.2015.10.008</ArticleId>
     </ArticleIdList>
    </Reference>
   </ReferenceList>
  </PubmedData>
 </PubmedArticle>
</PubmedArticleSet>"""


def test_reference_list_ids_do_not_overwrite_own_ids():
    def fake_fetch(url):
        return (b'{"esearchresult":{"idlist":["42000777"]}}'
                if "esearch" in url else EFETCH_XML_WITH_REFS)
    r = search_pubmed("glp-1 cancer", retmax=1, fetch=fake_fetch, api_key="k")[0]
    assert r.pmid == "42000777"            # own, not a reference
    assert r.doi == "10.1000/own.2026"     # own, not a reference
    assert r.title == "GLP-1 RA and pancreatic cancer: a 2026 cohort"
    assert r.year == 2026


EFETCH_BOOK_XML = b"""<?xml version="1.0"?>
<PubmedArticleSet>
 <PubmedBookArticle>
  <BookDocument>
   <PMID Version="1">31985950</PMID>
   <ArticleIdList>
    <ArticleId IdType="bookaccession">NBK555555</ArticleId>
    <ArticleId IdType="doi">10.17226/example-book</ArticleId>
   </ArticleIdList>
   <Book>
    <BookTitle>Clinical evidence handbook</BookTitle>
    <PubDate><Year>2020</Year></PubDate>
   </Book>
   <ArticleTitle>GLP-1 receptor agonists and cancer</ArticleTitle>
   <PublicationType>Review</PublicationType>
   <Abstract><AbstractText>Book chapter abstract with <i>inline</i> markup.</AbstractText></Abstract>
  </BookDocument>
  <PubmedBookData>
   <ArticleIdList><ArticleId IdType="pubmed">31985950</ArticleId></ArticleIdList>
  </PubmedBookData>
 </PubmedBookArticle>
</PubmedArticleSet>"""


def test_pubmed_book_article_is_parsed_and_typed_in_ledger():
    audit = {}
    records = fetch_pubmed_ids(["31985950"], fetch=lambda _url: EFETCH_BOOK_XML,
                               audit=audit)
    assert len(records) == 1
    record = records[0]
    assert record.pmid == "31985950"
    assert record.doi == "10.17226/example-book"
    assert record.title == "GLP-1 receptor agonists and cancer"
    assert record.year == 2020
    assert record.abstract == "Book chapter abstract with inline markup."
    assert record.pub_types == ["Review"]
    assert audit["records"]["31985950"] == {
        "attempts": 1,
        "final_disposition": "retrieved",
        "record_type": "PubmedBookArticle",
    }


def test_fixed_id_fetch_is_batched_and_freezes_raw_xml(tmp_path):
    ids = ["31985950", "31985951", "31985952"]
    calls = []

    def fake_fetch(url):
        calls.append(url)
        requested = []
        for pmid in ids:
            if pmid in url:
                requested.append(pmid)
        body = "".join(
            EFETCH_XML.decode().split("<PubmedArticleSet>", 1)[1]
            .rsplit("</PubmedArticleSet>", 1)[0]
            .replace("40000001", pmid)
            for pmid in requested
        )
        return f"<PubmedArticleSet>{body}</PubmedArticleSet>".encode()

    audit = {}
    records = fetch_pubmed_ids(ids, fetch=fake_fetch, audit=audit,
                               raw_dir=tmp_path, batch_size=2)
    assert [r.pmid for r in records] == ids
    assert len(calls) == 2
    assert sorted(path.name for path in tmp_path.glob("*.xml")) == [
        "efetch-batch-0001.xml", "efetch-batch-0002.xml"]
    assert audit["mode"] == "fixed_pmids"
    assert audit["missing_ids"] == []
    assert len(audit["batches"]) == 2


def test_fixed_id_fetch_rejects_duplicate_cohort_before_fetch():
    called = False

    def fake_fetch(_url):
        nonlocal called
        called = True
        return EFETCH_XML

    try:
        fetch_pubmed_ids(["31985950", "31985950"], fetch=fake_fetch)
    except ValueError as exc:
        assert "duplicate" in str(exc)
    else:
        raise AssertionError("duplicate frozen cohort must fail")
    assert called is False


def test_fixed_id_fetch_audits_fallback_when_ncbi_rejects_key():
    calls = []

    def fake_fetch(url):
        calls.append(url)
        if "api_key=" in url:
            raise urllib.error.HTTPError(url, 400, "bad key", {}, None)
        return EFETCH_BOOK_XML

    audit = {}
    records = fetch_pubmed_ids(["31985950"], fetch=fake_fetch,
                               api_key="invalid", audit=audit)
    assert [record.pmid for record in records] == ["31985950"]
    assert len(calls) == 2
    assert audit["api_key_fallback_used"] is True
    assert audit["batches"][0]["api_key_fallback"] is True
