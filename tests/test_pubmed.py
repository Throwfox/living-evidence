from living_evidence.tools.sources.pubmed import search_pubmed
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
    assert search_pubmed("nothing", retmax=5, fetch=fake_fetch, api_key="k") == []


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
        return ESEARCH_JSON if "esearch" in url else EFETCH_XML_WITH_REFS
    r = search_pubmed("glp-1 cancer", retmax=1, fetch=fake_fetch, api_key="k")[0]
    assert r.pmid == "42000777"            # own, not a reference
    assert r.doi == "10.1000/own.2026"     # own, not a reference
    assert r.title == "GLP-1 RA and pancreatic cancer: a 2026 cohort"
    assert r.year == 2026
