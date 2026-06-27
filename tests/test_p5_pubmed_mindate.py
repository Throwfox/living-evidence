from living_evidence.tools.sources.pubmed import _esearch_url, search_pubmed


def test_esearch_url_mindate_adds_datetype_and_paired_maxdate():
    u = _esearch_url("glp1", 25, None, mindate="2026-01-01")
    assert "mindate=2026%2F01%2F01" in u or "mindate=2026/01/01" in u
    assert "datetype=edat" in u
    # eutils ignores mindate without a paired maxdate -> an open far-future bound
    assert "maxdate=3000" in u


def test_esearch_url_no_mindate_omits():
    u = _esearch_url("glp1", 25, None)
    assert "mindate" not in u and "datetype" not in u


def test_search_pubmed_threads_mindate_into_url():
    seen = {}
    def fetch(url):
        seen["url"] = url
        return b'{"esearchresult": {"idlist": []}}'
    search_pubmed("glp1", retmax=10, fetch=fetch, mindate="2026-03-15")
    assert "mindate=2026" in seen["url"] and "datetype=edat" in seen["url"]
