# TTE Paper Search — Web Search Guide

**Invoked by:** the Protocol (query building) and Search (search execution) phases of `literature-search`'s `SKILL.md` when resource path = Web Search.
**When this path is active:** Paperclip is unavailable or unauthenticated, and no CSV/Excel file was provided in Phase 0.

> Resource path selection happens in Phase 0 of SKILL.md — not here. Start at SKILL.md.

---

## Step 1 — Extract PICO + Data Source

| Field | Description | Example |
|---|---|---|
| `research_objective` | What is studied | "RSV vaccine effectiveness in veterans ≥60" |
| `P` | Population + age | "Veterans aged ≥60, enrolled VHA" |
| `I` | Intervention + dose | "RSVPreF3 or RSVpreF, single dose" |
| `C` | Comparator | "Unvaccinated" |
| `O` | Primary + secondary outcomes | "PCR-confirmed RSV; RSV hospitalization" |
| `data_source_type` | claims / EHR / registry | "VHA EHR" |

---

## Step 2 — Build PubMed Queries

Use MeSH `[mh]`, title/abstract `[tiab]`, and publication type `[pt]` field tags.

**Base TTE filter** (always append):
```
NOT review[pt] NOT meta-analysis[pt] NOT systematic review[pt]
AND (free full text[sb] OR hasabstract[sb])
```

**Run 3 variants per search:**

| # | Type | Focus |
|---|---|---|
| 1 | Narrow | `"target trial emulation"[tiab] AND [Intervention][tiab] AND [Outcome][tiab]` |
| 2 | Broad | `[Intervention][mh] AND [Outcome][tiab] AND (cohort[tiab] OR observational[tiab])` |
| 3 | Data source | `[Intervention][tiab] AND [Data Source][tiab] AND effectiveness[tiab]` |

**Example — Influenza vaccine / claims / aged ≥65:**
```
(influenza vaccine[mh] OR influenza vaccination[tiab]) AND
(hospitalization[tiab] OR complication[tiab]) AND
(target trial emulation[tiab] OR cohort[tiab] OR observational study[tiab]) AND
aged[tiab]
NOT review[pt] NOT meta-analysis[pt]
AND free full text[sb]
```

**Example — COVID-19 mRNA 4th dose / SARD / EHR:**
```
(COVID-19 vaccines[mh] OR mRNA vaccine[tiab]) AND
(autoimmune[tiab] OR rheumatic disease[tiab]) AND
(target trial emulation[tiab] OR emulated trial[tiab] OR observational[tiab])
NOT review[pt] NOT meta-analysis[pt]
AND hasabstract[sb]
```

---

## Step 3 — Search Platforms

**Minimum:** PubMed + one additional platform for every search.

| Platform | URL | Best For |
|---|---|---|
| PubMed | pubmed.ncbi.nlm.nih.gov | Biomedical, vaccines, pharmacoepi |
| Semantic Scholar | semanticscholar.org | AI-indexed, cross-domain |
| Scopus | scopus.com | Multidisciplinary, citation tracking |
| Europe PMC | europepmc.org | Open-access biomedical |

Use `WebSearch` or `WebFetch` with their public APIs to search Semantic Scholar and Scopus.

| Domain | Primary | Secondary |
|---|---|---|
| Vaccines / infectious disease | PubMed | Semantic Scholar |
| Drug / pharmacoepi | PubMed | Scopus |
| EHR / claims studies | PubMed | Semantic Scholar |

---

## Step 4 — Filter

**Include:**
- Observational study applying TTE or emulated trial to real patient data
- Real-world data source (EHR, claims, registry, cohort)
- Accessible full text or abstract

**Exclude:**
- Publication type: review, systematic review, meta-analysis
- Papers that propose or validate TTE method without real-patient application
- Conference abstracts with no accessible content
- Zero PICO overlap

---

## Step 4.5 — Extract PICO from Retrieved Papers

For each paper that passes Step 4 filters, extract PICO by reading its abstract:

```bash
# Fetch abstract via PubMed E-utilities (replace PMID with actual ID)
# Use WebFetch or the pubmed-database skill for batch retrieval
```

Extract and record for each paper:

- Study design (TTE / emulated trial / cohort / other)
- Population and age group
- Intervention or vaccine type and dose
- Comparator group
- Primary outcome with definition
- Data source type (claims / EHR / registry)

Build `scored_papers.csv` with columns: `pmid`, `title`, `P`, `I`, `C`, `O`, `DS`, `completeness`, `tte_bonus`.

Scoring criteria are in SKILL.md Step 5.

---

## Step 5 — Score (downstream, not owned by this skill)

Scoring is a project-specific downstream step (see `SKILL.md`'s "Delegation & layering" section) —
this skill's own scope ends at screening.

---

## Step 6 — Score & Filter Script (downstream example — not owned by this skill)

```bash
python scripts/score_filter_sort.py \
  --input scored_papers.csv --output selected.csv
```

---

## Step 7 — Download Full-Text PDFs

Run `scripts/download_papers_tte.py` for selected PMIDs:

```bash
# From a PMID list (one per line)
python scripts/download_papers_tte.py \
  --sample-id RSV_001 --pmids pmids.txt

# From selected CSV (must have PMID column)
python scripts/download_papers_tte.py \
  --sample-id RSV_001 --pmids selected.csv

# Custom output dir
python scripts/download_papers_tte.py \
  --sample-id RSV_001 --pmids selected.csv \
  --out-dir papers --fail-file RSV_001_failed.txt
```

**Download strategy:**
1. DOI resolution — batch NCBI idconv (50 PMIDs/request)
2. Unpaywall (open-access, legal) — checked first
3. Sci-Hub — fallback only; use where legally permitted

**Dependencies:**
```bash
pip install requests beautifulsoup4
pip install pymupdf   # optional — enables .txt extraction from PDFs
```

---

## Step 8 — Output (downstream, not owned by this skill)

Output/PRISMA reporting is a project-specific downstream step (see `SKILL.md`'s "Delegation &
layering" section). In this skill's own Search Summary block, record:
- Resource path: **Web Search**
- PubMed query strings
- Platforms searched
- Total found / after dedup / selected
