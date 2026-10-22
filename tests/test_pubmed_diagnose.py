"""Why did PubMed find nothing: per-clause cumulative counts, offline (injected fetch)."""
import json
import urllib.parse

from living_evidence.tools.sources import pubmed_diagnose as pd

GARBAGE = (
    '("Any vaccine (broad"[tiab] OR "not restricted to a specific vaccine or platform)"[tiab]) '
    'AND ("target trial emulation"[tiab] OR "target trial framework"[tiab] OR '
    '"new-user design"[tiab] OR "active comparator"[tiab] OR "emulated trial"[tiab] OR '
    '"trial emulation"[tiab]) AND ("2022"[dp] : "2026"[dp]) '
    'NOT (letter[pt] OR comment[pt] OR editorial[pt] OR preprint[pt])')

A = '("a"[tiab] OR "a2"[tiab])'
B = '("b"[tiab])'
C = '("c"[tiab])'
D = '(letter[pt] OR comment[pt])'


class FakeFetch:
    """fetch(url): parses `term` out of the esearch URL and answers from a dict."""

    def __init__(self, counts=None, default=0, raises=None):
        self.counts, self.default, self.raises = counts or {}, default, raises
        self.terms, self.urls = [], []

    def __call__(self, url):
        self.urls.append(url)
        term = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)["term"][0]
        self.terms.append(term)
        if self.raises:
            raise self.raises
        n = self.counts.get(term, self.default)
        return json.dumps({"esearchresult": {"count": str(n)}}).encode()


def _no_sleep(_s):
    pass


# ---- split_blocks ------------------------------------------------------------

def test_split_blocks_garbage_query_gives_four_blocks():
    blocks = pd.split_blocks(GARBAGE)
    assert [op for op, _ in blocks] == ["", "AND", "AND", "NOT"]
    assert blocks[0][1].startswith('("Any vaccine (broad"[tiab] OR')
    assert blocks[0][1].endswith('platform)"[tiab])')
    assert blocks[1][1].startswith('("target trial emulation"[tiab] OR')
    assert blocks[2][1] == '("2022"[dp] : "2026"[dp])'
    assert blocks[3][1] == '(letter[pt] OR comment[pt] OR editorial[pt] OR preprint[pt])'


def test_split_blocks_single_block_when_no_top_level_operator():
    assert pd.split_blocks('a[tiab] OR b[tiab]') == [("", 'a[tiab] OR b[tiab]')]


def test_split_blocks_ignores_operators_inside_parens_brackets_and_quotes():
    q = '("x AND y"[tiab] OR (p AND q)) AND r[tiab]'
    assert pd.split_blocks(q) == [("", '("x AND y"[tiab] OR (p AND q))'), ("AND", "r[tiab]")]
    assert pd.split_blocks('"a AND b NOT c"[tiab]') == [("", '"a AND b NOT c"[tiab]')]


def test_split_blocks_is_case_sensitive_uppercase_only():
    assert pd.split_blocks("a and b not c") == [("", "a and b not c")]


def test_split_blocks_not_blocks_and_blank():
    assert pd.split_blocks(f"{A} AND {B} NOT {D}") == [("", A), ("AND", B), ("NOT", D)]
    assert pd.split_blocks("   ") == []


# ---- suspicious_phrases ----------------------------------------------------------

def test_suspicious_phrases_flags_unbalanced_and_long_but_not_normal_terms():
    nine = "one two three four five six seven eight nine"
    q = (f'"Any vaccine (broad"[tiab] OR "{nine}"[ab] OR "target trial emulation"[tiab] '
         'OR "vaccine (BNT162b2)"[tiab] OR "Any vaccine (broad"[ti]')
    assert pd.suspicious_phrases(q) == ["Any vaccine (broad", nine]


def test_suspicious_phrases_unbalanced_brackets_and_tags():
    assert pd.suspicious_phrases('"foo [bar"[tw]') == ["foo [bar"]
    assert pd.suspicious_phrases('"foo)"[mh]') == ["foo)"]
    assert pd.suspicious_phrases('"not tagged (x"') == []  # no field tag -> not a search term


