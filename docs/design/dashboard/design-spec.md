# Living Evidence dashboard: design spec (v1)

This spec goes with the mock pages in `mock/`. The mocks show the look and the
behaviour; this file states the rules. Where they disagree, this file wins.

## 1. Principles

1. **Find, then assess.** The Index helps people find a question. The Question
   page helps them assess it.
2. **Key facts first.** Number of studies, kind of ratio and the spread of
   estimates are visible without scrolling, in words and in one small chart.
3. **Never pooled.** No overall estimate, no diamond, no weights. Every marker
   is the same size.
4. **Every number is traceable.** Each estimate names its study (first author,
   year, PMID) and where in the paper it came from.
5. **Restraint.** One accent colour, hairlines instead of boxes, one chart
   grammar on every page.
6. **One design for local and public.** The public site is the same pages with
   the internal parts removed.

## 2. Pages and URLs

| Page | Local app | Public site |
|---|---|---|
| Index (A) | `/dashboard` | `/` (index.html) |
| Question (C) | `/dashboard/q/<slug>` | `/q/<slug>/` (one pre-rendered file each) |
| About and Methods | `/dashboard/about` | `/about/` |
| Data downloads | (Export buttons) | `/data/` |

- Index state lives in the query string: `q, population, drug, comparison,
  outcome, outcome_type, ratio, analysis, adjusted, design, year, single,
  noratio, mixed, sort`. Shared links reproduce the view; Back works.
- **Slugs are stable.** Derive them from the question key (outcome group,
  outcome type, population, drug class or single drug, comparator), readable
  words plus a short hash. They must not change between refreshes unless the
  key changes.
- The Question page remembers where the user came from: "All questions"
  restores the Index filters and scroll position; Previous and Next walk the
  current filtered list in its current sort order.
- Later, not in this release: a Studies page (one paper and all its
  questions) and a Map view (outcome by comparison).

## 3. Visual language

### Colour

| Token | Hex | Use | Contrast on white |
|---|---|---|---|
| ink | `#112E45` | primary text, all chart marks, primary button | 14.0:1 |
| ink-2 | `#3E5667` | secondary text | 7.7:1 |
| ink-3 | `#5B6F7D` | tertiary text, small labels | 5.2:1 |
| panel | `#F6F8F9` | quiet panels, row hover | |
| selected | `#EEF5F1` | selected forest row | |
| line | `#E3E8EC` | hairlines | |
| line-strong | `#CFD8DF` | control borders, table head rule | |
| grid | `#EDF1F4` | plot gridlines | |
| null | `#8A9BA8` | dashed line at 1 | |
| range | `#C9D6DF` | range band on index strips | |
| accent | `#2F9E6E` | brand green: focus ring, live dot, fills. **Never small text** | 3.4:1 |
| accent-text | `#1F7A53` | green text and links | 5.3:1 |
| label-bg / label-text | `#FFF3E0` / `#7A4300` | caution labels | 7.3:1 |

No red and green for good and bad. No gradients. Shadows only on the search
box and the source panel.

### Type

