# Design: Find zero-hit explainer (why did PubMed find nothing)

Date: 2026-10-21

## Problem

When the Find page's PubMed search returned 0 records, the result panel said only "Retrieved 0
paper(s)". A single clause that matches nothing (for example a quoted sentence fragment such as
`"Any vaccine (broad"[tiab]` pasted into a `[tiab]` term) empties the whole Boolean search, but the
user had no way to tell which clause was responsible or why.

## Behavior

- Runs only in the web Find job, only when PubMed was searched, returned 0 records, and the query
  is not blank. It runs after screening and before the run is recorded, so the result is stored with
  the run and appears in the technical details.
- `tools/sources/pubmed_diagnose.py` splits the query on top-level ` AND ` / ` NOT ` (outside quotes,
  parentheses and brackets) and counts it cumulatively with esearch `retmax=0`: `A`, `A AND B`,
  `A AND B NOT C`, ... It stops at the first step whose count is 0 and, for that clause, also counts
  the clause on its own.
- The culprit is one of: `clause_alone` (the clause matches nothing by itself), `combination` (each
  clause matches, but adding this one to the earlier ones leaves none), `exclusion` (a NOT clause
  removes everything), or none (no zero step found, or a count failed part-way).
- Quoted, field-tagged phrases (`[tiab]`, `[ti]`, `[ab]`, `[tw]`, `[mh]`) with unbalanced
  parentheses/brackets or 8+ words are reported as likely sentence fragments.
- The Find page shows a "Why PubMed found nothing" card: one plain-English sentence, a table of the
  examined clauses (alone / together-so-far counts, first zero row marked), and any suspicious
  phrases.
- Fail-open: a blank query or a failed first count returns nothing, and any exception is swallowed;
  the explainer can never fail a Find run.

## Limits

- Extra PubMed calls: at most `max_blocks` (default 10) cumulative counts plus one `alone` count,
  paced at 0.34 s (0.12 s with an NCBI API key); typically 1-3.
- PubMed only. Embase, Web of Science and ClinicalTrials.gov zero-hit searches are not explained.
- Only top-level AND/NOT blocks are examined; a clause that is itself a long OR group is reported as
  one unit, and an un-parenthesised OR block is wrapped in parentheses for the counts.
- Counts are informational (PubMed's automatic term mapping can shift them slightly) and are not
  used for any decision.
- The CLI `find` command does not show the explanation.
