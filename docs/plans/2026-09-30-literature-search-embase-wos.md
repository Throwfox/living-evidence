# Literature-Search: Embase + Web of Science Adapters Implementation Plan

> **For Claude:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Make Embase and Web of Science real, tested, API-backed sources in `skills/literature-search` (standalone mode), each with a manual-export fallback. They should run the same way PubMed already does: `cli.py search --source embase|wos`.

**Architecture:** Each source adapter in `lit_search/sources/` becomes a native module that takes an **injected HTTP getter**, the way `sources/pubmed.py` already does, so tests never touch the network. Embase uses Elsevier's Embase Search API (`daas-xml` response, parsed with ElementTree). WoS uses Clarivate's **Web of Science Starter API** (JSON). The file-export paths stay in place as the fallback when there's no API key or the key is rejected: Embase RIS, and WoS RIS/JSON. A shared RIS parser removes the duplicated code. Starter API records carry no abstracts, so a new `backfill-abstracts` step fills them from PubMed by PMID or DOI before screening.

**Tech Stack:** Python ≥3.11 stdlib only (`urllib`, `xml.etree.ElementTree`, `json`, `re`). This drops the `requests` dependency `embase_search.py` has today. pytest.

---

## Survey — current state (2026-09-30)

SKILL.md (v0.11.0) already *lists* Embase and WoS. The protocol form's query builder already emits Embase and WoS syntax (`protocol_ui_template.html:386-401`), and dedup already ranks them (`dedup.py:13`). The execution layer underneath is the problem:

| Area | Embase today | WoS today |
|---|---|---|
| Adapter | `sources/embase.py` loads `data_source/embase/embase_search.py` by file path. That script calls `requests` directly, so nothing can be injected and `search()` has no tests (`tests/test_sources.py:1-9` admits this gap). | `sources/wos.py` only parses a browser export. Getting the export depends on the third-party `cookjohn/wos-skills` plus `chrome-devtools` MCP and a live Chrome session. There's no API path. |
| API correctness | Checked against Elsevier's *Embase API Getting Started Guide* v3 (June 2024): **(1)** it sends `Accept: application/json`, which is the **legacy pre-Oct-2023** structure; the current one is `application/daas-json`/`daas-xml`. **(2)** It pages from `start=0` with 25 per page, but `start` is 1-based and `count` goes up to 200. **(3)** Its JSON keys (`dc:title`, `prism:doi`, …) are Scopus-style guesses that don't appear in the Embase schema. **(4)** It has no 429 handling (the limit is 6 req/s). | n/a |
| Fallback | `parse_ris` exists in the script but **isn't exposed in `cli.py`**. `SKILL.md` documents no command for it. | `cli.py wos-parse` exists. The RIS parser reads only `UT` for the record ID, but WoS RIS exports put the accession in `AN  - WOS:…`, so RIS records come out with an **empty `paper_id`**. That breaks screening resume (`state.seen_paper_ids`). |
| Duplication | The RIS block parser is copy-pasted in `embase_search.py` and `wos_export.py`. | (same) |
| Availability probe | Prose only (`python3 -c "import os…"`). `SearchState.embase_config` is never written by code. | Prose only (`claude mcp list`). `SearchState.wos_session` is never written by code. |
| Abstracts | API returns abstracts (per guide §4.3). | Starter API returns **no abstracts**. SKILL.md's Screen step 1 says "fetch one (PubMed efetch…)", but no code does it. Without abstracts, every WoS record routes to `pending` in `screen.py`. |

