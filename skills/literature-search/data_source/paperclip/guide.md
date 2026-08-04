# TTE Paper Search — Paperclip Guide

**Invoked by:** the Protocol (query building) and Search (search execution) phases of `literature-search`'s `SKILL.md` when resource path = Paperclip.
**When this path is active:** `paperclip config` shows `Auth: ✓` and no CSV/Excel file was provided in Phase 0.

> Resource path selection happens in Phase 0 of SKILL.md — not here. Start at SKILL.md.

**Reference:** Full Paperclip CLI docs are in `../../paperclip.md` (this skill's own copy).

---

## Step 1 — Extract PICO + Data Source

Follow Step 1 in SKILL.md (same as all paths).

| Field | Description |
|---|---|
| `research_objective` | What is studied |
| `P` | Population + age |
| `I` | Intervention + dose |
| `C` | Comparator |
| `O` | Primary + secondary outcomes |
| `data_source_type` | claims / EHR / registry |

---

## Step 2 — Build Paperclip Queries from PICO

Generate 3 queries at different specificity levels:

| # | Style | Template |
|---|---|---|
| 1 | Narrow — TTE explicit | `"target trial emulation [Intervention] [Outcome] [Population]"` |
| 2 | Broad — cohort | `"[Intervention] [Outcome] cohort observational [Population]"` |
| 3 | Data source | `"[Intervention] [data source type] effectiveness [Outcome]"` |

**Example — Influenza vaccine / claims / ≥65:**
```
Q1: "target trial emulation influenza vaccine effectiveness older adults"
Q2: "influenza vaccination hospitalization cohort observational elderly"
Q3: "influenza vaccine claims database effectiveness"
```

---

## Step 3 — Search Paperclip

Run all queries in parallel with `searches`, merged under one tag:

```bash
paperclip searches --quiet --tag tte_search \
  "target trial emulation [Intervention] [Outcome] [Population]" \
  "[Intervention] [Outcome] cohort observational [Population]" \
  "[Intervention] [data source type] effectiveness [Outcome]"
# → Accumulated result: s_xxxxxxxx  [tag: tte_search]  (N unique papers)
```

Filter immediately to remove off-topic papers:
```bash
paperclip filter --from s_xxxxxxxx \
  "observational cohort study [Intervention] effectiveness [Outcome]"
# → Filtered result: s_filtered (M papers)
```

---

## Step 4 — Extract PICO via Map

Run a map task to extract structured PICO from every paper in the filtered set. Keep the set to ≤30 papers for fast execution; use `--limit` if needed.

```bash
paperclip map --from s_filtered \
  "Extract the following and be concise: \
(1) study design — TTE / emulated trial / cohort / RCT, \
(2) population and age group, \
(3) intervention or vaccine type and dose schedule, \
(4) comparator group, \
(5) primary outcome with definition, \
(6) data source type — claims / EHR / registry."
# → Map result: m_xxxxxxxx
```

For papers that pass initial screening, read the Methods section directly:

```bash
# Check which sections are available
paperclip ls /papers/<doc_id>/sections/

# Read Methods (preferred over full content)
paperclip cat /papers/<doc_id>/sections/Methods.lines

# Fallback: head of full content
paperclip head -80 /papers/<doc_id>/content.lines

# Grep for specific terms
paperclip grep -i "propensity score\|target trial\|index date" /papers/<doc_id>/content.lines

# Read abstract from metadata
paperclip bash 'cat /papers/<doc_id>/meta.json | jq .abstract'
```

---

## Step 5 — Score (downstream, not owned by this skill)

Scoring is a project-specific downstream step (see `SKILL.md`'s "Delegation & layering" section) —
this skill's own scope ends at screening. If a downstream project scores papers (e.g.
`tte-paper-search`'s Phase 5), fill in `scored_papers.csv` using the map output (m_xxxxxxxx) as your
data source.

Required CSV columns: `Id` (use the Paperclip doc_id string, e.g. `pmc12345678`), `title`, `P`, `I`, `C`, `O`, `DS`, `completeness`, `tte_bonus`.

```bash
# Get full citation details for each selected paper
paperclip cat /papers/<doc_id>/meta.json
# Returns: title, authors, doi, pub_date, journal, source (biorxiv/medrxiv/pmc)
```

---

## Step 6 — Score & Filter Script (downstream example — not owned by this skill)

```bash
python scripts/score_filter_sort.py \
  --input scored_papers.csv --output selected.csv
```

---

## Step 7 — Citations

For each selected paper, build the citation from `meta.json`:
- `title`, `authors`, `doi`, `pub_date`, `journal`
- DOI link: `https://doi.org/<doi>`
- Paperclip citation link: `https://citations.gxl.ai/papers/<doc_id>#L<line>`
  - Get line numbers from Methods grep: `paperclip grep -n -i "target trial\|index date" /papers/<doc_id>/content.lines`

---

## Step 8 — Output (downstream, not owned by this skill)

Output/PRISMA reporting is a project-specific downstream step (see `SKILL.md`'s "Delegation &
layering" section). In this skill's own Search Summary block, record:
- Resource path: **Paperclip**
- Query strings used
- Paperclip result IDs (s_xxx, m_xxx)
- Filtered and selected counts
