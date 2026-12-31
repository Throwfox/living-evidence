# The web app

The web app runs the same pipeline as the command line, one page per step, on your own computer.
Install it first: see [Setup](setup.md).

## Starting it

```bash
source .venv/bin/activate
living-evidence-ui      # opens http://127.0.0.1:8000/ in your browser (the next free port if 8000 is taken)
```

It answers only on this computer and asks for no sign-in. Ctrl+C stops it; `--port 8765` picks
the port and `--no-open` leaves the browser closed.

## The pages

- **Setup** (left menu) checks what the pipeline needs: the OpenRouter key (it says whether the
  key is set and never shows it), the citation gate, the Athena index (with a button that builds
  it from your download) and the grouping profile. Each problem comes with a one-line fix.
- **All projects** lists each project with its next step and spend. **Create a project** asks for
  a name and, if you like, a starting search query. **Open a shared project** opens a package
  someone sent you, uploaded or from `checkpoint-bundles/`, as a new project.
- **The project page** shows the steps in pipeline order with their status (done, to run, out of
  date, waiting), the next step, whether the question groups are current, the budget and the spend
  by step, and the grouping profile: cancer, fracture, or a profile file you upload.
- **Each step has its own page**: Protocol, Find & screen, Full text, Extract, Standardize terms,
  Classify estimates, Group by question, Dashboard, and Refresh. A paid step
  shows its estimate first, from the same dry run as the command line and with no model calls, and
  runs only when you press **Confirm and run**. Find and Refresh count the PubMed records for free
  before they estimate, and a run screens every record counted (PubMed returns at most 10,000 for
  one search); both start from the search last run in the project.
- **Runs** go on in the background with a progress bar, so you can leave the page and come back.
  One run per project at a time. **Cancel** stops a run before its next model call (Full text:
  before its next study). Calls already sent are paid for, so the run waits for them, and the page
  says how many there are. Extract, Standardize terms and Classify estimates keep
  finished work, so running them again continues where they stopped; Find and Refresh start over and
  pay again, and their Cancel button and summary say so. A paid run also stops when the project
  budget is used up; free steps run whatever the budget.
- **Full text** is where full text is collected. It lists what the automatic search found, the
  PDFs you uploaded, and the studies still missing with the reason. Fetching open full text is
  free. You can also add all your PDFs at once, by drag and drop or by choosing several files.
  Each PDF goes to the study whose DOI or PMID it prints near its start. One that prints only the
  title waits until you press **Confirm**, and says so when it prints another DOI, as a comment on
  the paper does. A summary counts what was filed, and what was not stays listed until you remove
  it. `ingest --confirm FILE.pdf --study-id ID` does the same as Confirm. Extract, run from the app, reads only what is
  collected here, so its estimate covers everything it will extract. (The `extract` command also
  looks online for missing full text.)
- **Extract** also checks each study it reads against its abstract: is every ratio and group
  difference printed there among the findings? A result that is missing, or that its finding gives
  with another value, is under "Needs your attention", where you can add the finding by hand or
  extract the study again. **Check against the abstracts** does the same for studies already
  extracted. It is free unless a model has to be asked, and shows the cost first.
- **Dashboard** opens the same pages as `dashboard.html` inside the app, marked "Internal view".
  There each study also has its whole passage with a link to the finding, your notes, and the
  buttons Mark reviewed, Flag on dashboard, Check again and Extract again (the last two show their
  cost and ask first). **All findings** lists every finding in use, also those in no question,
  with the reason. The step's page has the button **Build public site**.
- **Back up & share** makes one file to send to a colleague, saves backups you can restore, opens
  shared projects, and lists everything saved with its size.

## Simple and Detailed views

Every step page has two views, chosen with the switch at its top and remembered by the browser.
**Simple**, shown first, says where the step stands in one line and lists what needs a person,
ranked by its effect on the dashboard, with buttons to act. It shows each study, finding and term
once: in place of a step's full list there is one line with the count and a link to Detailed. On
Full text, a reason that holds for every missing study is given once at the top with what to do,
and each study links to its article. A step that still has to run shows its cost unfolded.
**Detailed** shows everything at once, with the full lists, and has an upload for one study, for a
PDF that could not be matched. On the command
line, `summary <step>` prints the same as JSON (`--format text` to read it); it is free and changes
nothing.

## What each step saved

In Detailed, every step page lists what the step saved, with filters: records and decisions (Find & screen),
studies with their full text, findings and cost (Extract), terms with both models' answers
(Standardize terms), and estimates with each model's reason (Classify estimates). On the command
line, `results <step>` prints the same as JSON (`--needs-look` for the terms or estimates worth
checking). All of it is read from the project's files and costs nothing.

## Opening a shared project

Use **All projects → Open a shared project**, and upload the file or choose it from
`checkpoint-bundles/`. The project then opens on its dashboard, where **Project steps** leads to
the steps. Nothing is extracted again on import, and opening it needs no model calls and no Athena
download. Bundles contain article full text: share them only through storage approved for that,
never through git. More in [Backing up and sharing a project](checkpoint-transfer-user-guide.md).

## Replaying a finished project

**Replay the workflow**, on the home page, starts from the saved protocol of a finished project
and loads its recorded results one stage at a time, as a separate project. A stage loads only when
you click. Nothing is sent to other services and nothing is charged, so it is a way to show the
steps to someone. It needs a finished project with a dashboard.

## How to read

**How to read** on the dashboard starts a short tour. Its text, and that of the demo's tour of the
step pages, is in `src/living_evidence/tools/dashboard/site/tour.json`.

## Opening the app from another computer

Start it with `--host 0.0.0.0` (or the machine's address); it then asks for a sign-in. Create the
first account with
`living-evidence auth create-admin --db auth.sqlite3 --email <your email> --name "<your name>"`,
which asks for a password. The session cookie is sent over HTTPS only; on a plain-HTTP local
network add `--no-cookie-secure`. The app is built for one person, not as a shared service.

## A public, read-only copy

`living-evidence-ui --demo` starts the app without sign-in and refuses everything that would run or
change something. Its pages leave out costs, paths, notes and long passages, and serve no full
text. [The public demo server](demo-server.md) sets it up on a server.

To publish a dashboard as a website instead, use **Build public site** on the Dashboard page and
see [The public site](public-site.md).
