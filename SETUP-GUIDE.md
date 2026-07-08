# Living Evidence — setup & getting-started guide

_Personal working notes, not part of the shared repo docs (gitignored)._

For anyone new to this repo. Follows exactly the steps that produced a real
working run, including the gotchas hit along the way.

## 1. Prerequisites

You need **two Python versions** on your machine — this isn't documented in
the top-level README:

- **Python 3.11+** for the main tool
- **Python 3.12** for the bundled `citation-verify` sub-tool (it's a
  separately packaged tool with its own stricter requirement)

Check what you have:
```bash
python3.11 --version   # or: which python3.11
python3.12 --version
```
If either is missing, install via Homebrew (`brew install python@3.11
python@3.12`) or your usual Python version manager.

You'll also want two free API keys before you can run anything for real:
- **NCBI API key** — free, ~2 min signup at ncbi.nlm.nih.gov (account
  settings → API Key Management). Without it, PubMed lookups fail or get
  rate-limited.
- **OpenRouter API key** — paid, per-token. This is what runs the AI
  screening/extraction models. Ask whoever's managing the team budget.
- Optional: a **BioPortal API key** for higher-quality ontology coding in
  the `normalize` step. Works fine without one (falls back to LLM-only
  coding).

## 2. One-time setup

From the repo root (`living-evidence/`):

```bash
# Main tool
python3.11 -m venv .venv
.venv/bin/pip install --upgrade pip
.venv/bin/pip install -e ".[dev]"

# citation-verify sub-tool (separate package, separate venv)
cd skills/citation-verify
python3.12 -m venv .venv
.venv/bin/pip install --upgrade pip
.venv/bin/pip install -e ".[dev]"
cd ../..
```

Create your config:
```bash
cp config.example.json config.json
```
Edit `config.json` (this file is gitignored — never commit it) and fill in:
- `"ncbi_api_key"` — your NCBI key
- `"openrouter_api_key"` — your OpenRouter key
- `"bioportal_api_key"` — optional, leave as `"REPLACE_ME"` if you don't have one

**Two fixes needed beyond what's in the README:**

1. `citation_verify_cmd` in `config.json` defaults to a bare `"python3"`,
   which on macOS resolves to the *system* Python, not this project's venv —
   citations silently fail to verify ("cite-verify not found"). Point it at
   the venv explicitly:
   ```json
   "citation_verify_cmd": ["/absolute/path/to/living-evidence/.venv/bin/python", "-m", "living_evidence.tools.digest.cite_gate_launcher"]
   ```
2. The citation-verify tool needs to know where "the vault" (i.e. this
   repo) is. Set this every time in a new shell, or add it to your shell
   profile:
   ```bash
   export OBSIDIAN_VAULT="/absolute/path/to/living-evidence"
   ```

## 3. Sanity check before doing anything real

Run the test suites — should be fast, fully offline, no API calls:
```bash
export OBSIDIAN_VAULT="$(pwd)"
.venv/bin/python -m pytest -q                                    # main tool
(cd skills/citation-verify && .venv/bin/python -m pytest -q)      # sub-tool
```
Expect ~571-573 passing (1 known unrelated failure is fine — see
`UNDERSTANDING-NOTES.md`).

Smoke-test the citation gate against a real PubMed ID (uses your NCBI key,
hits the real network, no OpenRouter cost):
```bash
skills/citation-verify/.venv/bin/cite-verify "PMID:38564681"
```
You should get back `"status": "verified"` with real title/author/journal
data. If you get `"status": "missing"` with an "API key invalid" error,
your NCBI key isn't set correctly in `config.json`.

## 4. Running your own search

Always run commands from the repo root, with `OBSIDIAN_VAULT` set:
```bash
cd living-evidence
export OBSIDIAN_VAULT="$(pwd)"
```

Pick a short hyphenated **slug** for your topic and create a store for it:
```bash
SLUG=my-topic-name
mkdir -p "stores/$SLUG"
.venv/bin/python -m living_evidence.tools.schema.cli init "stores/$SLUG" --query "your topic"
```

Search + screen (this is the step that costs OpenRouter credit and hits
PubMed):
```bash
.venv/bin/python -m living_evidence.tools.schema.cli find \
  "your search phrase, same as typing it into pubmed.gov" \
  --store "stores/$SLUG" \
  --config config.json \
  --retmax 10 \
  --scope "one or two sentences describing exactly what you're screening for — this is what the AI reviewers judge relevance against"
```
- `--retmax` caps how many PubMed results come back (default 25 if you
  omit it). Start small (5-10) the first time — each paper found costs a
  little AI screening money, and each *accepted* paper costs much more in
  the next step.
- `--scope` matters a lot: it's the yardstick the two AI reviewers judge
  every paper against. Vague scope → weird acceptances. Be specific about
  population, intervention, and outcome.

Check what happened:
```bash
.venv/bin/python -m living_evidence.tools.schema.cli status --store "stores/$SLUG" --format text
```

**Where to look after `find`:**
- `stores/<slug>/studies/` — accepted papers (passed both the AI relevance
  judge and the citation-verification gate)
- `stores/<slug>/_rejected/` — off-topic papers; open one and check its
  `relevance.reason` field to see *why* it was rejected
- `stores/<slug>/_queue/` — papers that couldn't be citation-verified;
  never silently discarded, just held back
- `stores/<slug>/state.json` — the phase-by-phase status ledger for the
  whole project; `status` command reads this

## 5. Continuing the pipeline

Only proceed once you have accepted studies you actually want to dig into
— `extract` and `normalize` are the slow, AI-cost-heavy steps (roughly
15-20 minutes of processing *per accepted paper*, so budget real time for
this, and consider running it in the background):

```bash
.venv/bin/python -m living_evidence.tools.schema.cli extract      --store "stores/$SLUG" --config config.json
.venv/bin/python -m living_evidence.tools.schema.cli normalize    --store "stores/$SLUG" --config config.json
.venv/bin/python -m living_evidence.tools.schema.cli canonicalize --store "stores/$SLUG"
.venv/bin/python -m living_evidence.tools.schema.cli mismatch     --store "stores/$SLUG"
.venv/bin/python -m living_evidence.tools.schema.cli fidelity     --store "stores/$SLUG" --config config.json
.venv/bin/python -m living_evidence.tools.schema.cli dashboard    --store "stores/$SLUG"
open "stores/$SLUG/dashboard.html"
```

**What to look at in the dashboard** (see `PIPELINE-DIAGRAM.md` for the
full breakdown of each tab):
- **Clusters tab** — only interesting once you have 2+ accepted studies on
  a similar question; shows whether they agree
- **Questions tab** — the master index of every distinct PICO question the
  evidence answers so far
- **Distance tab** — heatmap of how comparable any two questions actually
  are
- **Fidelity tab** — does each paper's own headline conclusion match its
  data (verdicts: supported / overclaim / unsupported / caveat_omitted)

## 6. Practical tips

- Keep `retmax` small for test runs; scale up only once you trust the
  `--scope` wording is screening correctly.
- Extraction/normalization run **sequentially per paper** with no
  parallelism — 5 accepted papers is roughly 1.5-2.5 hours of unattended
  processing, not something to babysit interactively.
- Never paste API keys directly into chat/Slack — put them straight into
  `config.json` (already gitignored).
- `status --format text` is the fastest way to answer "where are we and
  what should I run next" at any point.
