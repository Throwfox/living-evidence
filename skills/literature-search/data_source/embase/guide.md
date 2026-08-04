# TTE Paper Search — Embase Guide

**Invoked by:** the Protocol (query building) and Search (search execution) phases of `literature-search`'s `SKILL.md` when resource path = Embase.
**When this path is active:** `ELSEVIER_API_KEY` is set in the environment (institutional subscription required).

> Resource path selection happens in Phase 0 of SKILL.md — not here. Start at SKILL.md.

**API base URL:** `https://api.elsevier.com/content/embase/article`  
**Auth:** `X-ELS-APIKey` header (required); `X-ELS-Insttoken` header (optional — enables full abstract access for institutional subscribers).

---

## Step 0 — Availability Check (Phase 0)

```bash
python3 -c "import os; print('ok' if os.environ.get('ELSEVIER_API_KEY') else 'missing')"
```

- `ok` → proceed; set `resource_path: embase`
- `missing` → offer two options:
  1. Set `ELSEVIER_API_KEY` and re-run
  2. Provide a manually exported RIS file from embase.com (see §Fallback below)

---

## Step 1 — Query Syntax

Embase uses its own query language with **EMTREE** (Elsevier's controlled vocabulary). Queries use `/exp` to explode a term (include narrower EMTREE concepts) and `:ab,ti` to restrict to abstract/title fields.

**Key operators:**
| Syntax | Meaning |
|---|---|
| `'term'/exp` | EMTREE heading + all narrower terms |
| `'term':ab,ti` | Free-text in abstract or title |
| `AND`, `OR`, `NOT` | Boolean operators |
| `[english]/lim` | Language limit |
| `[humans]/lim` | Human studies limit |
| `[{year1}-{year2}]/py` | Publication year range |
| `/it` | Index term (document type filter) |

**Publication type exclusions** (always append):
```
NOT ('editorial'/it OR 'letter'/it OR 'note'/it
     OR 'conference abstract'/it OR 'review'/it OR 'systematic review'/it)
```

**3-query template:**

| # | Style | Template |
|---|---|---|
| 1 | Narrow — TTE explicit | `('target trial emulation'/exp OR 'target trial emulation':ab,ti OR 'emulated trial':ab,ti) AND {I_emtree}/exp AND {O_emtree}/exp AND {P_emtree}/exp AND [english]/lim AND [humans]/lim AND [{year1}-{year2}]/py NOT ('editorial'/it OR 'letter'/it OR 'review'/it OR 'conference abstract'/it)` |
| 2 | Broad — cohort | `{I_emtree}/exp AND {O_emtree}/exp AND ('cohort analysis'/exp OR 'observational study':ab,ti OR 'real world evidence':ab,ti) AND {P_emtree}/exp AND [english]/lim AND [humans]/lim AND [{year1}-{year2}]/py NOT ('editorial'/it OR 'letter'/it OR 'review'/it)` |
| 3 | Data source | `({I_text}:ab,ti OR {I_synonym}:ab,ti) AND ({DS_text}:ab,ti) AND (effectiveness:ab,ti OR 'vaccine effectiveness':ab,ti) AND [english]/lim AND [humans]/lim AND [{year1}-{year2}]/py NOT ('editorial'/it OR 'letter'/it)` |

**Example — Influenza vaccine / claims / ≥65:**
```
Q1: ('target trial emulation':ab,ti OR 'emulated trial':ab,ti)
    AND 'influenza vaccine'/exp
    AND 'hospitalization'/exp
    AND 'aged'/exp
    AND [english]/lim AND [humans]/lim AND [2010-2026]/py
    NOT ('editorial'/it OR 'letter'/it OR 'review'/it OR 'conference abstract'/it)

Q2: 'influenza vaccine'/exp
    AND 'hospitalization'/exp
    AND ('cohort analysis'/exp OR 'observational study':ab,ti)
    AND ('aged 65 and over'/exp OR 'elderly':ab,ti)
    AND [english]/lim AND [humans]/lim AND [2010-2026]/py
    NOT ('editorial'/it OR 'letter'/it OR 'review'/it)

Q3: ('influenza vaccine':ab,ti OR 'flu vaccine':ab,ti)
    AND ('claims data':ab,ti OR 'administrative data':ab,ti OR 'insurance claims':ab,ti)
    AND (effectiveness:ab,ti OR 'vaccine effectiveness':ab,ti)
    AND [english]/lim AND [humans]/lim AND [2010-2026]/py
    NOT ('editorial'/it OR 'letter'/it)
```

> **EMTREE tip:** When uncertain of EMTREE heading for an intervention, combine `/exp` and `:ab,ti` — e.g. `'respiratory syncytial virus vaccine'/exp OR 'RSV vaccine':ab,ti`.

---

## Step 2 — Execute Search via embase_search.py

```bash
python data_source/embase/embase_search.py \
  --query "{embase_query}" \
  --max-results 500 \
  --output embase_q1.json
```

Run once per query (Q1, Q2, Q3). Merge outputs in Phase 2 dedup step.

---

## Step 3 — Record Normalization

`embase_search.py` outputs records already in common format:
```json
{
  "paper_id": "EMBASE:{embase_id}",
  "title": "...",
  "abstract": "...",
  "authors": ["LastName FM", "..."],
  "year": 2023,
  "journal": "...",
  "doi": "...",
  "pmid": "...",
  "source": "embase",
  "round": 1
}
```

---

## Step 4 — Manual RIS Fallback

If API auth fails (401/403), offer manual export:
1. Instruct user: search on embase.com, export results as RIS
2. Accept RIS file path from user
3. Parse with:
```bash
python data_source/embase/embase_search.py \
  --ris {path_to_ris} --output embase_manual.json
```

---

## Step 5 — Dedup & Screen (Shared)

Follow `SKILL.md`'s Phase — Search / Phase — Screen sections for cross-source dedup and LLM
screening. Scoring, snowball, and output are downstream, project-specific steps this skill does not
own (see `SKILL.md`'s "Delegation & layering" section).

In the Search Summary block, record:
- Resource path: **Embase**
- Auth method: API key / manual RIS
- Query strings used (all 3, in Embase syntax)
- Total retrieved per query / after dedup
