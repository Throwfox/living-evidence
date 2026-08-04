# TTE Paper Search — Web of Science Guide

**Invoked by:** the Protocol (query building) and Search (search execution) phases of `literature-search`'s `SKILL.md` when resource path = Web of Science.
**When this path is active:** `chrome-devtools` MCP is registered and user confirms an active institutional WoS session in Chrome.

> Resource path selection happens in Phase 0 of SKILL.md — not here. Start at SKILL.md.

**Skill dependency:** Requires the `cookjohn/wos-skills` skills installed under `.claude/`:
```bash
git clone https://github.com/cookjohn/wos-skills.git /tmp/wos-skills
cp -r /tmp/wos-skills/skills/ /tmp/wos-skills/agents/ .claude/
```
And the `chrome-devtools-mcp` server registered:
```bash
claude mcp add chrome-devtools -- npx -y chrome-devtools-mcp@latest \
  --ignoreDefaultChromeArg=--enable-automation \
  --ignoreDefaultChromeArg=--disable-infobars \
  --chromeArg=--disable-blink-features=AutomationControlled
```

---

## Step 0 — Availability Check (Phase 0)

```bash
claude mcp list | grep chrome-devtools
```

- Found → ask user: "Do you have an active Web of Science session open in Chrome?" 
  - Yes → proceed; set `resource_path: wos`
  - No → instruct user to open Chrome and log in to Web of Science with their institutional account, then return
- Not found → print setup instructions above; skip WoS for this run

---

## Step 1 — Query Syntax

WoS uses field-tag Boolean queries. Core Collection is the default database.

**Field tags:**

| Tag | Field |
|---|---|
| `TS=` | Topic (title + abstract + keywords + KeyWords Plus) |
| `TI=` | Title only |
| `AU=` | Author |
| `PY=` | Publication year |
| `DT=` | Document type |
| `SO=` | Source (journal name) |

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

## Step 2 — Execute Search

Run each query via the `wos-search` skill:
```
/wos-search {query_string}
```

If results exceed one page, paginate:
```
/wos-navigate-pages 2
/wos-navigate-pages 3
# ... continue until all pages collected
```

**Result volume cap:** If any single query returns >500 results, narrow with additional PICO terms before paginating — browser-driven pagination is slow.

---

## Step 3 — Export Results

Export all results to JSON or RIS for parsing:
```
/wos-export json
```
or
```
/wos-export ris
```

Parse exported file using `data_source/wos/wos_export.py`:
```bash
python data_source/wos/wos_export.py \
  --input wos_export.json --output wos_records.json
```

---

## Step 4 — Record Normalization

Each WoS record maps to the common format:
```json
{
  "paper_id": "WOS:{accession_number}",
  "title": "...",
  "abstract": "...",
  "authors": ["LastName FM", "..."],
  "year": 2023,
  "journal": "...",
  "doi": "...",
  "pmid": "...",
  "source": "wos",
  "round": 1
}
```

WoS fields → common:
- `UT` → `paper_id` (prefix `WOS:`)
- `TI` → `title`
- `AB` → `abstract`
- `AU` → `authors`
- `PY` → `year`
- `SO` → `journal`
- `DI` → `doi`
- `PM` → `pmid` (present in Core Collection records that are also in PubMed)

---

## Step 5 — Fallback

If the browser session drops mid-search:
1. Prompt user to refresh the WoS session in Chrome
2. Resume from the last successfully exported page
3. If session cannot be restored → log WoS as incomplete in `provenance.md`; continue with remaining paths

---

## Step 6 — Dedup & Screen (Shared)

Follow `SKILL.md`'s Phase — Search / Phase — Screen sections for cross-source dedup and LLM
screening. Scoring, snowball, and output are downstream, project-specific steps this skill does not
own (see `SKILL.md`'s "Delegation & layering" section).

In the Search Summary block, record:
- Resource path: **Web of Science**
- Database: Core Collection
- Query strings used (all 3)
- Total retrieved per query / after dedup
