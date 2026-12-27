# Living Evidence dashboard design (v1)

Design reference for the new dashboard: an Index page to find questions and a
Question page to assess one. The same pages serve the local app (internal
mode) and the public static site (public mode).

## Contents

| Path | What it is |
|---|---|
| `design-spec.md` | The rules: tokens, charts, page by page, states, labels, internal vs public, narrow screens, accessibility. Read this first. |
| `mock/index.html` | Index page (A). Search box parses words into chips; try "thyroid sglt2" or "semaglutide". |
| `mock/question.html` | Question page (C). Click a study name to change the source panel. The dark bar switches Public and Internal. |
| `mock/states.html` | Other states the pages must handle. |
| `mock/assets/styles.css` | Design tokens and components. |
| `mock/assets/plot.js` | Chart helpers: shared log scale, index strips, forest rows, axis. |
| `mock/assets/fonts/` | Hanken Grotesk variable font (woff2) and its SIL Open Font License. |
| `screenshots/` | The mocks at 1440 and 390 px wide. |

Open the HTML files straight from disk in any browser; they need no server and
no network.

## Data in the mocks

Numbers are real but partial: five of the 79 questions, and four of the nine
hazard-ratio studies for liver cancer vs DPP-4 inhibitors. Study details
(journal, population, data source, design, size) come from the PubMed records
of those papers. Passages from full texts and anything in [brackets] are
placeholders. Never copy mock data into the app; every number must come from
the project's data. See `design-spec.md`, section 12.

## Where this folder goes

Put it in the repository as `docs/design/dashboard/` and commit it. It holds no
private data, no full text and no keys.