def test_suspicious_phrases_garbage_query():
    assert pd.suspicious_phrases(GARBAGE) == [
        "Any vaccine (broad", "not restricted to a specific vaccine or platform)"]


# ---- count_hits -----------------------------------------------------------------

def test_count_hits_uses_retmax_zero_and_reads_count():
    fetch = FakeFetch({"x[tiab]": 42})
    assert pd.count_hits("x[tiab]", fetch=fetch, api_key="K") == 42
    qs = urllib.parse.parse_qs(urllib.parse.urlparse(fetch.urls[0]).query)
    assert qs["retmax"] == ["0"] and qs["api_key"] == ["K"] and qs["db"] == ["pubmed"]


def test_count_hits_returns_none_on_any_failure():
    assert pd.count_hits("x", fetch=FakeFetch(raises=OSError("down")), api_key=None) is None
    assert pd.count_hits("x", fetch=lambda url: b"not json", api_key=None) is None
    assert pd.count_hits("x", fetch=lambda url: b'{"esearchresult": {}}', api_key=None) is None
    assert pd.count_hits("x", fetch=lambda url: b'{"esearchresult": {"count": "n/a"}}',
                         api_key=None) is None


# ---- explain_zero_hits ------------------------------------------------------------

def test_first_clause_matching_nothing_is_the_culprit_with_minimal_calls():
    fetch = FakeFetch()  # everything is 0
    out = pd.explain_zero_hits(GARBAGE, fetch=fetch, sleep=_no_sleep)
    assert len(fetch.terms) == 1  # first block cumulative == alone; later blocks never queried
    assert out["culprit"] == "clause_alone" and out["first_zero_block"] == 0
    assert len(out["blocks"]) == 1
    assert out["blocks"][0]["cumulative"] == 0 and out["blocks"][0]["alone"] == 0
    assert out["message"].startswith(
        "This clause matches no PubMed records on its own, so the whole search is empty: "
        '("Any vaccine (broad"[tiab] OR')
    assert out["suspicious_phrases"] == [
        "Any vaccine (broad", "not restricted to a specific vaccine or platform)"]
    assert 'These look like sentence fragments, not search terms: "Any vaccine (broad", ' \
           '"not restricted to a specific vaccine or platform)" (showing up to 3).' in out["message"]


def test_long_clause_is_shortened_in_the_message():
    long_clause = "(" + " OR ".join(f'"term{i}"[tiab]' for i in range(30)) + ")"
    out = pd.explain_zero_hits(long_clause, fetch=FakeFetch(), sleep=_no_sleep)
    shown = out["message"].split("empty: ", 1)[1]
    assert shown.endswith("…") and len(shown) == 90
    assert out["blocks"][0]["text"] == long_clause  # the data keeps the full clause


def test_later_clause_alone_zero_is_clause_alone():
    q = f"{A} AND {B} AND {C}"
    fetch = FakeFetch({A: 100, f"{A} AND {B}": 0, B: 0})
    out = pd.explain_zero_hits(q, fetch=fetch, sleep=_no_sleep)
    assert out["first_zero_block"] == 1 and out["culprit"] == "clause_alone"
    assert fetch.terms == [A, f"{A} AND {B}", B]  # stops at the first zero; C never queried
    assert [b["cumulative"] for b in out["blocks"]] == [100, 0]
    assert out["blocks"][0]["alone"] is None and out["blocks"][1]["alone"] == 0
    assert out["suspicious_phrases"] == []
    assert out["message"] == ("This clause matches no PubMed records on its own, so the whole "
                              f"search is empty: {B}")


def test_combination_too_narrow():
    q = f"{A} AND {B} AND {C}"
    fetch = FakeFetch({A: 500, f"{A} AND {B}": 37, f"{A} AND {B} AND {C}": 0, C: 80})
    out = pd.explain_zero_hits(q, fetch=fetch, sleep=_no_sleep)
    assert out["culprit"] == "combination" and out["first_zero_block"] == 2
    assert [b["cumulative"] for b in out["blocks"]] == [500, 37, 0]
    assert out["blocks"][2]["alone"] == 80
    assert out["message"] == (
        f"Each clause matches papers, but adding this clause to the earlier ones leaves none "
        f"(37 -> 0): {C}. The clauses together are too narrow — try removing or loosening it.")


