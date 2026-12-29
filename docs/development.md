# Development

## Repository layout

- `src/living_evidence/tools/`: Python that depends on no framework, LLM or HTTP library (schema,
  pipeline, sources, state ledger, CLI).
- `src/living_evidence/agent/`: the LLM backend, which can be swapped (OpenRouter today).
- `src/living_evidence/webapp/`: the web app, with its pages in `templates/`.
- `src/living_evidence/tools/dashboard/site/`: the dashboard and public-site pages, and the text of
  the tours (`tour.json`).
- `skills/citation-verify/`: the citation gate, its own package with its own environment and tests
  (see [Setup](setup.md#the-citation-gate)).
- `stores/<slug>/`: the data of one project as JSON files: `studies/`, `claims/`, `_queue/`,
  `_rejected/`, `_excluded/` (findings of studies excluded by hand), `trials/`, `state.json`, and
  after synthesis `standard_codes/`, `estimate_labels/`, `synthesis/`. Git-ignored (data, not
  code).
- `docs/specs/`: design and build specs.

## Tests

```bash
source .venv/bin/activate
pytest            # about 2,700 tests, offline, about a minute
```

CI runs them on Python 3.11 and 3.12 for every push to `main` and `dev` and for every pull request.

**Live smoke (manual, not in CI).** With valid keys and network, `find` hits PubMed +
ClinicalTrials.gov and the OpenRouter judge live. Tests never touch the network (adapters use an
injected fetcher; the judge and gate are faked via an injected `post` / `FakeGate`).

## Wording

The texts people read (the dashboard, the public site, the tours, the app's pages, the README, and
the public site and demo server guides) are checked for wording that reads as written by a
machine:

```bash
python scripts/check_wording.py
```

`tests/test_wording.py` runs it, so CI fails on a new hit. A term that is right here although the
check flags it goes in `scripts/wording_allowed.json`, with its reason.

## The Find page preview

The Find page includes a read-only offline preview with synthetic sample records for local UI
development. It makes no external service calls and does not save data to the project store. The
preview is only for checking the Find page layout; use the normal workflow for actual evidence
synthesis.

## Design documents

- [`specs/webapp-design.md`](specs/webapp-design.md): the web app's architecture, user workflow,
  routes, backend integrations, persistence, and notes for local development.
- [`specs/2026-12-01-synthesis-design.md`](specs/2026-12-01-synthesis-design.md): how findings
  become questions.
- [`checkpoint-transfer-user-guide.md`](checkpoint-transfer-user-guide.md): backing up a project,
  sharing it as one file, and opening a shared one, in the web app and on the command line.
- [`checkpoint-bundle-format.md`](checkpoint-bundle-format.md): what a shared project file holds.
- [`backlog.md`](backlog.md): what is still to do.
