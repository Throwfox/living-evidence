# TTE Paper Search — CSV/Excel Database Guide

**Invoked by:** Phase 1 (query building) and Phase 2 (search execution) of `/tte-paper-search` when resource path = CSV/Excel Database.
**When this path is active:** User provided a `.csv` or `.xlsx` file path in Phase 0.
Run this path **first**; supplement with Paperclip or Web only if results are insufficient.

> Resource path selection happens in Phase 0 of SKILL.md — not here. Start at SKILL.md.

---

## Step 1 — Inspect the Database

```bash
python -c "
import pandas as pd
path = '<path_to_your_database.csv>'
df = pd.read_csv(path, encoding='utf-8-sig', nrows=3)
print('Columns:', df.columns.tolist())
print('Year range:', df['Year'].min(), '-', df['Year'].max())
print('Total rows:', len(pd.read_csv(path, encoding='utf-8-sig')))
"
```

Standard column mapping for the TTE extraction database:

| PICO | Columns searched by `search_database.py` |
|---|---|
| P | Population, InclusionCriteria, Age Inlcusion, Region |
| I | TreatmentGroup, Vaccine Type, ClinicalDomain, DoseSchedule, identify the exposure |
| C | ComparatorGroup, ComparatorDetails |
| O | PrimaryOutcome, SecondaryOutcomes, outcomes definations |
| DS | DataSourceType, DataSourceName_norm |
| TTE bonus | Mentioned (value "explicit"), Methods, Methods.detail |

> **Note:** "Age Inlcusion" and "outcomes definations" match the actual column names in the database (including the typos). `search_database.py` uses these exact strings for column matching.

---

## Step 2 — Run PICO Keyword Search

```bash
python .claude/skills/tte-paper-search/data_source/database/search_database.py \
  --db <path_to_database.csv> \
  --P "<population keywords, comma-separated>" \
  --I "<intervention keywords>" \
  --C "<comparator keywords>" \
  --O "<outcome keywords>" \
  --DS "<data source: claims / ehr / registry>" \
  --output db_candidates.csv \
  --min-combined 8
```

**Keyword tips:**
- Use comma-separated terms for OR matching within a component: `--I "influenza vaccine,influenza vaccination"`
- Omitting a component (`--P ""`) defaults to score 0.75 for that component (unknown, not penalised)
- Start permissive (`--min-combined 6`), then tighten after reviewing candidates

**Example — Influenza vaccine / claims / ≥65:**
```bash
python .claude/skills/tte-paper-search/data_source/database/search_database.py \
  --db Extracted_database_0420.csv \
  --P "65,older,elderly" \
  --I "influenza vaccine,influenza vaccination" \
  --C "unvaccinated" \
  --O "hospitalization" \
  --DS "claims" \
  --min-combined 8 \
  --output flu_claims_candidates.csv
```

**Example — RSV vaccine / EHR / adults ≥60:**
```bash
python .claude/skills/tte-paper-search/data_source/database/search_database.py \
  --db Extracted_database_0420.csv \
  --P "adults,60,older" \
  --I "RSV,respiratory syncytial" \
  --C "unvaccinated" \
  --O "hospitalization,infection" \
  --DS "ehr" \
  --min-combined 8 \
  --output rsv_ehr_candidates.csv
```

---

## Step 3 — Review Candidates

Open `db_candidates.csv`. Key columns to check:
- `P_score`, `I_score`, `C_score`, `O_score`, `DS_score` — automated scores
- `Population`, `TreatmentGroup`, `ComparatorGroup`, `PrimaryOutcome` — verify score is correct
- `Objectives` — check research objective aligns with yours

For borderline papers, open the original database and check: `Methods`, `SensitivityAnalyses`, `SubgroupAnalyses`.

---

## Step 4 — Manual Score Adjustment

If a keyword matched in a wrong context, correct the score directly in `db_candidates.csv`, then re-run the scoring script:

```bash
# The script auto-detects P_score vs P column names
python .claude/skills/tte-paper-search/scripts/score_filter_sort.py \
  --input db_candidates.csv --output db_selected.csv
```

---

## Step 5 — Score & Filter Script (Shared)

Already applied in Step 2. If supplementing with other sources, merge all candidates first:

```bash
python .claude/skills/tte-paper-search/scripts/score_filter_sort.py \
  --input merged_candidates.csv --output final_selected.csv
```

---

## Step 6 — Access Links

**Skip this step if the output CSV already contains `doi` or `Id`/`pmid` columns from the database** — build links directly from those values when rendering Step 7 output.

If the database does not include these columns, build links manually:

- If `doi` column exists: `https://doi.org/<doi>`
- If `Id` or `pmid` column exists: `https://pubmed.ncbi.nlm.nih.gov/<pmid>/`
- Otherwise: search by title on PubMed

---

## Step 7 — Output (Shared)

Follow Step 8 in `SKILL.md` for the structured markdown format.

**If TTE framework columns are present in the output CSV** (e.g. `InclusionCriteria`, `ExclusionCriteria`, `ExposureAscertainment`, `OutcomeCodes`, `StudyType`, `DataSourceName_norm`), populate the **TTE Framework** block directly from those values — do not leave them blank or write "see source."

The output CSV from `search_database.py` includes these columns when they exist in the database:

| Output column | Maps to TTE Framework field |
| --- | --- |
| `StudyType` + `Mentioned` | Design |
| `DataSourceType` + `DataSourceName_norm` | Data source |
| `InclusionCriteria` + `ExclusionCriteria` | Eligibility defined |
| `ExposureAscertainment` | Exposure ascertainment |
| `OutcomeCodes` + `PrimaryOutcome` | Outcome definition |

In the Search Summary block, record:
- Resource path: **CSV/Excel Database**
- Database file name and date range
- PICO keywords used per component
- Total papers in database → candidates after keyword filter → selected