def test_exclusion_removes_everything_and_skips_alone():
    q = f"{A} AND {B} NOT {D}"
    fetch = FakeFetch({A: 50, f"{A} AND {B}": 9, f"{A} AND {B} NOT {D}": 0})
    out = pd.explain_zero_hits(q, fetch=fetch, sleep=_no_sleep)
    assert out["culprit"] == "exclusion" and out["first_zero_block"] == 2
    assert out["blocks"][2]["op"] == "NOT" and out["blocks"][2]["alone"] is None
    assert fetch.terms == [A, f"{A} AND {B}", f"{A} AND {B} NOT {D}"]  # no `alone` call
    assert out["message"] == f"Everything the earlier clauses found is removed by this exclusion: {D}"


def test_no_zero_step_gives_none_culprit():
    q = f"{A} AND {B}"
    out = pd.explain_zero_hits(q, fetch=FakeFetch(default=5), sleep=_no_sleep)
    assert out["culprit"] is None and out["first_zero_block"] is None
    assert [b["cumulative"] for b in out["blocks"]] == [5, 5]
    assert out["message"] == ("Could not pinpoint a clause that empties the search; the query may "
                              "be malformed or PubMed may be temporarily unavailable.")


def test_or_block_without_parens_is_wrapped_in_cumulative_query():
    # PubMed evaluates left to right, so `a AND b OR c` would mean (a AND b) OR c.
    q = "a[tiab] AND b[tiab] OR c[tiab]"
    fetch = FakeFetch(default=3)
    pd.explain_zero_hits(q, fetch=fetch, sleep=_no_sleep)
    assert fetch.terms == ["a[tiab]", "a[tiab] AND (b[tiab] OR c[tiab])"]


def test_fail_open_when_first_call_fails_or_query_blank():
    assert pd.explain_zero_hits(GARBAGE, fetch=FakeFetch(raises=OSError("down")),
                                sleep=_no_sleep) is None
    fetch = FakeFetch()
    assert pd.explain_zero_hits("   ", fetch=fetch, sleep=_no_sleep) is None
    assert pd.explain_zero_hits("", fetch=fetch, sleep=_no_sleep) is None
    assert fetch.terms == []


def test_failure_mid_way_stops_without_a_verdict():
    q = f"{A} AND {B} AND {C}"
    calls = []

    def flaky(url):
        calls.append(url)
        if len(calls) == 1:
            return json.dumps({"esearchresult": {"count": "10"}}).encode()
        raise OSError("down")

    out = pd.explain_zero_hits(q, fetch=flaky, sleep=_no_sleep)
    assert len(calls) == 2
    assert out["culprit"] is None and out["first_zero_block"] is None
    assert [b["cumulative"] for b in out["blocks"]] == [10, None]


def test_max_blocks_is_honoured():
    q = " AND ".join(f'("t{i}"[tiab])' for i in range(6))
    fetch = FakeFetch(default=4)
    out = pd.explain_zero_hits(q, fetch=fetch, sleep=_no_sleep, max_blocks=3)
    assert len(out["blocks"]) == 3 and len(fetch.terms) == 3


def test_pacing_between_calls():
    q = f"{A} AND {B}"
    slept = []
    pd.explain_zero_hits(q, fetch=FakeFetch(default=0, counts={A: 5}), sleep=slept.append)
    # calls: A, A AND B, B  -> two gaps
    assert slept == [0.34, 0.34]
    slept.clear()
    pd.explain_zero_hits(q, fetch=FakeFetch(default=0, counts={A: 5}), api_key="K",
                         sleep=slept.append)
    assert slept == [0.12, 0.12]


def test_result_is_json_serialisable():
    out = pd.explain_zero_hits(GARBAGE, fetch=FakeFetch(), sleep=_no_sleep)
    assert json.loads(json.dumps(out)) == out