Hanken Grotesk (the wordmark's typeface), self-hosted, variable weight. Use
tabular figures for every number column.

| Role | Size / line height / weight |
|---|---|
| Index h1 | 44 / 1.12 / 600, tracking -0.025em |
| Question h1 | 38 / 1.15 / 600 |
| Key fact | 28 / 1.2 / 600 |
| Panel title | 22 / 1.25 / 600 |
| Section h2 | 20 / 1.3 / 600 |
| Lead, search input | 17 |
| Row title | 16 / 600 |
| Body | 15 / 1.5 |
| Controls | 14 |
| Meta | 13 |
| Overline | 12 / 600, uppercase, tracking 0.05em |

Phones: Index h1 31, Question h1 28, key facts 22.

### Shape and spacing

Spacing steps 4, 8, 12, 16, 24, 32, 48, 64. Radii: labels 6, controls 10,
panel 14, search 16. Content width 1200 with 32 px gutters (20 on phones).
Touch targets at least 40 px, 44 where space allows. Icons: inline stroke
SVG, 24 viewBox, 2 px stroke. No emoji.

## 4. Charts

- **One scale everywhere:** log 2, domain 0.125 to 8, value 1 in the middle,
  labelled ticks 0.25, 0.5, 1, 2, 4. A dashed vertical line at 1.
- **Index strip:** a light band from the lowest to the highest estimate, and
  one dot (r 4) for every study estimate. The mock shows only the two ends
  because it had only ranges.
- **Forest row:** interval line 2 px; dot r 5 with a 1.5 px white edge. An
  interval past the scale ends in an arrow at the edge. An estimate past the
  scale is a triangle at the edge. No interval: the dot alone, and "CI not
  reported" in the number column.
- **Direction words:** "lower with GLP-1 RA" on the left, "higher" on the
  right. Estimates are already turned to GLP-1 RA vs comparator by the
  pipeline.
- **Never:** a pooled diamond or overall row, marker size by weight or sample
  size, colour for direction, HR, RR, OR and IRR on one axis.
- Every chart has an `aria-label` with its numbers, and the numbers are also
  in text next to it.
- `mock/assets/plot.js` implements all of this and draws at the real pixel
  width, so text and dots keep their size in any column. Port or reuse it.

## 5. Index page (A)

In order, as in `mock/index.html`:

1. **Header:** logo mark and "Living Evidence"; topic name; navigation
   (Questions, Methods, About; Studies only once it exists); status pill
   "Updated <month year> · v<version>" from the project's last search date.
2. **Hero:** h1 "{n} questions with comparable results from several
   studies"; lead "{k} studies on {topic}. Each question lists its studies
   side by side. Results are never combined into one number." Live numbers.
3. **Search:** one box, Enter or the button. Words are mapped by rules to the
   project's own vocabulary (outcome groups and synonyms, outcome types, drug
   classes, single drugs and brand names, comparators, populations, ratio
   kinds). Matches appear as removable chips under "Read as"; leftover words
   become a "Words" chip that matches question titles. The chips and the
   filter menus are one state: a chip and its menu always agree. No model.
   "Try" suggestions show the most-studied outcomes when the box is empty.
4. **Filters:** Population; Drug (Any GLP-1 RA, then single drugs, plus
   "Count tirzepatide as a GLP-1 RA"); Comparison; Outcome (group, then type:
   new cancer, cancer death, after diagnosis); Ratio; More filters (analysis:
   main, sensitivity, subgroup; adjusted or not; design; publication year).
5. **Also show** toggles with live counts: single-study questions, questions
   without a comparable ratio, questions with GLP-1 RAs mixed with other
   drugs. Off by default.
6. **Results header:** count; one line on how to read the bars; Sort (most
   studies, outcome A to Z, newest evidence if refresh dates exist); Export
   (CSV of the current list).
7. **Table** (one row per question):
   - Question: outcome in bold, then "vs comparator"; below, outcome type and
     population. Single-drug questions name the drug.
   - Studies: n.
   - Estimates: "HR 0.20 – 1.33" and "9 of 10 studies". If a question has
     several ratio kinds, show the kind with the most studies and "+ OR (2)".
   - Strip, then a chevron. The whole row opens the question; the title link
     is the keyboard target.
   - Single-study rows (when shown): "HR 0.91", "1 study", one dot.
     No-comparable-ratio rows: "Different ratios" with the kinds, no strip.
8. **Show more** in pages of 50. **Empty state** keeps the chips visible.
9. **Stats band** with live numbers. **Footer:** "For research use. Not
   medical advice.", Methods, Download data, How to cite, Report an issue.

## 6. Question page (C)

As in `mock/question.html`:

1. **Top line:** "All questions" (restores filters and scroll), breadcrumb,
   "{i} of {n}" with Previous and Next.
2. **Title:** "{Outcome} with {GLP-1 RAs | drug} vs {comparator}". Subtitle:
   outcome type and population in one sentence, then what was compared.
3. **Actions:** Cite (formatted citation with version and date), Export (CSV
   of this question; SVG and PNG of the plot), Copy link.
4. **Key facts:** studies and how many report each ratio kind; range for the
   selected ratio kind (one value if one study); "Not pooled"; last
   literature update.
5. **Tabs**, one per ratio kind with its count; the default is the kind with
   the most studies. **Controls:** Sort (estimate, year, sample size),
   Analysis (main results by default), Adjusted only.
6. **Forest table:** Study (first author and year as a button; journal and
   PMID; labels), Population · data, ratio with 95% CI, plot. One row per
   study. The selected row is tinted and drives the source panel; selection
   works by keyboard.
7. Under the table: the legend sentence; the labels key; "Other questions
   about {outcome}" with study counts; the cite box.
