# Web app for local use (v1.0-beta.1)

> **Step names changed on 2026-12-26.** Fidelity is now Abstract check (`abstract-check`), Code is
> Standardize terms (`standardize-terms`), Label is Classify estimates (`classify-estimates`) and
> Synthesize is Group by question (`group-by-question`). This document keeps the names it was
> approved with; the old commands still work.

Approved by the project owner on 2026-12-02, with two additions (marked **Added:**). The
implementation plan is `docs/plans/2026-12-02-webapp-implementation.md`.

## Why

The owner will use the web app locally, alone. It must be easy to use and match the current
pipeline: today's pages run each step inside the page request (the page freezes), have no pages
for code, label or synthesize, and run paid extraction straight after a PDF upload.

## Approach

Extend the existing FastAPI app (server-built pages plus a little JavaScript): it already has
sign-in, the protocol setup steps, checkpoint import and export, and tests. The job runner is
copied from `lit-search-embase-wos` (`webapp/jobs.py`, with its tests); that branch stays
unchanged.

## Screens

1. **Projects (home):** each project with its current step and spend against budget; new project;
   import bundle; link to Setup.
2. **Setup:** OpenRouter key (set or not, never shown), citation gate (started and checked),
   Athena index (present, release; Build button, run in the background), default profile; a
   one-line fix beside anything missing.
3. **Project page:** the pipeline in order with each step done, to run, or out of date; the one
   next step; whether the synthesis is current; budget and spend by step, with a field to set the
   budget; profile chooser (cancer, fracture, or an uploaded profile file); the current run.
4. **Step pages, in order:** Protocol (existing), Find & screen, Full text, Extract, Fidelity,
   Code, Label, Synthesize, Dashboard, plus Refresh. A paid step shows its dry-run estimate
   (expected, high, budget left) and a Confirm button. Find has no dry run, so it shows a free
   PubMed count times the average screening cost per record.
5. **Run view (on every step page):** progress, current item, elapsed time, spend so far, Cancel;
   at the end a plain summary or the error. One run per project. Cancel stops before the next
   model call, like a cost cap: finished work and saved answers are kept. **Added:** for steps
   that start over when rerun (find and fidelity), the Cancel button and the summary say that a
   rerun starts again and pays again.
6. **Full text:** studies without full text with the reason and recovery routes; a free "Fetch
   open full text" button; PDF upload, which only files the PDF (extraction still asks first).
7. **Dashboard:** the synthesis dashboard inside the app with its switches and the out-of-date
   notice. **Added:** from any estimate, one click shows the finding behind it, with its quote and
   source (PMID, and the section or table when known), and from there the study.
8. **Checkpoints:** import and export as today, plus "Create dashboard checkpoint".

The old normalize, canonicalize, mismatch, vocabulary and review pages leave the navigation and
stay reachable by URL, unchanged.

## Underneath

- Background runs with cancel; model calls made in parallel threads count against the project
  budget.
- The CLI's code, label and synthesize steps move to one shared module used by the CLI and the app.
- Sign-in: none when bound to 127.0.0.1 or localhost, required for any other host. Without
  sign-in, requests from other sites are still refused, so a web page cannot start a paid run.
- One command starts it with defaults (`stores/`, `config.json`, 127.0.0.1:8000 or the next free
  port) and opens the browser.

## Out of scope

Multi-user hardening, hosted deployment, review screens for codes and labels, pooling, editing
profiles in the browser, surviving a server restart in the middle of a run (the run stops; files
and progress stay; a rerun resumes from saved answers), visual redesign beyond the new pages.

## Testing

Web tests with faked model calls; then a walkthrough in Chrome as a new user on the imported
GLP-1 × cancer store and the fracture project, with dry runs and existing results only. Any paid
run needs the owner's go-ahead.
