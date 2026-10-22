# Design: Find zero-hit explainer (why did PubMed find nothing)

Date: 2026-10-21

## Problem

When the Find page's PubMed search returned 0 records, the result panel said only "Retrieved 0
paper(s)". A single clause that matches nothing (for example a quoted sentence fragment such as
`"Any vaccine (broad"[tiab]` pasted into a `[tiab]` term) empties the whole Boolean search, but the
user had no way to tell which clause was responsible or why.

## Behavior

- Runs only in the web Find job, only when PubMed was searched, esearch returned no ids, and the
  query is not blank. (Ids found but nothing fetched is a different problem and is not explained.)
  The result is attached to the returned job payload, so the Find page card and the technical
  details show it, but it is added after the run is recorded and checkpointed: it is not copied into
  the lineage event or the checkpoint counts, which stay small.
- `tools/sources/pubmed_diagnose.py` splits the query on top-level whitespace-delimited uppercase
  `AND` / `NOT` (outside quotes, parentheses and brackets; newlines count as whitespace, so
  multi-line pasted queries work) and counts it cumulatively with esearch `retmax=0`. Each step
  counts a prefix of the query exactly as typed (whitespace collapsed), so the final step is the
  original query and the explainer counts what the search really ran, whatever its operator
  precedence. It stops at the first step whose count is 0 and, for that clause, also counts the
  clause on its own.
- The culprit is one of: `clause_alone` (the clause matches nothing by itself), `combination` (each
  clause matches, but adding this one to the earlier ones leaves none), `exclusion` (a NOT clause
  removes everything), or none (no zero step found, a count failed part-way, or the zero clause's
  own count could not be obtained; the message is then the neutral "Adding this clause leaves no
  matches"). A query that starts with NOT is reported as such without any counts.
- Quoted, field-tagged phrases (`[tiab]`, `[tiab:~N]`, `[ti]`, `[ab]`, `[tw]`, `[mh]`, `[majr]`,
  `[mesh]`, `[Title/Abstract]`, `[All Fields]`, `[Text Word]`; case-insensitive) with unbalanced
  parentheses/brackets or 8+ words are reported as likely sentence fragments (up to 3 are named,
  then "and N more").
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
  one unit. Lowercase `and` / `not` are not operators (PubMed does not treat them as such).
- Counts are informational (PubMed's automatic term mapping can shift them slightly) and are not
  used for any decision.
- The CLI `find` command does not show the explanation.
