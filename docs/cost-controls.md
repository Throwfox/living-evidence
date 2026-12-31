# Cost controls

Model calls cost money, so three things guard them. The web app shows the same dry-run estimate
before every paid step and runs it only after you confirm; its runs stop at the project budget and
record their spend. `--max-cost` is command-line only.

- **Nothing is extracted again just because the software or the model settings changed.** `extract`
  pays for a study only when it is new, its last extraction was incomplete, or its full text is new
  or changed. Studies extracted with an earlier version or recipe are kept as they are;
  `--reextract-outdated` redoes them.
- **Dry run.** `living-evidence extract --store stores/<slug> --dry-run` lists the studies that
  would be extracted, the model calls that would be made and the estimated cost, with the check of
  each study against its abstract. It calls no model, uses no network and writes nothing.
  `standardize-terms`, `classify-estimates` and `completeness-check` (that check alone, for studies
  already extracted) have the same option, and `find --dry-run` counts the records in PubMed (free)
  and prices screening them.
- **Find screens every record.** `find` and `refresh` screen every record PubMed has for the
  search, so check the dry run of a new search first. `--retmax N` screens at most N and says how
  many it left out; a `refresh` limited that way keeps its search date, so the rest are not lost.
  PubMed returns at most 10,000 records for one search; a larger one is refused.
- **One study again.** `living-evidence extract --store stores/<slug> --study-id s_... --dry-run`
  prices reading one study again; without `--dry-run` it reads the whole stored text afresh and
  replaces that study's findings, then checks them against the abstract. Findings added by hand
  stay. Afterwards the study needs `standardize-terms`, `classify-estimates` and
  `group-by-question` again.
- **Caps.** `--max-cost USD` on `find`, `extract`, `completeness-check`, `standardize-terms`,
  `classify-estimates`, `normalize` and `refresh` stops a run once its model calls have cost that
  much. `living-evidence budget --store stores/<slug> --set 50` caps the whole project, and
  `status` shows what has been spent. A run that reaches a cap exits with code 3. `extract` keeps
  the studies and chunks it finished and continues from there when run again; the other stages
  start again from the beginning, so raise the cap before re-running them.
- **Several calls at the same time.** With more than one worker (see `workers` in
  [Setup](setup.md)), a call starts only when the money left also covers the expected cost of the
  calls already sent. What a call really costs is known when it comes back, so a run can still go
  over its cap, by at most the calls that were in flight. With one worker that is one call.

Spend is what OpenRouter reports for each call (the `claude-cli` backend for `normalize` has no
per-call cost and is not counted). Estimates use averages recorded on this project's October 2026
extraction runs, so treat them as approximate.
