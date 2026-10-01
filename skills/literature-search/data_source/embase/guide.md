# TTE Paper Search — Embase Guide

**Invoked by:** the Protocol (query building) and Search (search execution) phases of `literature-search`'s `SKILL.md` when resource path = Embase.
**When this path is active:** always selectable. With an API key it runs through the Embase Search API; without one (or if the key is rejected), the user exports RIS from embase.com and this skill parses it (§Step 4).

> Resource path selection happens in Phase 0 of SKILL.md — not here. Start at SKILL.md.

**API:** `GET https://api.elsevier.com/content/embase/article` (Elsevier *Embase API Getting Started Guide* v3, June 2024).
**Auth:** `X-ELS-APIKey` (required) + `X-ELS-Insttoken` (optional — off-campus/institutional access). A key alone is not enough: the institution needs an **Embase API entitlement**, otherwise every call returns 401/403.
**Limits:** 6 requests/s per key · ≤200 records per page · ≤500,000 records per query.
**Response:** `daas-xml` (the post-Oct-2023 structure) — parsed by `lit_search/sources/embase.py`.

---

## Step 0 — Configure the key

Put the key in this skill's own `.env` (gitignored; template in `.env.example`):

```
# skills/literature-search/.env
ELSEVIER_API_KEY=<32-hex key>
ELSEVIER_INSTTOKEN=
```

Paste the **bare key only**. The Elsevier developer portal shows it as `API Key 7b79…`, and copying the `API Key ` label along with it makes every call fail with 401. A real environment variable of the same name overrides the file. Blank lines mean "not configured".

Availability check — a key is present iff:

```bash
python -c "import sys; sys.path.insert(0,'.'); from lit_search.env import *; import os; load_env_file(SKILL_ENV_PATH); print('ok' if os.environ.get('ELSEVIER_API_KEY') else 'missing')"
```

- `ok` → set `resource_path: embase`, API mode
- `missing` → still selectable; tell the user it'll be the manual RIS path (§Step 4)

Verify a key end-to-end (live call, 5 records): `python -m pytest -m smoke` from `skills/literature-search/`.

---

## Step 1 — Query Syntax

The API accepts the same command language as embase.com, so a query tested in the web UI can be pasted verbatim. Queries use **EMTREE** (Elsevier's controlled vocabulary): `/exp` explodes a term to include narrower EMTREE concepts, and `:ti,ab` (equivalently `:ab,ti`) restricts to title/abstract.

**Key operators:**
| Syntax | Meaning |
|---|---|
| `'term'/exp` | EMTREE heading + all narrower terms |
| `'term'/de` | Exact index term (drug or disease descriptor) |
| `'term':ti,ab` | Free-text in title or abstract |
| `AND`, `OR`, `NOT`, `*` (wildcard) | Boolean operators / truncation |
| `[english]/lim` | Language limit |
| `[humans]/lim` | Human studies limit |
| `[{year1}-{year2}]/py` | Publication year range |
| `'article'/it` | Publication type (index term) |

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

## Step 2 — Execute Search (API mode)

From `skills/literature-search/`, once per query (Q1, Q2, Q3):

```bash
python scripts/cli.py search --source embase --query "{embase_query}" \
  --max-results 500 --round {round} --output embase_q{round}.json
```

The CLI pages through results (200 per page), backs off on 429/5xx, and reads the key from the environment or `.env`.

**Exit code 2 = `AUTH_FAIL`.** The key is missing, invalid, or not entitled to Embase, and stderr says which. Don't retry; switch this source to the manual RIS path (§Step 4) and tell the user why.

---

## Step 3 — Record Normalization

Records come out already in common format:
```json
{
  "paper_id": "EMBASE:{PUI}",
  "title": "...",
  "abstract": "...",
  "authors": ["Guimaraes L.C.", "..."],
  "year": 2023,
  "journal": "...",
  "doi": "...",
  "pmid": "...",
  "pub_type": "ar",
  "source": "embase",
  "round": 1
}
```

Mapping from the `daas-xml` response:
- `itemidlist/itemid[@idtype=PUI]` → `paper_id` (prefix `EMBASE:`)
- `itemidlist/itemid[@idtype=MEDL]` → `pmid`, which lets dedup collapse Embase hits onto PubMed/MEDLINE ones
- `itemidlist/ce:doi` → `doi`
- `head/citation-title/titletext` (`original="y"` preferred) → `title`
- `head/abstracts/abstract/ce:para` (joined) → `abstract`
- `head/author-group/author/ce:indexed-name` → `authors`
- `head/source/sourcetitle` → `journal`, `publicationyear/@first` → `year`
- `head/citation-info/citation-type/@code` → `pub_type` (`ar` article, `cp` conference paper, `re` review, `le` letter, `ed` editorial, `no` note, `sh` short survey)

---

## Step 4 — Manual RIS Fallback

Use this when there's no key, or Step 2 exited with `AUTH_FAIL`:
1. Tell the user to run the query on embase.com, select the results, then Export → **RIS format**, including the abstract field.
2. Take the RIS file path from the user.
3. Parse it:
```bash
python scripts/cli.py embase-parse --input {path_to_ris} --round {round} --output embase_manual.json
```

RIS exports may omit abstracts. Records without one go straight to human review at Screen.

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