8. **Source panel** (right on wide screens; below on narrow screens, scrolled
   into view on selection; a sheet on phones is also fine):
   - Study name, title, journal, PMID linked to PubMed, DOI link.
   - Value used on this page, with the outcome and comparison it belongs to.
   - Population, Data, Design, Size: show only fields the data has.
   - Where the number comes from: table, figure or page, and the passage.
   - Abstract check: "Same value in the abstract" with the short quote, "Not
     reported in the abstract", or "Different value in the abstract". Plain
     facts, no verdicts.
   - Note: conflict resolution, composite outcome kept out, corrections.
   - Public: "Report a problem with this value". Internal: reviewer actions.
9. **States** to support: see `mock/states.html` (one study; no comparable
   ratio; mixed drugs; missing CI; estimate off the scale; search with no
   matches).

## 7. Labels

Amber chips with text, shown under the study name. Exact wording:

| Label | Meaning | Comes from |
|---|---|---|
| Single drug: {drug} | only one GLP-1 RA was studied | single-drug picks |
| Subgroup: {group} | result for part of the population | subgroup picks |
| Duration only: {duration} | result for one length of use | duration-only picks |
| Unadjusted | crude estimate (crude, uOR) | adjustment field |
| Direction inferred | direction set by the inferred-direction rule | direction rule |
| Corrected by hand | a reviewer checked and fixed the value | manual corrections log |
| Values differ in paper | table and text disagree in the paper | conflict notes |

Labels state facts about the result. Words that judge the authors (for example
"overclaimed", "error", "wrong") never appear on the public site, and the
dashboard pages use the neutral labels above in internal mode too.

## 8. Internal and public

| | Local app (internal) | Public site |
|---|---|---|
| Pages | same templates | same templates, pre-rendered |
| Badge | "Internal view" | none |
| Passage from the paper | full, with a link to the reader view | at most 20 words (setting; 0 = location only) |
| Reviewer actions | Mark reviewed, Flag on dashboard, Check again, Extract again; paid ones keep their cost confirmation | none |
| Internal notes, IDs, costs, file paths | allowed | removed |
| Report a problem | not needed | mailto or issue link from a setting |
| About and Methods | yes | yes, plain language |
| External requests | none | none (fonts self-hosted, no analytics) |

## 9. Narrow screens

- **Up to 1100 px:** the source panel moves below the table.
- **Up to 720 px:** header shows brand and navigation only; filters collapse
  into one "Filters and options" button that opens a sheet (with the Also
  show toggles); each index row becomes a block (title, estimates, strip full
  width); each forest row becomes a block (study and value, then the plot full
  width) with one axis above the list; the Population · data column is
  dropped from the table (it is in the panel). When changing table display,
  keep table semantics with explicit ARIA roles.

## 10. Accessibility

- Contrast as in the colour table; focus ring 2 px accent with 2 px offset.
- Keyboard: search, every filter menu (Escape closes), row links, tabs (arrow
  keys), study selection (buttons with `aria-pressed`).
- Skip link; table captions; `lang` set; charts labelled; labels carry text so
  nothing depends on colour alone; no motion needed, and smooth scrolling
  respects reduced motion.

## 11. Build notes

- No framework is needed: server-rendered HTML plus a small script.
- CSS and JS together under about 100 KB; fonts self-hosted woff2.
- Local pages under 0.5 s.
- The static export works from any static host: relative links, one file per
  question, one JSON for search and filters.

## 12. What is real in the mocks

Real: the counts (79, 109, 245, 14, 1, 3,726); the five question rows (study
counts and HR ranges); the four liver cancer studies (estimates from the
project; journal, population, data source, design and size from their PubMed
records); the Engström 2024 abstract quote.

Placeholder or assumed: the population line "People with type 2 diabetes" on
all five index rows (copied from the pattern in the current app); "Dec 2026";
the "vs insulin" link and its missing count; all passages from full texts; the
five studies not filled in; Previous and Next targets; everything in [brackets]
in states.html.

## 13. Data notes found while making the mock

Check these; do not change rules because of them.

- The liver cancer vs DPP-4 inhibitors question (people with type 2 diabetes)
  holds Kanwal 2024 (PMID 39283612), Sarker 2026 (PMID 41560595) and Kuo 2025
  (PMID 39602049), which studied people with MASLD or NAFLD and diabetes. The
  page must show each study's own population.
- Kuo 2025 studied semaglutide only; it should carry "Single drug".
- Kanwal 2024 reports results separately for people with and without cirrhosis
  at the start; the HCC estimate 0.89 (0.40–2.01) is probably from one of
  these groups.
