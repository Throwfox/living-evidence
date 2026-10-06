# TTE Paper Search — Web of Science Guide

**Invoked by:** the Protocol (query building) and Search (search execution) phases of `literature-search`'s `SKILL.md` when resource path = Web of Science.
**When this path is active:** always selectable. With `WOS_STARTER_API_KEY` set it runs through Clarivate's **Web of Science Starter API**; without one (or if the key is rejected), the user exports RIS from webofscience.com and this skill parses it (§Step 3).

> Resource path selection happens in Phase 0 of SKILL.md — not here. Start at SKILL.md.

**API:** `GET https://api.clarivate.com/apis/wos-starter/v1/documents` — header `X-ApiKey`, params `q` / `db` / `limit` (≤50) / `page`.
**Limits:** about 5 requests/s on the institutional plan; ≤50 records per page.
**No abstracts:** the Starter API returns metadata only (title, authors, source, year, DOI, PMID, document type). After dedup you **must** run `backfill-abstracts` (§Step 2b), or every WoS record goes to human review at Screen.

---

## Step 0 — Configure the key

Get a key at https://developer.clarivate.com/apis/wos-starter and put it in this skill's own `.env` (gitignored; template in `.env.example`):

```
# skills/literature-search/.env
WOS_STARTER_API_KEY=<key>
```

A trailing ` # comment` on the line is ignored. A real environment variable of the same name overrides the file.

Availability:

```bash
python scripts/cli.py sources-check --state search_state.json
```

`wos.api: true` → API mode. `false` → still selectable through the manual export (§Step 3).

Verify the key end-to-end (live call, 60 records across 2 pages): `python -m pytest -m smoke` from `skills/literature-search/`.

---

## Step 1 — Query Syntax

WoS uses field-tag Boolean queries; the Starter API's `q` takes the same advanced-search syntax as webofscience.com. Core Collection is the default database (`--wos-db WOS`).

**Field tags:**

| Tag | Field |
|---|---|
| `TS=` | Topic (title + abstract + keywords + KeyWords Plus) |
| `TI=` | Title only |
| `AU=` | Author |
| `PY=` | Publication year |
| `DT=` | Document type |
| `SO=` | Source (journal name) |
| `DO=` | DOI |

**Always append document-type exclusion:**
```
NOT DT=(Editorial OR Letter OR "Meeting Abstract" OR Review OR "Book Chapter")
```

**3-query template:**

| # | Style | Template |
|---|---|---|
| 1 | Narrow — TTE explicit | `TS=("target trial emulation" OR "emulated trial") AND TS=({I}) AND TS=({O}) AND TS=({P}) NOT DT=(Editorial OR Letter OR "Meeting Abstract" OR Review)` |
| 2 | Broad — cohort | `TS=({I}) AND TS=({O}) AND TS=(cohort OR observational OR "real-world evidence") AND TS=({P}) NOT DT=(Editorial OR Letter OR "Meeting Abstract" OR Review)` |
| 3 | Data source | `TS=({I}) AND TS=({DS}) AND TS=(effectiveness OR "vaccine effectiveness") NOT DT=(Editorial OR Letter OR "Meeting Abstract" OR Review)` |

**Add year filter** to all queries:
```
AND PY=(2010-{current_year})
```

**Example — Influenza vaccine / claims / ≥65:**
```
Q1: TS=("target trial emulation" OR "emulated trial")
    AND TS=("influenza vaccine" OR "influenza vaccination")
    AND TS=(hospitalization OR complication)
    AND TS=(elderly OR "older adults" OR aged)
    AND PY=(2010-2026)
    NOT DT=(Editorial OR Letter OR "Meeting Abstract" OR Review)

Q2: TS=("influenza vaccine" OR "influenza vaccination")
    AND TS=(hospitalization OR "hospital admission")
    AND TS=(cohort OR observational OR "real-world")
    AND TS=(elderly OR "older adults" OR "65 years")
    AND PY=(2010-2026)
    NOT DT=(Editorial OR Letter OR Review)

Q3: TS=("influenza vaccine" OR "flu vaccine")
    AND TS=("claims data" OR "administrative data" OR "insurance database")
    AND TS=(effectiveness OR "vaccine effectiveness")
    AND PY=(2010-2026)
    NOT DT=(Editorial OR Letter OR Review)
```

---

## Step 2 — Execute Search (API mode)

