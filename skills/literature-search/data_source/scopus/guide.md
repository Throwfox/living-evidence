# TTE Paper Search — Scopus Guide

**Invoked by:** the Protocol (query building) and Search (search execution) phases of `literature-search`'s `SKILL.md` when resource path = Scopus.
**When this path is active:** `SCOPUS_API_KEY` is set in the environment (institutional subscription required).

> Resource path selection happens in Phase 0 of SKILL.md — not here. Start at SKILL.md.

**API base URL:** `https://api.elsevier.com/content/search/scopus`  
**Auth:** `X-ELS-APIKey` header (required); `X-ELS-Insttoken` header (optional).  
**Docs:** https://dev.elsevier.com/documentation/ScopusSearchAPI.wadl

---

## Step 0 — Availability Check (Phase 0)

```bash
python3 -c "import os; print('ok' if os.environ.get('SCOPUS_API_KEY') else 'missing')"
```

- `ok` → proceed; set `resource_path: scopus`
- `missing` → skip Scopus for this run

---

## Step 1 — Query Syntax

Scopus uses its own field-tag query language (**Scopus Search API syntax**).

**Key field codes:**

| Code | Field |
|---|---|
| `TITLE-ABS-KEY(...)` | Title, abstract, and keywords combined |
| `TITLE(...)` | Title only |
| `ABS(...)` | Abstract only |
| `AUTH(...)` | Author name |
| `PUBYEAR > YYYY` | Publication year filter |
| `DOCTYPE(...)` | Document type |
| `LANGUAGE(english)` | Language limit |

**Document type exclusions** (always append):
```
AND NOT DOCTYPE(ed OR le OR no OR cp)
```
(`ed` = editorial, `le` = letter, `no` = note, `cp` = conference paper)

**3-query template:**

| # | Style | Template |
|---|---|---|
| 1 | Narrow — TTE explicit | `TITLE-ABS-KEY("target trial emulation" OR "emulated trial") AND TITLE-ABS-KEY({I}) AND TITLE-ABS-KEY({O}) AND TITLE-ABS-KEY({P}) AND PUBYEAR > {year1} AND LANGUAGE(english) AND NOT DOCTYPE(ed OR le OR no OR re)` |
| 2 | Broad — cohort | `TITLE-ABS-KEY({I}) AND TITLE-ABS-KEY({O}) AND TITLE-ABS-KEY(cohort OR observational OR "real-world evidence") AND TITLE-ABS-KEY({P}) AND PUBYEAR > {year1} AND LANGUAGE(english) AND NOT DOCTYPE(ed OR le OR no OR re)` |
| 3 | Data source | `TITLE-ABS-KEY({I}) AND TITLE-ABS-KEY({DS}) AND TITLE-ABS-KEY(effectiveness OR "vaccine effectiveness") AND PUBYEAR > {year1} AND LANGUAGE(english) AND NOT DOCTYPE(ed OR le OR no)` |

**Example — Influenza vaccine / claims / ≥65:**
```
Q1: TITLE-ABS-KEY("target trial emulation" OR "emulated trial")
    AND TITLE-ABS-KEY("influenza vaccine" OR "influenza vaccination")
    AND TITLE-ABS-KEY(hospitalization OR "hospital admission")
    AND TITLE-ABS-KEY(elderly OR "older adults" OR "65 years")
    AND PUBYEAR > 2009 AND LANGUAGE(english)
    AND NOT DOCTYPE(ed OR le OR no OR re)

Q2: TITLE-ABS-KEY("influenza vaccine" OR "influenza vaccination")
    AND TITLE-ABS-KEY(hospitalization)
    AND TITLE-ABS-KEY(cohort OR observational OR "real-world")
    AND TITLE-ABS-KEY(elderly OR aged OR "65 years")
    AND PUBYEAR > 2009 AND LANGUAGE(english)
    AND NOT DOCTYPE(ed OR le OR no OR re)

Q3: TITLE-ABS-KEY("influenza vaccine" OR "flu vaccine")
    AND TITLE-ABS-KEY("claims data" OR "administrative data" OR "insurance database")
    AND TITLE-ABS-KEY(effectiveness OR "vaccine effectiveness")
    AND PUBYEAR > 2009 AND LANGUAGE(english)
    AND NOT DOCTYPE(ed OR le OR no)
```

---

## Step 2 — Execute Search via scopus_client.py

```bash
python data_source/scopus/scopus_client.py \
  --query "{scopus_query}" \
  --max-results 500 \
  --output scopus_q1.json
```

Run once per query (Q1, Q2, Q3). Merge outputs in Phase 2 dedup step.

---

## Step 3 — Record Normalization

`scopus_client.py` outputs records in common format:
```json
{
  "paper_id": "SCOPUS:{scopus_id}",
  "title": "...",
  "abstract": "...",
  "authors": ["AuthName", "..."],
  "year": 2023,
  "journal": "...",
  "doi": "...",
  "source": "scopus",
  "round": 1
}
```

---

## Step 4 — Dedup & Screen (Shared)

Follow `SKILL.md`'s Phase — Search / Phase — Screen sections for cross-source dedup and LLM
screening. Scoring, snowball, and output are downstream, project-specific steps this skill does not
own (see `SKILL.md`'s "Delegation & layering" section).

In the Search Summary block, record:
- Resource path: **Scopus**
- Query strings used (all 3, in Scopus syntax)
- Total retrieved per query / after dedup
