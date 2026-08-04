# TTE Paper Search — PubMed Guide

**Invoked by:** the Protocol (query building) and Search (search execution) phases of `literature-search`'s `SKILL.md` when resource path = PubMed.
**When this path is active:** Selected as a database source in Phase 0. Always available — no authentication required.
**Scope:** Full PubMed index — includes MEDLINE-indexed journals, in-process citations, PMC-only articles, and author manuscripts. Broader than the MEDLINE path. Use when maximising recall; use the MEDLINE path when restricting to fully peer-reviewed MEDLINE-indexed journals.

> Resource path selection happens in Phase 0 of SKILL.md — not here. Start at SKILL.md.

**Skill dependency:** This path invokes the `pubmed-database` skill for query execution and batch abstract retrieval. Invoke it before running Phase 2:
```
Skill("pubmed-database")
```

---

## Step 1 — Query Syntax

PubMed queries use MeSH headings `[mh]`, title/abstract `[tiab]`, and publication type `[pt]` field tags.

**Always append this exclusion block** to every query:
```
NOT ( letter[pt] OR comment[pt] OR editorial[pt] OR preprint[pt]
      OR "letter to the editor"[ti] OR correspondence[ti] OR reply[ti]
      OR "response to"[ti] )
```

**3-query template (build from confirmed PICO):**

| # | Style | Template |
|---|---|---|
| 1 | Narrow — TTE explicit | `("target trial emulation"[tiab] OR "emulated trial"[tiab]) AND {I}[tiab] AND {O}[tiab] AND {P}[tiab]` |
| 2 | Broad — cohort | `{I}[mh] AND {O}[tiab] AND (cohort[tiab] OR observational[tiab] OR "real-world"[tiab]) AND {P}[tiab]` |
| 3 | Data source | `{I}[tiab] AND {DS}[tiab] AND (effectiveness[tiab] OR "vaccine effectiveness"[tiab])` |

**Example — Influenza vaccine / claims / ≥65:**
```
Q1: ("target trial emulation"[tiab] OR "emulated trial"[tiab])
    AND ("influenza vaccine"[tiab] OR "influenza vaccination"[tiab])
    AND (hospitalization[tiab] OR complication[tiab])
    AND (aged[tiab] OR elderly[tiab] OR "older adults"[tiab])
    NOT (letter[pt] OR comment[pt] OR editorial[pt] OR preprint[pt])

Q2: ("influenza vaccines"[mh] OR "influenza vaccination"[tiab])
    AND (hospitalization[tiab] OR "hospital admission"[tiab])
    AND (cohort[tiab] OR observational[tiab])
    AND (aged[mh] OR "65 years"[tiab])
    NOT (letter[pt] OR comment[pt] OR editorial[pt] OR preprint[pt])

Q3: ("influenza vaccine"[tiab] OR "flu vaccine"[tiab])
    AND ("claims data"[tiab] OR "administrative data"[tiab] OR "insurance claims"[tiab])
    AND (effectiveness[tiab] OR "vaccine effectiveness"[tiab])
    NOT (letter[pt] OR comment[pt] OR editorial[pt] OR preprint[pt])
```

---

## Step 2 — Execute Search via pubmed-database Skill

The `pubmed-database` skill provides direct E-utilities access with advanced Boolean/MeSH support.

```
Skill("pubmed-database")
```

Follow the skill's instructions for:
- `esearch` — retrieve PMIDs for each query
- `efetch` — batch-fetch abstracts (up to 200 PMIDs per request)
- Citation management — export to CSV/JSON

**Direct E-utilities fallback** (if skill unavailable):
```bash
# Search — returns PMIDs
curl -s "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi?\
db=pubmed&term={encoded_query}&retmode=json&retmax=500" \
  | python3 -c "import sys,json; d=json.load(sys.stdin); print('\n'.join(d['esearchresult']['idlist']))"

# Fetch abstracts for PMID list
curl -s "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi?\
db=pubmed&id={pmid_list}&retmode=xml&rettype=abstract"
```

---

## Step 3 — Record Normalization

For each retrieved record, extract into the common format:
```json
{
  "paper_id": "PMID:{pmid}",
  "title": "...",
  "abstract": "...",
  "authors": ["LastName FM", "..."],
  "year": 2023,
  "journal": "...",
  "doi": "...",
  "source": "pubmed",
  "round": 1
}
```

---

## Step 4 — Dedup & Screen (Shared)

Follow `SKILL.md`'s Phase — Search / Phase — Screen sections for cross-source dedup and LLM
screening. No source-specific steps beyond normalization. Scoring, snowball, and output are
downstream, project-specific steps this skill does not own (see `SKILL.md`'s "Delegation &
layering" section).

In the Search Summary block, record:
- Resource path: **PubMed**
- Query strings used (all 3)
- Total retrieved per query / after dedup