From `skills/literature-search/`, once per query (Q1, Q2, Q3):

```bash
python scripts/cli.py search --source wos --query '{wos_query}' \
  --max-results 500 --round {round} --output wos_q{round}.json
```

Quote the query with single quotes in bash: WoS queries contain double quotes. The CLI pages 50 at a time and backs off on 429/5xx.

**Exit code 2 = `AUTH_FAIL`.** The key is missing or rejected. Don't retry; switch to §Step 3 and tell the user why.

**Exit code 1 = `QUERY_ERROR`.** WoS rejected the query syntax (e.g. an unbalanced parenthesis); its own message is printed. Fix that clause, re-present the breakdown, and rerun. This isn't a key problem.

### Step 2b — Backfill abstracts (required in API mode)

After cross-source dedup (SKILL.md Phase — Search), before screening:

```bash
python scripts/cli.py backfill-abstracts --records all_records_dedup.json [--ncbi-api-key <key>]
```

This fills abstracts from PubMed, by the record's PMID (the Starter API supplies one for most indexed biomedical papers) or else by DOI lookup. Records still unresolved stay `null` and go to human review.

---

## Step 3 — Manual export fallback

Use this when there's no key, or Step 2 exited with `AUTH_FAIL`:
1. The user runs the query on webofscience.com (Advanced Search → paste the query).
2. Export → **RIS (other reference software)**, record content **Full Record** (includes the abstract), up to 1,000 records per batch.
3. Parse each file:
```bash
python scripts/cli.py wos-parse --input savedrecs.ris --round {round} --output wos_manual.json
```

The accession number is read from RIS `AN` (`WOS:…`); a `UT` tag is also accepted. JSON exports (`.json`) parse the same way.

---

## Step 4 — Record Normalization

Both paths produce the common format:
```json
{
  "paper_id": "WOS:{accession_number}",
  "title": "...",
  "abstract": null,
  "authors": ["Doe, Jane", "..."],
  "year": 2023,
  "journal": "...",
  "doi": "...",
  "pmid": "...",
  "pub_type": "Article",
  "source": "wos",
  "round": 1
}
```

Starter API → common: `uid` → `paper_id`, `title` → `title`, `names.authors[].displayName` → `authors`, `source.publishYear` → `year`, `source.sourceTitle` → `journal`, `identifiers.doi` / `identifiers.pmid` → `doi` / `pmid`, `types` → `pub_type`. `abstract` is always `null` until Step 2b.

RIS export → common: `AN` (or `UT`) → `paper_id`, `TI` → `title`, `AB` → `abstract`, `AU` → `authors`, `PY` → `year`, `T2`/`SO` → `journal`, `DO` → `doi`, `M3` → `pub_type`.

---

## Step 5 — Dedup & Screen (Shared)

Follow `SKILL.md`'s Phase — Search / Phase — Screen sections for cross-source dedup and LLM
screening. WoS records carrying a PMID collapse onto PubMed/MEDLINE/Embase copies of the same
paper. Scoring, snowball, and output are downstream, project-specific steps this skill does not
own (see `SKILL.md`'s "Delegation & layering" section).

In the Search Summary block, record:
- Resource path: **Web of Science**
- Access: Starter API / manual RIS export
- Database: Core Collection
- Query strings used (all 3)
- Total retrieved per query / after dedup

---

## Appendix — Browser-automation export (optional, advanced)

If neither the API nor a manual export is practical, the export can be driven through Chrome. This
needs the third-party `cookjohn/wos-skills` skills plus the `chrome-devtools` MCP server, and an
active institutional WoS session in Chrome:

```bash
git clone https://github.com/cookjohn/wos-skills.git /tmp/wos-skills
cp -r /tmp/wos-skills/skills/ /tmp/wos-skills/agents/ .claude/
claude mcp add chrome-devtools -- npx -y chrome-devtools-mcp@latest \
  --ignoreDefaultChromeArg=--enable-automation \
  --ignoreDefaultChromeArg=--disable-infobars \
  --chromeArg=--disable-blink-features=AutomationControlled
```

Then `/wos-search {query}`, paginate with `/wos-navigate-pages N`, and `/wos-export ris`; parse the
result with `wos-parse` as in §Step 3. If the browser session drops mid-search, resume from the
last exported page; if it can't be restored, log WoS as incomplete and continue with the other
sources.
