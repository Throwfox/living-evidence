# TTE Paper Search — MEDLINE Guide

**Invoked by:** the Protocol (query building) and Search (search execution) phases of `literature-search`'s `SKILL.md` when resource path = MEDLINE.
**When this path is active:** Selected as a database source in Phase 0. Always available — no authentication required.
**Scope:** MEDLINE-indexed journals only (`medline[sb]` filter). Excludes in-process citations, PMC-only articles, author manuscripts, and preprints. Use when the protocol requires a strictly peer-reviewed, MEDLINE-indexed corpus — standard for formal systematic reviews.

> Difference from PubMed path: the MEDLINE path appends `medline[sb]` to every query and labels records `source: "medline"`. Use PubMed path for maximum recall; use MEDLINE path for PRISMA-compliant multi-database SLRs.

> Resource path selection happens in Phase 0 of SKILL.md — not here. Start at SKILL.md.

**Skill dependency:** Invokes the `pubmed-database` skill for query execution (same E-utilities endpoint, different filter):
```
Skill("pubmed-database")
```

---

## Step 1 — Query Syntax

Identical to the PubMed path with two mandatory additions:
1. Append `AND medline[sb]` to every query
2. Omit `preprint[pt]` exclusion — `medline[sb]` already excludes preprints

**Always append this exclusion block:**
```
AND medline[sb]
NOT ( letter[pt] OR comment[pt] OR editorial[pt] )
```

**3-query template:**

| # | Style | Template |
|---|---|---|
| 1 | Narrow — TTE explicit | `("target trial emulation"[tiab] OR "emulated trial"[tiab]) AND {I}[tiab] AND {O}[tiab] AND {P}[tiab] AND medline[sb] NOT (letter[pt] OR comment[pt] OR editorial[pt])` |
| 2 | Broad — cohort | `{I}[mh] AND {O}[tiab] AND (cohort[tiab] OR observational[tiab]) AND {P}[tiab] AND medline[sb] NOT (letter[pt] OR comment[pt] OR editorial[pt])` |
| 3 | Data source | `{I}[tiab] AND {DS}[tiab] AND effectiveness[tiab] AND medline[sb] NOT (letter[pt] OR comment[pt] OR editorial[pt])` |

**Example — Influenza vaccine / claims / ≥65:**
```
Q1: ("target trial emulation"[tiab] OR "emulated trial"[tiab])
    AND ("influenza vaccine"[tiab] OR "influenza vaccination"[tiab])
    AND (hospitalization[tiab] OR complication[tiab])
    AND (aged[tiab] OR elderly[tiab])
    AND medline[sb]
    NOT (letter[pt] OR comment[pt] OR editorial[pt])
```

---

## Step 2 — Execute Search via pubmed-database Skill

```
Skill("pubmed-database")
```

Same execution pattern as the PubMed path — use `esearch` + `efetch` E-utilities. The `medline[sb]` filter is part of the query string.

**Direct E-utilities fallback:**
```bash
curl -s "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi?\
db=pubmed&term={encoded_query_with_medline_sb}&retmode=json&retmax=500" \
  | python3 -c "import sys,json; d=json.load(sys.stdin); print('\n'.join(d['esearchresult']['idlist']))"
```

---

## Step 3 — Record Normalization

Same as PubMed path, but set `source: "medline"`:
```json
{
  "paper_id": "PMID:{pmid}",
  "title": "...",
  "abstract": "...",
  "authors": ["LastName FM", "..."],
  "year": 2023,
  "journal": "...",
  "doi": "...",
  "source": "medline",
  "round": 1
}
```

---

## Step 4 — Dedup & Screen (Shared)

Follow `SKILL.md`'s Phase — Search / Phase — Screen sections for cross-source dedup and LLM
screening. Scoring, snowball, and output are downstream, project-specific steps this skill does not
own (see `SKILL.md`'s "Delegation & layering" section).

In the Search Summary block, record:
- Resource path: **MEDLINE**
- Note: restricted to MEDLINE-indexed journals (`medline[sb]`)
- Query strings used (all 3)
- Total retrieved per query / after dedup
