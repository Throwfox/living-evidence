# Slide deck outline — Living Evidence kickoff (Thursday 9am)

_Personal working notes, not part of the shared repo docs (gitignored)._

Each `##` is one slide. Speaker notes/talking points are the bullets under
each. Trim to fit the time slot — this is deliberately over-full so cutting
is easier than scrambling to add.

---

## 1. What is Living Evidence?

- A tool that reads GLP-1 drug research papers, extracts structured facts
  from each one, and shows where studies genuinely conflict vs. where they
  just answer different questions.
- Built by Prof. Bian as an early-stage pipeline; the team's task is to
  continue building it out, starting with a real-world-evidence dashboard
  MVP over the next 2 months.

## 2. The pipeline, step by step

1. **Find** — search PubMed + ClinicalTrials.gov
2. **Screen** — 2 AI reviewers judge relevance + tiebreaker; citation
   verified against NCBI before anything is accepted
3. **Extract** — pull structured facts from full text (PICO, causal
   estimand, risk-of-bias, real-world-data provenance) via 2 AI extractors
   cross-checking each other
4. **Review** — human approves/corrects each extracted fact in a webpage
5. **Synthesize** — cluster studies on the same question, map conflicts,
   audit headline claims vs. underlying data
6. **Refresh** — re-run incrementally as new papers appear

*(diagram: Find → Screen → Extract → Review → Synthesize → Refresh, loop
back via Refresh)*

## 3. How it runs (no cloud, no server)

- 100% local: a terminal command-line tool + a self-contained HTML
  dashboard file opened in a browser.
- No hosted service, no login, no shared infrastructure — data lives in
  plain files on disk.
- Demoing it = screen-sharing a terminal + a browser tab.

## 4. A real end-to-end run

- Live query used: "GLP-1 receptor agonist cancer risk"
- The entire chain was run for the first time — from a live PubMed search
  through a finished dashboard.
- [Screenshot: terminal output / dashboard.html]

## 5. Run walkthrough — what came out at each step

- Find: 5 papers pulled
- Screen: 4 rejected off-topic, 1 accepted — reviewers disagreed on the
  accepted one, tiebreaker resolved it correctly
- Gate: citation verified against real NCBI record
- Extract: 30 structured claims from 1 paper (~7 min)
- Normalize: 302 medical-vocabulary codes assigned (~10 min)
- *(Use this slide to show 1-2 example extracted claims — the estimand /
  RWE fields are genuinely impressive and worth showing raw)*

## 6. Two things the pipeline actually caught

- **Within-paper contradiction**: the one paper run found *opposite*
  thyroid-safety effects depending on diabetes subtype (protective in
  prediabetes/Type 1, slightly worse in Type 2) — the mismatch-detection
  step flagged this automatically.
- **Overclaim / omitted caveat**: the fidelity audit flagged that the
  paper's own headline conclusion leaves out a caveat present in its data.
- Why this matters: this is exactly the "question-design-data mismatch"
  problem the tool exists to surface — and it worked on the first real
  paper tried.

## 7. Inputs, outputs, current limitations

**Inputs:** a search query/topic + scope description; optionally a PDF for
papers without free full text.

**Outputs:** per-paper structured claims (Markdown/JSON) + a self-contained
`dashboard.html`.

**Limitations, honestly:**
- ~20 min of AI processing per paper (mostly extract + normalize) — real
  runs need to be unattended, not interactive
- Clustering/mismatch only gets meaningful with multiple studies on the
  same question — most of the value shows up at scale, not on a single
  paper
- Currently scoped to real-world/observational studies; RCTs,
  meta-analyses, case reports, network meta-analyses are explicitly
  deferred (matches the MVP scope, but worth naming)
- No scheduler yet for automatic refresh — has to be triggered manually
  today
- Needs a BioPortal API key for the highest-quality vocabulary coding
  (works without one, just falls back to LLM-only coding)

## 8. Setup gotchas for anyone else standing this up

- Two Python versions needed (3.11 main tool, 3.12 for the citation
  verification sub-tool) — not documented in the README
- Citation-checking config pointed at the wrong Python interpreter by
  default — silently failed until fixed
- Needs a free NCBI API key + an OpenRouter API key (paid, per-token) to
  run for real
- Broad topic searches surface mostly review/meta-analysis articles;
  getting a useful yield of primary real-world studies took query tuning
  and a higher `--retmax`

## 9. Proposed next steps / open questions for the team

- Run a larger batch (20-50 papers) to further exercise the clustering /
  mismatch-detection logic across many studies
- Decide who reviews/approves extracted claims day-to-day (Phase 3 is a
  manual human step)
- Get a BioPortal key for higher-fidelity ontology coding
- Confirm OpenRouter budget assumptions once real per-paper cost at scale
  is known (extract + normalize dominate; ~20 min AI time/paper observed)
- [Add team-specific questions from the "read the literature" prep — e.g.
  anything unclear about RCT/NMA/TTE terminology relative to how the schema
  models them]