**External facts this plan relies on** (verified 2026-09-30):
- Embase Search API: `GET https://api.elsevier.com/content/embase/article?query=…&start=…&count=…`, with headers `X-ELS-APIKey` (required), `X-ELS-Insttoken` (optional), and `Accept: application/daas-xml`. It accepts embase.com command syntax (`'term'/exp`, `:ti,ab`, `[2020-2024]/py`, `/it`). Responses look like `bibdataset > item > bibrecord > {item-info, head}`. IDs are `itemidlist/ce:doi` and `itemid[@idtype=PUI|MEDL]`. The title is `head/citation-title/titletext`, the abstract is `head/abstracts/abstract/ce:para`, and the journal is `head/source/sourcetitle`. The year is `head/source/publicationyear/@first`, and the document type is `head/citation-info/citation-type/@code`. The API returns 401/403 when not entitled and 429 when over quota. Sources: [Embase API guide (PDF)](https://supportcontent.elsevier.com/Support%20Hub/DaaS/Embase%20API%20Guide.pdf), [Embase API on the Elsevier Developer Portal](https://dev.elsevier.com/embase.html) (create keys only at https://dev.elsevier.com/apikey/manage; keys from the `nonprod-devportal` test site are rejected by `api.elsevier.com`).
- WoS Starter API: `GET https://api.clarivate.com/apis/wos-starter/v1/documents?q=…&db=WOS&limit=≤50&page=1…`, with header `X-ApiKey`. Responses are `{metadata:{total,page,limit}, hits:[{uid,title,types,source:{sourceTitle,publishYear},names:{authors:[{displayName}]},identifiers:{doi,issn,pmid?}}]}`. There are no abstracts, and the institutional rate limit is about 5 req/s. `q` takes advanced-search tags (`TS=`, `PY=`, `DT=`). Sources: [WoS Starter API](https://developer.clarivate.com/apis/wos-starter), [UA Libraries Scholarly API Cookbook](https://ua-libraries-research-data-services.github.io/UALIB_ScholarlyAPI_Cookbook/python/wos.html).

**Known unknowns.** These are resolved by the smoke tests in Task 10, not by guessing:
- The Embase XML fixture follows the guide's documented element names, but namespace URIs may differ in live responses. The parser matches on **local names**, so a namespace change won't break it.
- The guide contradicts itself on `start`: the parameter table says 1-based, and one example uses `start=200` for records 200–399. The plan assumes 1-based. A one-record overlap at a page boundary would be harmless because dedup collapses it.
- Starter `identifiers.pmid` may be absent on many records. Backfill falls back to DOI.

**Out of scope** (listed so nobody "helpfully" adds them):
- **Structured-backend mode (`LE find`).** It still searches PubMed (+ CT.gov) only. Adding Embase/WoS there is a host-repo change under `src/living_evidence/tools/sources/` and needs its own spec. ⚠ See "Open question" at the end.
- WoS **Expanded** API (abstracts, separate subscription).
- Giving Scopus an injectable client. It's the same pattern and a natural follow-up.
- Changes to the protocol form's query builder. Its Embase/WoS syntax already matches both APIs.

**Running the skill's tests.** The skill has no pytest config of its own. `lit_search` imports only resolve because `python -m pytest` puts the cwd on `sys.path`, so **always** run:

```bash
cd skills/literature-search && python -m pytest -q
```

Baseline: `119 passed`.

---

### Task 0: Branch

**Step 1:** `git checkout -b lit-search-embase-wos` (from the current `search-modulize`, which is clean).

**Step 2:** Run the baseline: `cd skills/literature-search && python -m pytest -q`. Expected: `119 passed`.

---

### Task 1: Shared HTTP helpers (`lit_search/http.py`)

One place for header-aware GETs, typed errors, and retry/backoff. Both new adapters take a getter shaped `get(url, params, headers) -> str|dict`. The `urllib_*` functions here are the real implementations that `cli.py` passes in.

**Files:**
- Create: `skills/literature-search/lit_search/http.py`
- Test: `skills/literature-search/tests/test_http.py`

**Step 1: Write the failing test**

```python
"""lit_search.http - retry/backoff + auth-error mapping (no network)."""
import pytest

from lit_search.http import AuthError, HttpError, get_with_retry


def test_returns_first_success():
    calls = []

    def get(url, params, headers):
        calls.append(1)
        return "ok"

    assert get_with_retry(get, "u", {}, {}, sleep=lambda s: None) == "ok"
    assert len(calls) == 1


def test_retries_429_then_succeeds():
    responses = [HttpError(429), HttpError(503), "ok"]
    slept = []

    def get(url, params, headers):
        r = responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r

    assert get_with_retry(get, "u", {}, {}, sleep=slept.append, retries=3, backoff=1.0) == "ok"
    assert slept == [1.0, 2.0]


def test_gives_up_after_retries():
    def get(url, params, headers):
        raise HttpError(429)

    with pytest.raises(HttpError):
        get_with_retry(get, "u", {}, {}, sleep=lambda s: None, retries=2)


@pytest.mark.parametrize("status", [401, 403])
def test_auth_failures_raise_auth_error_without_retry(status):
    calls = []

    def get(url, params, headers):
        calls.append(1)
        raise HttpError(status, "nope")

    with pytest.raises(AuthError):
        get_with_retry(get, "u", {}, {}, sleep=lambda s: None)
    assert len(calls) == 1


def test_non_retryable_error_propagates_immediately():
    def get(url, params, headers):
        raise HttpError(400, "bad query")

    with pytest.raises(HttpError) as exc:
        get_with_retry(get, "u", {}, {}, sleep=lambda s: None)
    assert exc.value.status == 400
```

**Step 2:** Run `python -m pytest tests/test_http.py -v`. Expected: FAIL with `ModuleNotFoundError: No module named 'lit_search.http'`.

**Step 3: Write minimal implementation**

```python
"""Header-aware HTTP helpers shared by the API-backed source adapters.

Adapters take an injected `get(url, params, headers)` so tests never touch
the network (see this repo's CLAUDE.md "Testing conventions"). The urllib_*
functions are the real implementations scripts/cli.py passes in; they are
deliberately untested here, same as cli.py's existing _http_get_json.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request

RETRYABLE = frozenset({429, 500, 502, 503, 504})


class HttpError(Exception):
    def __init__(self, status: int, message: str = ""):
        super().__init__(f"HTTP {status}: {message}".rstrip(": "))
        self.status = status


class AuthError(Exception):
    """401/403 - credentials missing, wrong, or not entitled. Never retried."""


def get_with_retry(get, url, params, headers, *, sleep, retries: int = 3, backoff: float = 2.0):
    for attempt in range(retries + 1):
        try:
            return get(url, params, headers)
        except HttpError as e:
            if e.status in (401, 403):
                raise AuthError(str(e)) from e
            if e.status not in RETRYABLE or attempt == retries:
                raise
            sleep(backoff * (2 ** attempt))
    raise AssertionError("unreachable")


def urllib_get_text(url: str, params: dict, headers: dict, *, timeout: float = 60) -> str:
    req = urllib.request.Request(f"{url}?{urllib.parse.urlencode(params)}", headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read().decode("utf-8")
    except urllib.error.HTTPError as e:
        raise HttpError(e.code, e.read().decode("utf-8", "replace")[:500]) from e


def urllib_get_json(url: str, params: dict, headers: dict, *, timeout: float = 30) -> dict:
    return json.loads(urllib_get_text(url, params, headers, timeout=timeout))
```

**Step 4:** Run `python -m pytest tests/test_http.py -v`. Expected: 6 passed.

**Step 5: Commit**

```bash
git add skills/literature-search/lit_search/http.py skills/literature-search/tests/test_http.py
git commit -m "literature-search: add shared HTTP retry/auth helpers for API sources

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 2: Shared RIS parser (`lit_search/sources/ris.py`)

This replaces the two copy-pasted parsers. It also fixes two things: continuation lines (wrapped `AB` lines were silently dropped) and a leading BOM (common in RIS exports saved on Windows).

**Files:**
- Create: `skills/literature-search/lit_search/sources/ris.py`
- Test: `skills/literature-search/tests/test_ris.py`

**Step 1: Write the failing test**

```python
from lit_search.sources.ris import first, parse_ris_text

RIS = (
    "﻿TY  - JOUR\n"
    "TI  - First title\n"
    "AB  - Line one of abstract\n"
    "  continues here.\n"
    "AU  - Doe J\n"
    "AU  - Roe K\n"
    "ER  -\n"
    "\n"
    "TY  - JOUR\n"
    "TI  - Second title\n"
    "ER  - "  # no trailing newline
)


def test_splits_records_on_er():
    blocks = parse_ris_text(RIS)
    assert [b["TI"] for b in blocks] == [["First title"], ["Second title"]]


def test_repeated_tags_accumulate():
    assert parse_ris_text(RIS)[0]["AU"] == ["Doe J", "Roe K"]


def test_continuation_lines_append_to_previous_tag():
    assert parse_ris_text(RIS)[0]["AB"] == ["Line one of abstract continues here."]


def test_bom_does_not_eat_first_tag():
    assert parse_ris_text(RIS)[0]["TY"] == ["JOUR"]


def test_first_helper():
    block = parse_ris_text(RIS)[0]
    assert first(block, "XX", "TI") == "First title"
    assert first(block, "XX") is None
```

**Step 2:** Run `python -m pytest tests/test_ris.py -v`. Expected: FAIL (module missing).

**Step 3: Write minimal implementation**

```python
"""Tag-level RIS parsing shared by the Embase and WoS export fallbacks."""
from __future__ import annotations

import re

_TAG = re.compile(r"^([A-Z][A-Z0-9])  ?-\s?(.*)$")


def parse_ris_text(text: str) -> list[dict[str, list[str]]]:
    """Return one {tag: [values...]} dict per RIS record (ER-terminated)."""
    blocks: list[dict[str, list[str]]] = []
    cur: dict[str, list[str]] = {}
    last_tag: str | None = None
    for raw in text.lstrip("﻿").splitlines():
        m = _TAG.match(raw)
        if m:
            tag, value = m.group(1), m.group(2).strip()
            if tag == "ER":
                if cur:
                    blocks.append(cur)
                cur, last_tag = {}, None
                continue
            cur.setdefault(tag, []).append(value)
            last_tag = tag
        elif raw.strip() and last_tag:
            cur[last_tag][-1] = f"{cur[last_tag][-1]} {raw.strip()}".strip()
    if cur:
        blocks.append(cur)
    return blocks


def first(block: dict[str, list[str]], *tags: str) -> str | None:
    for tag in tags:
        if block.get(tag):
            return block[tag][0]
    return None
```

**Step 4:** Run `python -m pytest tests/test_ris.py -v`. Expected: 5 passed.

**Step 5: Commit**

```bash
git add skills/literature-search/lit_search/sources/ris.py skills/literature-search/tests/test_ris.py
git commit -m "literature-search: add shared RIS parser (continuation lines, BOM)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 3: Embase adapter — XML response parser

**Files:**
- Create: `skills/literature-search/tests/fixtures/embase_search_page.xml`
- Modify: `skills/literature-search/lit_search/sources/embase.py` (full rewrite, see Task 4; this task adds `parse_search_xml` only)
- Test: `skills/literature-search/tests/test_embase.py`

**Step 1: Create the fixture.** It's built from the element names in the Embase API guide §4.1–4.3. Namespace URIs are illustrative; the parser ignores them. Record 2 has no MEDLINE ID and no abstract, to exercise the `None` paths. Note the `publishercopyright` inside `abstract`, which must **not** leak into the abstract text.

```xml
<?xml version="1.0" encoding="UTF-8"?>
<bibdataset xmlns:ce="http://www.elsevier.com/xml/ani/common" xmlns:ait="http://www.elsevier.com/xml/ani/ait">
  <item>
    <ait:process-info><ait:status type="core" state="new" stage="S300"/></ait:process-info>
    <bibrecord>
      <item-info>
        <itemidlist>
          <ce:doi>10.1038/s41467-023-35928-z</ce:doi>
          <itemid idtype="PUI">2021042841</itemid>
          <itemid idtype="MEDL">36639383</itemid>
        </itemidlist>
        <dbcollection>EMBASE</dbcollection>
      </item-info>
      <head>
        <citation-info><citation-type code="ar"/></citation-info>
        <citation-title>
          <titletext xml:lang="fr" original="n">Titre traduit</titletext>
          <titletext xml:lang="en" original="y">Semaglutide and cancer risk: a target trial emulation</titletext>
        </citation-title>
        <author-group>
          <author seq="1"><ce:initials>L.C.</ce:initials><ce:indexed-name>Guimaraes L.C.</ce:indexed-name><ce:surname>Guimarães</ce:surname></author>
          <author seq="2"><ce:initials>P.</ce:initials><ce:surname>Souza</ce:surname></author>
        </author-group>
        <abstracts>
          <abstract xml:lang="en" original="y">
            <publishercopyright>© 2023, The Author(s).</publishercopyright>
            <ce:para>First paragraph.</ce:para>
            <ce:para>Second paragraph.</ce:para>
          </abstract>
        </abstracts>
        <source type="j" country="gbr">
          <sourcetitle>Nature Communications</sourcetitle>
          <publicationyear first="2023"/>
          <publicationdate><year>2023</year><month>12</month></publicationdate>
        </source>
      </head>
    </bibrecord>
  </item>
  <item>
    <bibrecord>
      <item-info>
        <itemidlist><itemid idtype="PUI">2030000001</itemid></itemidlist>
      </item-info>
      <head>
        <citation-info><citation-type code="cp"/></citation-info>
        <citation-title><titletext original="y">A conference paper</titletext></citation-title>
        <source><sourcetitle>Some Proceedings</sourcetitle><publicationdate><year>2024</year></publicationdate></source>
      </head>
    </bibrecord>
  </item>
</bibdataset>
```

**Step 2: Write the failing test**

```python
from pathlib import Path

from lit_search.sources import embase

FIXTURE = (Path(__file__).parent / "fixtures" / "embase_search_page.xml").read_text(encoding="utf-8")


def test_parse_search_xml_full_record():
    rec = embase.parse_search_xml(FIXTURE)[0]
    assert rec == {
        "paper_id": "EMBASE:2021042841",
        "title": "Semaglutide and cancer risk: a target trial emulation",
        "abstract": "First paragraph. Second paragraph.",
        "authors": ["Guimaraes L.C.", "Souza P."],
        "year": 2023,
        "journal": "Nature Communications",
        "doi": "10.1038/s41467-023-35928-z",
        "pmid": "36639383",
        "pub_type": "ar",
        "source": "embase",
        "round": 1,
    }


def test_parse_search_xml_sparse_record():
    rec = embase.parse_search_xml(FIXTURE, round_=2)[1]
    assert rec["paper_id"] == "EMBASE:2030000001"
    assert rec["abstract"] is None
    assert rec["pmid"] is None
    assert rec["doi"] is None
    assert rec["year"] == 2024          # falls back to publicationdate/year
    assert rec["pub_type"] == "cp"
    assert rec["round"] == 2


def test_parse_search_xml_empty_dataset():
    assert embase.parse_search_xml("<bibdataset/>") == []
```

**Step 3:** Run `python -m pytest tests/test_embase.py -v`. Expected: FAIL (`AttributeError: ... has no attribute 'parse_search_xml'`).

**Step 4: Write minimal implementation.** Replace the **entire** contents of `lit_search/sources/embase.py`. `search` and `parse_ris` come in Task 4; keep this exact module header so Task 4 only appends.

```python
"""Embase source adapter - Elsevier Embase Search API (daas-xml) + RIS fallback.

HTTP is injected (`get_text(url, params, headers) -> str`) so tests never
touch the network. Element names follow Elsevier's "EMBASE API Getting
Started Guide" v3 (June 2024) sec. 4; matching is by XML local name so a
namespace-URI change in live responses can't break parsing.
"""
from __future__ import annotations

import time
import xml.etree.ElementTree as ET
from pathlib import Path

from lit_search.http import AuthError, get_with_retry
from lit_search.sources.ris import first, parse_ris_text

SEARCH_URL = "https://api.elsevier.com/content/embase/article"
PAGE_SIZE = 200          # API maximum per page
MIN_INTERVAL = 0.2       # API allows 6 req/s per key


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _child(el, name):
    if el is None:
        return None
    return next((c for c in el if _local(c.tag) == name), None)


def _children(el, name):
    return [] if el is None else [c for c in el if _local(c.tag) == name]


def _path(el, *names):
    for name in names:
        el = _child(el, name)
    return el


def _text(el) -> str:
    return "".join(el.itertext()).strip() if el is not None else ""


def _prefer_original(els):
    return next((e for e in els if e.get("original") == "y"), els[0] if els else None)


def _parse_bibrecord(rec, round_: int) -> dict:
    idlist = _path(rec, "item-info", "itemidlist")
    ids = {e.get("idtype"): _text(e) for e in _children(idlist, "itemid")}
    doi = _text(_child(idlist, "doi")) or None
    head = _child(rec, "head")

    title_el = _prefer_original(_children(_child(head, "citation-title"), "titletext"))
    abstract_el = _prefer_original(_children(_child(head, "abstracts"), "abstract"))
    paras = [_text(p) for p in (abstract_el.iter() if abstract_el is not None else []) if _local(p.tag) == "para"]

    authors = []
    for group in _children(head, "author-group"):
        for a in _children(group, "author"):
            name = _text(_child(a, "indexed-name"))
            if not name:
                name = f"{_text(_child(a, 'surname'))} {_text(_child(a, 'initials'))}".strip()
            if name:
                authors.append(name)

    source = _child(head, "source")
    year_raw = (_child(source, "publicationyear").get("first") if _child(source, "publicationyear") is not None
                else _text(_path(source, "publicationdate", "year")))
    year = int(year_raw[:4]) if year_raw and year_raw[:4].isdigit() else None
    ctype = _path(head, "citation-info", "citation-type")
    pui = ids.get("PUI")

    return {
        "paper_id": f"EMBASE:{pui}" if pui else (f"DOI:{doi}" if doi else ""),
        "title": _text(title_el),
        "abstract": " ".join(p for p in paras if p) or None,
        "authors": authors,
        "year": year,
        "journal": _text(_child(source, "sourcetitle")),
        "doi": doi,
        "pmid": ids.get("MEDL") or None,
        "pub_type": ctype.get("code") if ctype is not None else None,
        "source": "embase",
        "round": round_,
    }


def parse_search_xml(xml_text: str, *, round_: int = 1) -> list[dict]:
    root = ET.fromstring(xml_text)
    return [_parse_bibrecord(el, round_) for el in root.iter() if _local(el.tag) == "bibrecord"]
```

**Step 5:** Run `python -m pytest tests/test_embase.py -v`. Expected: 3 passed. `tests/test_sources.py::test_embase_parse_ris` now **fails**, because `parse_ris` was removed. That's expected and gets fixed in Task 4. Don't commit yet.

---

### Task 4: Embase adapter — paginated `search()` + RIS fallback

**Files:**
- Modify: `skills/literature-search/lit_search/sources/embase.py` (append)
- Modify: `skills/literature-search/data_source/embase/embase_search.py` (thin wrapper)
- Test: `skills/literature-search/tests/test_embase.py` (append)

**Step 1: Write the failing tests** (append to `tests/test_embase.py`):

```python
import pytest

from lit_search.http import AuthError, HttpError


def _page(n_records: int, start_pui: int) -> str:
    items = "".join(
        f'<item><bibrecord><item-info><itemidlist><itemid idtype="PUI">{start_pui + i}</itemid>'
        f'</itemidlist></item-info><head><citation-title><titletext>T{start_pui + i}</titletext>'
        f'</citation-title></head></bibrecord></item>'
        for i in range(n_records)
    )
    return f"<bibdataset>{items}</bibdataset>"


def test_search_sends_auth_headers_and_1_based_start():
    seen = []

    def get_text(url, params, headers):
        seen.append((url, dict(params), dict(headers)))
        return _page(2, 100)

    recs = embase.search("'semaglutide'/exp", get_text, api_key="K", insttoken="T",
                         max_results=500, sleep=lambda s: None)
    assert len(recs) == 2
    url, params, headers = seen[0]
    assert url == embase.SEARCH_URL
    assert params == {"query": "'semaglutide'/exp", "start": 1, "count": 200}
    assert headers == {"X-ELS-APIKey": "K", "X-ELS-Insttoken": "T", "Accept": "application/daas-xml"}


def test_search_paginates_until_short_page():
    pages = {1: _page(200, 0), 201: _page(200, 200), 401: _page(5, 400)}
    starts = []

    def get_text(url, params, headers):
        starts.append(params["start"])
        return pages[params["start"]]

    recs = embase.search("q", get_text, api_key="K", max_results=1000, sleep=lambda s: None)
    assert starts == [1, 201, 401]
    assert len(recs) == 405
    assert len({r["paper_id"] for r in recs}) == 405


def test_search_respects_max_results():
    def get_text(url, params, headers):
        return _page(params["count"], params["start"])

    recs = embase.search("q", get_text, api_key="K", max_results=250, sleep=lambda s: None)
    assert len(recs) == 250


def test_search_without_key_raises_auth_error_before_any_request():
    def get_text(url, params, headers):
        raise AssertionError("must not be called")

    with pytest.raises(AuthError):
        embase.search("q", get_text, api_key="", sleep=lambda s: None)


def test_search_maps_403_to_auth_error():
    def get_text(url, params, headers):
        raise HttpError(403, "not entitled")

    with pytest.raises(AuthError):
        embase.search("q", get_text, api_key="K", sleep=lambda s: None)


def test_parse_ris_uses_shared_parser(tmp_path):
    p = tmp_path / "embase.ris"
    p.write_text("TY  - JOUR\nTI  - An Embase Title\nAB  - Abs.\nAU  - Doe J\nPY  - 2023\n"
                 "JO  - Some Journal\nAN  - 12345\nDO  - 10.1/abc\nER  -\n", encoding="utf-8")
    [rec] = embase.parse_ris(str(p))
    assert rec["paper_id"] == "EMBASE:12345"
    assert rec["year"] == 2023
    assert rec["doi"] == "10.1/abc"
    assert rec["source"] == "embase"
```

**Step 2:** Run `python -m pytest tests/test_embase.py -v`. Expected: the new tests FAIL (`search`/`parse_ris` are missing).

**Step 3: Implement.** Append to `lit_search/sources/embase.py`:

```python
def search(
    query: str,
    get_text,
    *,
    api_key: str,
    insttoken: str | None = None,
    max_results: int = 500,
    sleep=None,
    round_: int = 1,
) -> list[dict]:
    """Run one Embase query. Raises AuthError (no key / 401 / 403) - the
    caller decides whether to fall back to a manual RIS export."""
    if not api_key:
        raise AuthError("ELSEVIER_API_KEY not set")
    sleep = sleep or time.sleep
    headers = {"X-ELS-APIKey": api_key, "Accept": "application/daas-xml"}
    if insttoken:
        headers["X-ELS-Insttoken"] = insttoken

    records: list[dict] = []
    start = 1
    while len(records) < max_results:
        count = min(PAGE_SIZE, max_results - len(records))
        params = {"query": query, "start": start, "count": count}
        page = parse_search_xml(get_with_retry(get_text, SEARCH_URL, params, headers, sleep=sleep), round_=round_)
        records.extend(page)
        if len(page) < count:
            break
        start += count
        sleep(MIN_INTERVAL)
    return records[:max_results]


def parse_ris(path: str, *, round_: int = 1) -> list[dict]:
    """Manual fallback: an RIS file exported from embase.com."""
    out = []
    for b in parse_ris_text(Path(path).read_text(encoding="utf-8")):
        py = first(b, "PY", "Y1") or ""
        an = first(b, "AN")
        out.append({
            "paper_id": f"EMBASE:{an}" if an else "",
            "title": " ".join(b.get("TI", b.get("T1", []))),
            "abstract": " ".join(b.get("AB", [])) or None,
            "authors": b.get("AU", []),
            "year": int(py[:4]) if py[:4].isdigit() else None,
            "journal": first(b, "JO", "T2", "JF") or "",
            "doi": first(b, "DO"),
            "pmid": first(b, "PM"),
            "pub_type": first(b, "M3"),
            "source": "embase",
            "round": round_,
        })
    return out
```

**Step 4: Make the script a thin wrapper.** Replace `data_source/embase/embase_search.py` with:

```python
#!/usr/bin/env python3
"""embase_search.py - CLI shim over lit_search.sources.embase (kept so the guide's
direct-script usage still works). Prefer `scripts/cli.py search --source embase`.

Environment: ELSEVIER_API_KEY (required for --query), ELSEVIER_INSTTOKEN (optional).
"""
import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from lit_search.http import AuthError, urllib_get_text  # noqa: E402
from lit_search.sources import embase  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description="Search Embase API or parse RIS export")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--query")
    group.add_argument("--ris")
    parser.add_argument("--max-results", type=int, default=500)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()

    if args.ris:
        records = embase.parse_ris(args.ris)
    else:
        try:
            records = embase.search(args.query, urllib_get_text,
                                    api_key=os.environ.get("ELSEVIER_API_KEY", ""),
                                    insttoken=os.environ.get("ELSEVIER_INSTTOKEN"),
                                    max_results=args.max_results)
        except AuthError as e:
            sys.exit(f"AUTH_FAIL: {e}. Fallback: export RIS from embase.com and re-run with --ris.")
    Path(args.output).write_text(json.dumps(records, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"{len(records)} records -> {args.output}", file=sys.stderr)


if __name__ == "__main__":
    main()
```

**Step 5:** Run `python -m pytest -q`. Expected: everything passes, including the existing `test_sources.py::test_embase_parse_ris` (same public `parse_ris(path)` signature, same `EMBASE:12345` ID).

**Step 6: Commit**

```bash
git add skills/literature-search/lit_search/sources/embase.py skills/literature-search/data_source/embase/embase_search.py \
        skills/literature-search/tests/test_embase.py skills/literature-search/tests/fixtures/embase_search_page.xml
git commit -m "literature-search: rewrite Embase adapter on the current daas-xml API

1-based paging at 200/page, injected fetcher, AuthError on 401/403,
RIS fallback via the shared parser. Drops the requests dependency.

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 5: WoS adapter — Starter API `search()`

**Files:**
- Modify: `skills/literature-search/lit_search/sources/wos.py` (full rewrite; export parsing moves in during Task 6)
- Test: `skills/literature-search/tests/test_wos.py`

**Step 1: Write the failing test**

```python
import pytest

from lit_search.http import AuthError, HttpError
from lit_search.sources import wos

HIT = {
    "uid": "WOS:000123456700001",
    "title": "GLP-1 RA and cancer: a cohort study",
    "types": ["Article"],
    "source": {"sourceTitle": "DIABETES CARE", "publishYear": 2024},
    "names": {"authors": [{"displayName": "Doe, Jane", "wosStandard": "Doe, J"}, {"wosStandard": "Roe, K"}]},
    "identifiers": {"doi": "10.2337/dc24-0001", "pmid": "38000001"},
}


def test_parse_starter_hits():
    [rec] = wos.parse_starter_hits({"hits": [HIT]})
    assert rec == {
        "paper_id": "WOS:000123456700001",
        "title": "GLP-1 RA and cancer: a cohort study",
        "abstract": None,
        "authors": ["Doe, Jane", "Roe, K"],
        "year": 2024,
        "journal": "DIABETES CARE",
        "doi": "10.2337/dc24-0001",
        "pmid": "38000001",
        "pub_type": "Article",
        "source": "wos",
        "round": 1,
    }


def test_parse_starter_hits_prefixes_bare_uid_and_tolerates_missing_fields():
    [rec] = wos.parse_starter_hits({"hits": [{"uid": "000999"}]})
    assert rec["paper_id"] == "WOS:000999"
    assert rec["doi"] is None and rec["pmid"] is None and rec["year"] is None
    assert rec["authors"] == [] and rec["pub_type"] is None


def _resp(n, total):
    return {"metadata": {"total": total}, "hits": [{"uid": f"WOS:{i}"} for i in range(n)]}


def test_search_sends_key_and_pages_by_page_number():
    seen = []
    pages = {1: _resp(50, 120), 2: _resp(50, 120), 3: _resp(20, 120)}

    def get_json(url, params, headers):
        seen.append((url, dict(params), dict(headers)))
        return pages[params["page"]]

    recs = wos.search("TS=(semaglutide)", get_json, api_key="K", max_results=500, sleep=lambda s: None)
    assert len(recs) == 120
    assert [p["page"] for _, p, _ in seen] == [1, 2, 3]
    url, params, headers = seen[0]
    assert url == wos.STARTER_URL
    assert params == {"q": "TS=(semaglutide)", "db": "WOS", "limit": 50, "page": 1}
    assert headers == {"X-ApiKey": "K", "Accept": "application/json"}


def test_search_truncates_to_max_results():
    def get_json(url, params, headers):
        return _resp(50, 10_000)

    assert len(wos.search("q", get_json, api_key="K", max_results=75, sleep=lambda s: None)) == 75


def test_search_without_key_raises_before_request():
    def get_json(url, params, headers):
        raise AssertionError("must not be called")

    with pytest.raises(AuthError):
        wos.search("q", get_json, api_key="", sleep=lambda s: None)


def test_search_maps_401_to_auth_error():
    def get_json(url, params, headers):
        raise HttpError(401)

    with pytest.raises(AuthError):
        wos.search("q", get_json, api_key="K", sleep=lambda s: None)
```

**Step 2:** Run `python -m pytest tests/test_wos.py -v`. Expected: FAIL.

**Step 3: Implement.** Replace `lit_search/sources/wos.py` with:

```python
"""Web of Science source adapter - Clarivate WoS Starter API + export fallback.

HTTP is injected (`get_json(url, params, headers) -> dict`). The Starter API
returns no abstracts; run `cli.py backfill-abstracts` before screening (see
SKILL.md Phase - Screen). When there's no API key, a browser export from
webofscience.com (RIS / JSON) is parsed by `parse_export` instead.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

from lit_search.http import AuthError, get_with_retry
from lit_search.sources.ris import first, parse_ris_text

STARTER_URL = "https://api.clarivate.com/apis/wos-starter/v1/documents"
PAGE_SIZE = 50           # Starter API maximum `limit`
MIN_INTERVAL = 0.25      # institutional plan allows ~5 req/s


def _wos_id(uid) -> str:
    uid = str(uid or "").strip()
    if not uid:
        return ""
    return uid if uid.startswith("WOS:") else f"WOS:{uid}"


def _year(value) -> int | None:
    s = str(value or "")
    return int(s[:4]) if s[:4].isdigit() else None


def parse_starter_hits(data: dict, *, round_: int = 1) -> list[dict]:
    out = []
    for hit in data.get("hits") or []:
        ids = hit.get("identifiers") or {}
        src = hit.get("source") or {}
        authors = [a.get("displayName") or a.get("wosStandard") for a in (hit.get("names") or {}).get("authors") or []]
        pmid = ids.get("pmid")
        out.append({
            "paper_id": _wos_id(hit.get("uid")),
            "title": hit.get("title", ""),
            "abstract": None,
            "authors": [a for a in authors if a],
            "year": _year(src.get("publishYear")),
            "journal": src.get("sourceTitle", ""),
            "doi": ids.get("doi"),
            "pmid": str(pmid) if pmid else None,
            "pub_type": ", ".join(hit.get("types") or []) or None,
            "source": "wos",
            "round": round_,
        })
    return out


def search(
    query: str,
    get_json,
    *,
    api_key: str,
    db: str = "WOS",
    max_results: int = 500,
    sleep=None,
    round_: int = 1,
) -> list[dict]:
    """Run one WoS advanced-search query (TS=/PY=/DT= tags). Raises AuthError."""
    if not api_key:
        raise AuthError("WOS_STARTER_API_KEY not set")
    sleep = sleep or time.sleep
    headers = {"X-ApiKey": api_key, "Accept": "application/json"}
    records: list[dict] = []
    page = 1
    while len(records) < max_results:
        params = {"q": query, "db": db, "limit": PAGE_SIZE, "page": page}
        data = get_with_retry(get_json, STARTER_URL, params, headers, sleep=sleep)
        hits = parse_starter_hits(data, round_=round_)
        records.extend(hits)
        total = int((data.get("metadata") or {}).get("total", 0) or 0)
        if not hits or page * PAGE_SIZE >= total:
            break
        page += 1
        sleep(MIN_INTERVAL)
    return records[:max_results]
```

**Step 4:** Run `python -m pytest tests/test_wos.py -v`. Expected: 6 passed. `test_sources.py::test_wos_parse_export_json` now FAILS because `parse_export` is gone. Task 6 fixes it; don't commit yet.

---

### Task 6: WoS export fallback (fix the empty-ID RIS bug)

**Files:**
- Modify: `skills/literature-search/lit_search/sources/wos.py` (append)
- Modify: `skills/literature-search/data_source/wos/wos_export.py` (thin wrapper)
- Test: `skills/literature-search/tests/test_wos.py` (append)

**Step 1: Write the failing tests**

```python
import json as _json


def test_parse_export_ris_reads_accession_from_AN(tmp_path):
    p = tmp_path / "savedrecs.ris"
    p.write_text("TY  - JOUR\nAU  - Doe, J\nTI  - WoS RIS title\nT2  - DIABETES CARE\nPY  - 2023\n"
                 "DO  - 10.1/xyz\nAN  - WOS:000111222300001\nER  -\n", encoding="utf-8")
    [rec] = wos.parse_export(str(p))
    assert rec["paper_id"] == "WOS:000111222300001"   # was "" before this change
    assert rec["journal"] == "DIABETES CARE"
    assert rec["doi"] == "10.1/xyz"
    assert rec["year"] == 2023


def test_parse_export_ris_still_accepts_UT(tmp_path):
    p = tmp_path / "x.ris"
    p.write_text("TY  - JOUR\nTI  - T\nUT  - 000555\nER  -\n", encoding="utf-8")
    assert wos.parse_export(str(p))[0]["paper_id"] == "WOS:000555"


def test_parse_export_json(tmp_path):
    p = tmp_path / "wos_export.json"
    p.write_text(_json.dumps([{"UT": "000123456700001", "TI": "A WoS Title", "AB": "abc",
                               "PY": "2022", "SO": "J Foo", "DI": "10.9/q", "PM": "123"}]))
    [rec] = wos.parse_export(str(p))
    assert rec["paper_id"] == "WOS:000123456700001"
    assert rec["abstract"] == "abc" and rec["doi"] == "10.9/q" and rec["pmid"] == "123"
```

**Step 2:** Run `python -m pytest tests/test_wos.py -v`. Expected: the 3 new tests FAIL.

**Step 3: Implement.** Append to `lit_search/sources/wos.py`:

```python
def _parse_json_export(path: str, round_: int) -> list[dict]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    items = data if isinstance(data, list) else data.get("records", [])
    out = []
    for item in items:
        authors = []
        for a in item.get("AU", item.get("authors", [])) or []:
            authors.append(a if isinstance(a, str) else a.get("full_name", a.get("name", "")))
        pmid = item.get("PM", item.get("pmid"))
        out.append({
            "paper_id": _wos_id(item.get("UT", item.get("ut"))),
            "title": item.get("TI", item.get("title", "")),
            "abstract": item.get("AB", item.get("abstract")) or None,
            "authors": [a for a in authors if a],
            "year": _year(item.get("PY", item.get("publication_year"))),
            "journal": item.get("SO", item.get("source_title", "")),
            "doi": item.get("DI", item.get("doi")),
            "pmid": str(pmid) if pmid else None,
            "pub_type": item.get("DT"),
            "source": "wos",
            "round": round_,
        })
    return out


def _parse_ris_export(path: str, round_: int) -> list[dict]:
    out = []
    for b in parse_ris_text(Path(path).read_text(encoding="utf-8")):
        out.append({
            "paper_id": _wos_id(first(b, "AN", "UT")),   # WoS RIS puts the accession in AN
            "title": " ".join(b.get("TI", b.get("T1", []))),
            "abstract": " ".join(b.get("AB", [])) or None,
            "authors": b.get("AU", []),
            "year": _year(first(b, "PY", "Y1")),
            "journal": first(b, "T2", "SO", "JO") or "",
            "doi": first(b, "DO", "DI"),
            "pmid": first(b, "PM"),
            "pub_type": first(b, "M3"),
            "source": "wos",
            "round": round_,
        })
    return out


def parse_export(path: str, *, round_: int = 1) -> list[dict]:
    """Manual fallback: a webofscience.com export (.ris, or .json)."""
    return _parse_ris_export(path, round_) if path.lower().endswith(".ris") else _parse_json_export(path, round_)
```

Replace `data_source/wos/wos_export.py` with a thin shim, using the same pattern as Task 4 Step 4:

```python
#!/usr/bin/env python3
"""wos_export.py - CLI shim over lit_search.sources.wos.parse_export.
Prefer `scripts/cli.py wos-parse`."""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from lit_search.sources import wos  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description="Parse WoS export to common record format")
    parser.add_argument("--input", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    records = wos.parse_export(args.input)
    Path(args.output).write_text(json.dumps(records, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Parsed {len(records)} records -> {args.output}", file=sys.stderr)


if __name__ == "__main__":
    main()
```

**Step 4:** Run `python -m pytest -q`. Expected: all pass, including the original `test_sources.py::test_wos_parse_export_json`.

**Step 5: Commit**

```bash
git add skills/literature-search/lit_search/sources/wos.py skills/literature-search/data_source/wos/wos_export.py \
        skills/literature-search/tests/test_wos.py
git commit -m "literature-search: add WoS Starter API adapter; fix empty WoS RIS ids

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 7: Abstract backfill (`lit_search/abstracts.py`)

WoS Starter returns no abstracts. Embase RIS exports and Scopus STANDARD-view results often lack them too. Without an abstract, `screen.py` routes a record straight to `pending`, which would flood the human review queue. This step fills abstracts from PubMed: by PMID where one is known, otherwise by resolving the DOI with a `"<doi>"[doi]` esearch.

**Files:**
- Modify: `skills/literature-search/lit_search/dedup.py` (rename `_pmid_of` → `pmid_of`, update its one caller)
- Create: `skills/literature-search/lit_search/abstracts.py`
- Test: `skills/literature-search/tests/test_abstracts.py`

**Step 1: Write the failing test**

```python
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
```

**Step 2:** Run `python -m pytest tests/test_abstracts.py -v`. Expected: FAIL.

**Step 3: Implement.**

In `lit_search/dedup.py`, rename `def _pmid_of(` to `def pmid_of(` and its one call site `pmid = _pmid_of(rec)` to `pmid = pmid_of(rec)`.

Create `lit_search/abstracts.py`:

```python
"""Fill missing abstracts from PubMed before standalone screening.

Order: a record's own PMID (paper_id "PMID:..." or `pmid` field); else resolve
its DOI with a `"<doi>"[doi]` esearch. Records that still have no abstract are
left as None, which screen.py routes to human review - never dropped.
Mutates records in place; returns how many were filled.
"""
from __future__ import annotations

import time

from lit_search.dedup import pmid_of
from lit_search.sources import pubmed

NCBI_INTERVAL = 0.34   # 3 req/s without an API key


def backfill_abstracts(records: list[dict], get, get_text, *, api_key: str | None = None, sleep=None) -> int:
    sleep = sleep or time.sleep
    targets: dict[int, str] = {}
    for i, rec in enumerate(records):
        if rec.get("abstract"):
            continue
        pmid = pmid_of(rec)
        if not pmid and rec.get("doi"):
            ids = pubmed.search(f'"{rec["doi"]}"[doi]', get, api_key=api_key, retmax=1)
            sleep(NCBI_INTERVAL)
            pmid = ids[0] if ids else None
        if pmid:
            targets[i] = pmid

    if not targets:
        return 0
    fetched = pubmed.fetch(sorted(set(targets.values())), get_text, api_key=api_key)
    by_pmid = {f["paper_id"].split(":", 1)[1]: f for f in fetched}

    filled = 0
    for i, pmid in targets.items():
        hit = by_pmid.get(pmid)
        if hit and hit.get("abstract"):
            records[i]["abstract"] = hit["abstract"]
            records[i]["abstract_source"] = "pubmed"
            if not records[i].get("pmid"):
                records[i]["pmid"] = pmid
            filled += 1
    return filled
```

Note: `pubmed.fetch` batches 200 PMIDs per request, so 2 PMIDs produce one call with `id="111,222"`, as the test asserts.

**Step 4:** Run `python -m pytest -q`. Expected: all pass (the dedup tests still pass after the rename).

**Step 5: Commit**

```bash
git add skills/literature-search/lit_search/abstracts.py skills/literature-search/lit_search/dedup.py \
        skills/literature-search/tests/test_abstracts.py
git commit -m "literature-search: backfill missing abstracts from PubMed (PMID, then DOI)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 8: Source availability probe + state fields

This replaces the prose-only probes with code that SKILL.md's resource-path step can call. It also writes the `embase_config` and new `wos_config` state fields, which nothing currently populates.

**Files:**
- Create: `skills/literature-search/lit_search/availability.py`
- Modify: `skills/literature-search/lit_search/state.py` (add `wos_config`)
- Test: `skills/literature-search/tests/test_availability.py`, `skills/literature-search/tests/test_state.py`

**Step 1: Write the failing tests**

`tests/test_availability.py`:

```python
from lit_search.availability import apply_to_state, check_sources
from lit_search.state import SearchState


def test_no_keys_marks_embase_wos_export_only():
    s = check_sources({}, paperclip_authenticated=False)
    assert s["pubmed"]["api"] is True
    assert s["embase"] == {"api": False, "manual_export": True, "insttoken": False,
                           "note": "Set ELSEVIER_API_KEY, or export RIS from embase.com -> cli.py embase-parse"}
    assert s["wos"] == {"api": False, "manual_export": True,
                        "note": "Set WOS_STARTER_API_KEY, or export RIS from webofscience.com -> cli.py wos-parse"}
    assert s["scopus"]["api"] is False
    assert s["paperclip"]["api"] is False


def test_keys_present():
    env = {"ELSEVIER_API_KEY": "k", "ELSEVIER_INSTTOKEN": "t", "WOS_STARTER_API_KEY": "w", "SCOPUS_API_KEY": "s"}
    s = check_sources(env, paperclip_authenticated=True)
    assert s["embase"]["api"] and s["embase"]["insttoken"]
    assert s["wos"]["api"] and s["scopus"]["api"] and s["paperclip"]["api"]


def test_apply_to_state():
    st = SearchState(slug="x", base_folder="/b")
    apply_to_state(st, check_sources({"ELSEVIER_API_KEY": "k", "WOS_STARTER_API_KEY": "w"}, paperclip_authenticated=False))
    assert st.embase_config == {"api_key_present": True, "insttoken_present": False}
    assert st.wos_config == {"api_key_present": True}
```

Add to `tests/test_state.py`'s defaults test, next to the existing `wos_session` assert:

```python
    assert s.wos_config == {"api_key_present": False}
```

**Step 2:** Run `python -m pytest tests/test_availability.py tests/test_state.py -v`. Expected: FAIL.

**Step 3: Implement.**

In `lit_search/state.py`, add this field right after `wos_session`. Keep `wos_session`, because downstream `tte-paper-search` may still read it.

```python
    wos_config: dict = field(default_factory=lambda: {"api_key_present": False})
```

Create `lit_search/availability.py`:

```python
"""Deterministic source-availability probe for SKILL.md's resource-path step.

Embase and WoS are always selectable: with an API key they run through
`cli.py search`; without one the user exports RIS and we parse it. Only the
mechanism differs, so `manual_export` is True for both regardless of keys.
"""
from __future__ import annotations

from collections.abc import Mapping


def check_sources(env: Mapping[str, str], *, paperclip_authenticated: bool) -> dict[str, dict]:
    has = lambda k: bool(env.get(k))  # noqa: E731
    return {
        "pubmed": {"api": True, "manual_export": False, "note": "E-utilities"},
        "medline": {"api": True, "manual_export": False, "note": "E-utilities + medline[sb]"},
        "web": {"api": True, "manual_export": False, "note": "fallback only"},
        "database": {"api": False, "manual_export": True, "note": "user supplies a .csv/.xlsx path"},
        "paperclip": {"api": paperclip_authenticated, "manual_export": False,
                      "note": "" if paperclip_authenticated else "run `paperclip login`"},
        "embase": {"api": has("ELSEVIER_API_KEY"), "manual_export": True, "insttoken": has("ELSEVIER_INSTTOKEN"),
                   "note": "" if has("ELSEVIER_API_KEY")
                   else "Set ELSEVIER_API_KEY, or export RIS from embase.com -> cli.py embase-parse"},
        "wos": {"api": has("WOS_STARTER_API_KEY"), "manual_export": True,
                "note": "" if has("WOS_STARTER_API_KEY")
                else "Set WOS_STARTER_API_KEY, or export RIS from webofscience.com -> cli.py wos-parse"},
        "scopus": {"api": has("SCOPUS_API_KEY"), "manual_export": False,
                   "note": "" if has("SCOPUS_API_KEY") else "Set SCOPUS_API_KEY"},
    }


def apply_to_state(state, sources: dict[str, dict]) -> None:
    state.embase_config = {"api_key_present": sources["embase"]["api"],
                           "insttoken_present": sources["embase"]["insttoken"]}
    state.wos_config = {"api_key_present": sources["wos"]["api"]}
```

**Step 4:** Run `python -m pytest -q`. Expected: all pass.

**Step 5: Commit**

```bash
git add skills/literature-search/lit_search/availability.py skills/literature-search/lit_search/state.py \
        skills/literature-search/tests/test_availability.py skills/literature-search/tests/test_state.py
git commit -m "literature-search: code-level source availability probe; add wos_config state

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 9: CLI wiring

This adds `search --source embase|wos` through the new adapters and three new subcommands: `embase-parse`, `backfill-abstracts` and `sources-check`. An `AuthError` exits with code **2** and a fallback hint instead of a traceback.

**Files:**
- Modify: `skills/literature-search/scripts/cli.py`
- Create: `skills/literature-search/tests/test_cli.py`

**Step 1: Write the failing test**

```python
"""Thin argparse-level tests for scripts/cli.py (network faked via lit_search.http)."""
import importlib.util
import json
import sys
from pathlib import Path

import pytest

import lit_search.http as http
from lit_search.http import HttpError

_CLI = Path(__file__).resolve().parents[1] / "scripts" / "cli.py"
FIXTURE = (Path(__file__).parent / "fixtures" / "embase_search_page.xml").read_text(encoding="utf-8")


def _load_cli():
    spec = importlib.util.spec_from_file_location("lit_cli", _CLI)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _run(monkeypatch, *argv):
    cli = _load_cli()
    monkeypatch.setattr(sys, "argv", ["cli.py", *argv])
    cli.main()


def test_search_embase_writes_records(tmp_path, monkeypatch):
    monkeypatch.setenv("ELSEVIER_API_KEY", "K")
    monkeypatch.delenv("ELSEVIER_INSTTOKEN", raising=False)
    monkeypatch.setattr(http, "urllib_get_text", lambda url, params, headers: FIXTURE)
    out = tmp_path / "embase_q1.json"
    _run(monkeypatch, "search", "--source", "embase", "--query", "q", "--output", str(out))
    recs = json.loads(out.read_text(encoding="utf-8"))
    assert [r["paper_id"] for r in recs] == ["EMBASE:2021042841", "EMBASE:2030000001"]


def test_search_wos_writes_records(tmp_path, monkeypatch):
    monkeypatch.setenv("WOS_STARTER_API_KEY", "W")
    monkeypatch.setattr(http, "urllib_get_json",
                        lambda url, params, headers: {"metadata": {"total": 1}, "hits": [{"uid": "WOS:9"}]})
    out = tmp_path / "wos_q1.json"
    _run(monkeypatch, "search", "--source", "wos", "--query", "TS=(x)", "--output", str(out))
    assert json.loads(out.read_text(encoding="utf-8"))[0]["paper_id"] == "WOS:9"


def test_search_auth_failure_exits_2_with_fallback_hint(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("ELSEVIER_API_KEY", "K")

    def denied(url, params, headers):
        raise HttpError(401)

    monkeypatch.setattr(http, "urllib_get_text", denied)
    out = tmp_path / "o.json"
    with pytest.raises(SystemExit) as exc:
        _run(monkeypatch, "search", "--source", "embase", "--query", "q", "--output", str(out))
    assert exc.value.code == 2
    err = capsys.readouterr().err  # readouterr() drains the buffer - read once
    assert "AUTH_FAIL" in err and "embase-parse" in err
    assert not out.exists()


def test_embase_parse(tmp_path, monkeypatch):
    ris = tmp_path / "e.ris"
    ris.write_text("TY  - JOUR\nTI  - T\nAN  - 7\nER  -\n", encoding="utf-8")
    out = tmp_path / "embase_manual.json"
    _run(monkeypatch, "embase-parse", "--input", str(ris), "--output", str(out))
    assert json.loads(out.read_text(encoding="utf-8"))[0]["paper_id"] == "EMBASE:7"


def test_sources_check_updates_state(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("ELSEVIER_API_KEY", "K")
    monkeypatch.delenv("WOS_STARTER_API_KEY", raising=False)
    cli = _load_cli()
    monkeypatch.setattr(cli._paperclip, "is_authenticated", lambda: False)
    state = tmp_path / "search_state.json"
    state.write_text(json.dumps({"slug": "s", "base_folder": "/b"}), encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["cli.py", "sources-check", "--state", str(state)])
    cli.main()
    report = json.loads(capsys.readouterr().out)
    assert report["embase"]["api"] is True and report["wos"]["api"] is False
    saved = json.loads(state.read_text(encoding="utf-8"))
    assert saved["embase_config"]["api_key_present"] is True
    assert saved["wos_config"] == {"api_key_present": False}
```

**Step 2:** Run `python -m pytest tests/test_cli.py -v`. Expected: FAIL (unknown subcommands, and `embase.search` signature mismatch).

**Step 3: Implement in `scripts/cli.py`.**

1. Add these imports beside the existing ones:
   ```python
   import os
   from lit_search import abstracts as _abstracts
   from lit_search import availability as _availability
   from lit_search import http as _http
   from lit_search.sources import paperclip as _paperclip
   ```
2. Replace the `embase` branch of `cmd_search` and add a `wos` branch. Call `_http.urllib_get_*` through the module attribute, not a `from` import, so the test's monkeypatch takes effect:
   ```python
   _FALLBACK = {
       "embase": "export RIS from embase.com, then `cli.py embase-parse --input <file.ris> --output embase_manual.json`",
       "wos": "export RIS from webofscience.com, then `cli.py wos-parse --input <file.ris> --output wos_manual.json`",
   }

   def cmd_search(args: argparse.Namespace) -> None:
       try:
           if args.source in QUERY_SOURCES:
               mod = QUERY_SOURCES[args.source]
               pmids = mod.search(args.query, _http_get_json, retmax=args.max_results)
               records = mod.fetch(pmids, _http_get_text) if pmids else []
           elif args.source == "embase":
               records = _embase.search(args.query, _http.urllib_get_text,
                                        api_key=os.environ.get("ELSEVIER_API_KEY", ""),
                                        insttoken=os.environ.get("ELSEVIER_INSTTOKEN"),
                                        max_results=args.max_results, round_=args.round)
           elif args.source == "wos":
               records = _wos.search(args.query, _http.urllib_get_json,
                                     api_key=os.environ.get("WOS_STARTER_API_KEY", ""),
                                     db=args.wos_db, max_results=args.max_results, round_=args.round)
           elif args.source == "scopus":
               records = _scopus.search(args.query, max_results=args.max_results)
           else:
               raise SystemExit(f"'{args.source}' is not a query-based source - use db-search instead.")
       except _http.AuthError as e:
           print(f"AUTH_FAIL ({args.source}): {e}. Fallback: {_FALLBACK.get(args.source, 'none')}", file=sys.stderr)
           raise SystemExit(2)
       _write_records(args.output, records)
       print(f"Retrieved {len(records)} records -> {args.output}", file=sys.stderr)
   ```
3. Add the new commands:
   ```python
   def cmd_embase_parse(args: argparse.Namespace) -> None:
       records = _embase.parse_ris(args.input)
       _write_records(args.output, records)
       print(f"Parsed {len(records)} records -> {args.output}", file=sys.stderr)


   def cmd_backfill_abstracts(args: argparse.Namespace) -> None:
       records = _read_records(args.records)
       # pubmed.search/fetch add api_key to params themselves
       filled = _abstracts.backfill_abstracts(records, _http_get_json, _http_get_text, api_key=args.ncbi_api_key)
       _write_records(args.output or args.records, records)
       still = sum(1 for r in records if not r.get("abstract"))
       print(f"Filled {filled} abstracts; {still} still missing (-> human review)", file=sys.stderr)


   def cmd_sources_check(args: argparse.Namespace) -> None:
       report = _availability.check_sources(os.environ, paperclip_authenticated=_paperclip.is_authenticated())
       print(json.dumps(report, indent=2))
       if args.state:
           st = _state.SearchState.load(args.state)
           _availability.apply_to_state(st, report)
           st.save(args.state)
   ```
4. In `main()`, update `p_search`:
   ```python
   p_search.add_argument("--source", required=True,
                         choices=sorted(list(QUERY_SOURCES) + ["embase", "scopus", "wos"]))
   p_search.add_argument("--round", type=int, default=1)
   p_search.add_argument("--wos-db", default="WOS", help="WoS Starter `db` (WOS = Core Collection)")
   ```
   Then register the parsers:
   ```python
   p_embase = sub.add_parser("embase-parse", help="Parse an embase.com RIS export (no-API fallback)")
   p_embase.add_argument("--input", required=True)
   p_embase.add_argument("--output", required=True)
   p_embase.set_defaults(func=cmd_embase_parse)

   p_backfill = sub.add_parser("backfill-abstracts", help="Fill missing abstracts from PubMed (PMID, then DOI)")
   p_backfill.add_argument("--records", required=True, help="all_records_dedup.json")
   p_backfill.add_argument("--output", help="Defaults to rewriting --records in place")
   p_backfill.add_argument("--ncbi-api-key")
   p_backfill.set_defaults(func=cmd_backfill_abstracts)

   p_check = sub.add_parser("sources-check", help="Print source availability JSON; update search_state.json")
   p_check.add_argument("--state")
   p_check.set_defaults(func=cmd_sources_check)
   ```
5. Update the module docstring's subcommand list and the "Per-source heterogeneity" paragraph. `wos` is now query-based (`search`), with `wos-parse` and `embase-parse` as the export fallbacks.

**Step 4:** Run `python -m pytest -q`. Expected: all pass.

**Step 5:** Manual sanity check (no network): `python scripts/cli.py sources-check`. Expected: JSON printed, with `embase.api`/`wos.api` false unless the env vars are set.

**Step 6: Commit**

```bash
git add skills/literature-search/scripts/cli.py skills/literature-search/tests/test_cli.py
git commit -m "literature-search: wire embase/wos search, embase-parse, backfill-abstracts, sources-check

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 10: Cross-source dedup coverage + live smoke tests

**Files:**
- Modify: `skills/literature-search/tests/test_dedup.py` (append)
- Create: `skills/literature-search/tests/conftest.py`
- Create: `skills/literature-search/tests/test_smoke_live.py`

**Step 1: Dedup test.** It should pass immediately; it pins behavior the new adapters rely on.

```python
def test_embase_and_wos_collapse_onto_pubmed_by_pmid_field():
    from lit_search.dedup import dedup
    records = [
        {"paper_id": "EMBASE:1", "pmid": "555", "title": "X", "source": "embase"},
        {"paper_id": "WOS:000001", "pmid": "555", "title": "X", "source": "wos"},
        {"paper_id": "PMID:555", "title": "X", "source": "pubmed"},
        {"paper_id": "WOS:000002", "doi": "10.1/D", "title": "Y", "source": "wos"},
        {"paper_id": "EMBASE:2", "doi": "https://doi.org/10.1/d", "title": "Y", "source": "embase"},
    ]
    deduped, flagged = dedup(records)
    assert sorted(r["paper_id"] for r in deduped) == ["EMBASE:2", "PMID:555"]
    assert flagged == []
```

**Step 2: `tests/conftest.py`** registers the marker. It mirrors the host repo's `smoke` marker, because the skill has no pytest config of its own:

```python
def pytest_configure(config):
    config.addinivalue_line(
        "markers", "smoke: tests that touch the real network; auto-skip when credentials are absent"
    )
```

**Step 3: `tests/test_smoke_live.py`.** These are the only check on the documented-but-unverified response shapes (see Survey: "Known unknowns").

```python
"""Live checks against the real Embase / WoS Starter APIs. Opt-in:
    ELSEVIER_API_KEY=... WOS_STARTER_API_KEY=... python -m pytest -m smoke
If the Embase parse assertions fail, save the raw response (urllib_get_text
output) over tests/fixtures/embase_search_page.xml (scrubbed) and fix the
parser against it - the fixture was built from the guide, not a live call."""
import os

import pytest

from lit_search import http
from lit_search.sources import embase, wos

pytestmark = pytest.mark.smoke


@pytest.mark.skipif(not os.environ.get("ELSEVIER_API_KEY"), reason="ELSEVIER_API_KEY not set")
def test_embase_live():
    recs = embase.search("'semaglutide'/exp AND [2024-2024]/py", http.urllib_get_text,
                         api_key=os.environ["ELSEVIER_API_KEY"],
                         insttoken=os.environ.get("ELSEVIER_INSTTOKEN"), max_results=5)
    assert len(recs) == 5
    assert all(r["paper_id"].startswith("EMBASE:") and r["title"] for r in recs)
    assert any(r["abstract"] for r in recs)
    assert any(r["pmid"] for r in recs)


@pytest.mark.skipif(not os.environ.get("WOS_STARTER_API_KEY"), reason="WOS_STARTER_API_KEY not set")
def test_wos_starter_live():
    recs = wos.search('TS=(semaglutide) AND PY=(2024) NOT DT=(Editorial OR Letter)', http.urllib_get_json,
                      api_key=os.environ["WOS_STARTER_API_KEY"], max_results=5)
    assert len(recs) == 5
    assert all(r["paper_id"].startswith("WOS:") and r["title"] for r in recs)
    assert any(r["doi"] for r in recs)
```

**Step 4:** Run `python -m pytest -q`. Expected: all pass, with the 2 smoke tests skipped. If credentials are available, also run `python -m pytest -m smoke -v` and **report the outcome either way**.

**Step 5: Commit**

```bash
git add skills/literature-search/tests/test_dedup.py skills/literature-search/tests/conftest.py \
        skills/literature-search/tests/test_smoke_live.py
git commit -m "literature-search: dedup coverage for embase/wos + opt-in live smoke tests

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 11: Docs — guides + SKILL.md

No tests cover these files. Verify them by re-reading against the CLI's `--help` output.

**Files:**
- Modify: `skills/literature-search/data_source/embase/guide.md`
- Modify: `skills/literature-search/data_source/wos/guide.md`
- Modify: `skills/literature-search/SKILL.md`
- Modify: `skills/literature-search/tests/test_sources.py` (docstring only)

**Step 1: `data_source/embase/guide.md`**
- Step 0: replace the `python3 -c` probe with `python scripts/cli.py sources-check`. Without a key, Embase is still selectable through the RIS path.
- Add a note under the header. The API needs an **Embase API entitlement** on top of a key; a key alone gets 401/403. Insttoken is optional for on-campus/IP-authenticated use. Limits are 6 req/s, 200 records per page and 500,000 records per query.
- Step 1 syntax: add `:ti,ab` as equivalent to `:ab,ti`. Note that the API accepts the same command language as embase.com, so a query tested in the web UI can be pasted verbatim.
- Step 2: replace the `embase_search.py` call with `python scripts/cli.py search --source embase --query "…" --output embase_q{round}.json --round {round}`. Document exit code 2 (`AUTH_FAIL`), and that it means switching to Step 4.
- Step 3: add `pub_type` (citation-type code: `ar` article, `cp` conference paper, `re` review, …) to the record shape.
- Step 4: replace with `python scripts/cli.py embase-parse --input <export.ris> --output embase_manual.json`. Export instructions: on embase.com select results → Export → **RIS format**, and include the abstract field.
- Add "Step 4b — Abstracts": the API returns them, but RIS exports may not, so run `backfill-abstracts` after dedup (see SKILL.md Screen step 1).

**Step 2: `data_source/wos/guide.md`.** Restructure around two paths, API first:
- **Header/"When active":** either `WOS_STARTER_API_KEY` is set (get one at developer.clarivate.com; the institutional Starter plan allows about 5 req/s), **or** the user can export from webofscience.com in a browser. Move the `cookjohn/wos-skills` + `chrome-devtools` MCP material to an *optional* "Browser-automation export (advanced)" appendix. It is no longer required.
- Step 0: `python scripts/cli.py sources-check`.
- Step 1 syntax: unchanged (the Starter `q` accepts `TS=`/`PY=`/`DT=`), with one addition: "the Starter API searches Core Collection by default (`--wos-db WOS`)".
- Step 2 (API): `python scripts/cli.py search --source wos --query "…" --output wos_q{round}.json --round {round}`. Records have **no abstracts**, so after dedup you **must** run `backfill-abstracts`.
- Step 3 (manual): webofscience.com → Export → **RIS (other reference software)**, record content "Full Record" (includes abstract), up to 1,000 per batch. Then `python scripts/cli.py wos-parse --input savedrecs.ris --output wos_manual.json`. Note that the accession comes from RIS `AN`.
- Step 4 field mapping: add `AN → paper_id` (RIS), Starter `uid → paper_id`, and `types → pub_type`.

**Step 3: `SKILL.md`.** Edits, in file order:
1. Frontmatter: `version: 0.11.0` → `version: 0.12.0`.
2. "Confirm before persisting" `search_state.json` example: add `"wos_config": { "api_key_present": false },` after `wos_session`. In the paragraph below it, replace "Set `embase_config...` and `wos_session.authenticated` from the same availability probes" with "Run `python scripts/cli.py sources-check --state search_state.json`; it writes `embase_config`/`wos_config` (leave `wos_session` as-is, it's kept only for older downstream readers)".
3. Resource-path table. Replace the WoS and Embase rows, and add a sentence above the table: "Run `python scripts/cli.py sources-check` and present its JSON as the table below; `api: false` with `manual_export: true` still means the source is selectable."
   ```
   | Web of Science | `data_source/wos/guide.md` | `WOS_STARTER_API_KEY` set → API; else manual RIS export from webofscience.com |
   | Embase | `data_source/embase/guide.md` | `ELSEVIER_API_KEY` set (+ Embase API entitlement) → API; else manual RIS export from embase.com |
   ```
4. Phase — Search execution block. Replace the `# pubmed / medline / web / embase / scopus` and `# Web of Science` sections with:
   ```bash
   # pubmed / medline / web / embase / wos / scopus — one query-based command
   python scripts/cli.py search --source <source> --query "<query text>" \
     --output "{source}_q{round}.json" --round {round}
   # exit code 2 = AUTH_FAIL (no key / not entitled): switch that source to its manual export

   # Embase / WoS without API access — parse a manual RIS export instead
   python scripts/cli.py embase-parse --input embase_export.ris --output embase_manual.json
   python scripts/cli.py wos-parse    --input savedrecs.ris     --output wos_manual.json
   ```
   Also edit the dedup glob example so it covers the manual files: `--records *_q*.json *_manual.json`.
5. Phase — Screen, standalone step 1. Replace the prose with:
   ```bash
   python scripts/cli.py backfill-abstracts --records all_records_dedup.json [--ncbi-api-key <key>]
   ```
   "Fills missing abstracts from PubMed (by PMID, else by DOI lookup) in place. **Required when WoS ran via the API** (Starter returns no abstracts). Records still missing an abstract stay `null` and go to human review. CrossRef is not consulted."
6. Error handling, "Per-source adapter unavailable" bullet: add "Embase/WoS `AUTH_FAIL` (exit 2) mid-run → offer that source's manual RIS export; never drop the source silently."
7. Delegation & layering: no change. Structured-backend mode still searches PubMed only. Add one sentence to the Resource-path note ("structured-backend mode skips this…"): "Embase/WoS are standalone-mode only for now."

**Step 4:** `tests/test_sources.py` docstring: delete the paragraph about embase/scopus being untested, and replace it with "embase/wos API adapters are covered in test_embase.py/test_wos.py; scopus still calls httpx directly and only its pure parts are covered."

**Step 5: Verify.** Run `python scripts/cli.py --help`, `python scripts/cli.py search --help` and `python scripts/cli.py backfill-abstracts --help`. Check that every flag SKILL.md and the guides mention exists. Then run `python -m pytest -q`: all pass, smoke tests skipped.

**Step 6: Commit**

```bash
git add skills/literature-search/SKILL.md skills/literature-search/data_source/embase/guide.md \
        skills/literature-search/data_source/wos/guide.md skills/literature-search/tests/test_sources.py
git commit -m "literature-search: document Embase/WoS API + manual-export paths (v0.12.0)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 12: Final verification

1. `cd skills/literature-search && python -m pytest -q`. Expected: about 155 passed, 2 skipped (the 119 baseline plus the new tests).
2. `cd ../.. && pytest -q`. The host suite must be unaffected (no host files changed). Expected: same pass count as before the branch.
3. `git grep -n "requests" skills/literature-search/data_source/embase`. Expected: no import left.
4. `git grep -n "_pmid_of" skills/literature-search`. Expected: no hits.
5. If credentials exist: `python -m pytest -m smoke -v`. Paste the result in the PR description, pass or fail.

---

## Open question (decide before or after this plan — not blocking it)

**Should Embase/WoS also reach structured-backend mode?** Today `LE find` searches only PubMed, through `src/living_evidence/tools/sources/pubmed.py`, and runs the fail-closed citation gate on every candidate. There are two options:
- **(a)** Add `embase.py`/`wos.py` source adapters to the host's `tools/sources/` and give `LE find` a `--sources` flag. This is a host-repo spec, and the citation gate's behavior on Embase-only records (no PMID) needs designing.
- **(b)** Let the skill run Embase/WoS standalone-style, then hand the deduped records to the host. This needs a host ingest path for record JSON, which doesn't exist (`LE ingest` is PDF-oriented).

My recommendation is (a), as a separate spec once this lands. It reuses these adapters' parsing logic, ported into the host's `SourceRecord` shape.
