# Backing up and sharing a project

A project can be backed up on your computer, or shared with someone else as one file. Both are
free: neither runs a step nor calls a model.

- A **backup** is a full copy of the project, kept inside the project's own folder. You can go
  back to it later.
- A **shared package** is one `.lecp.zip` file in `checkpoint-bundles/`. Opened on another
  computer, it becomes a new project with the dashboard and all results.

Both contain article full text. Share a package only through storage approved for that, and never
through git (`checkpoint-bundles/` is git-ignored). API keys and `config.json` are never included.

## In the web app

Open the project and choose **Back up & share** in the left menu.

**Share this project.** Give it a name, or keep the suggested one, and press the button. A project
of 100 studies takes about half a minute. The page then shows the file's name, its place on disk
and its size, with a download link and, on a Mac, **Show in Finder**. Findings must have been
grouped by question first. If the dashboard is out of date, the page says so before you share.

**Back up this project.** Give it a name and, if you like, a note saying why you saved it.

**Open a shared project.** Choose a package from `checkpoint-bundles/`, or upload one. Every file in
it is checked against its SHA-256 before the new project is created. The project page then shows
the next step. The same form is on the **All projects** page.

**Everything saved** lists the project's backups, including those the app takes by itself after
some steps, and every shared package in `checkpoint-bundles/`, also those made from other projects.

- **Restore** (backups only) asks you to confirm, saves what you have now as a backup, and then puts
  the project back. The record of money spent is kept. It waits until no step is running.
- **Download** on a backup packs it into a file first. That file opens with **Open a shared
  project**, so it also serves as a copy to keep elsewhere.
- **Delete** asks you to confirm, and cannot be undone.
- **Details** has the number of files, the exact size and, for a package, the SHA-256. To check a
  download, compare it with `shasum -a 256 <file>` (Windows: `Get-FileHash <file>`).

## On the command line

```bash
living-evidence share  --store stores/<slug> --name "Round 1"
living-evidence backup --store stores/<slug> --name "Before cleaning" --note "why"
living-evidence backup --store stores/<slug> --list
living-evidence backup --store stores/<slug> --edit extract.3 --note "a better note"

living-evidence checkpoint-bundle-inspect checkpoint-bundles/<file>.lecp.zip --format text
living-evidence checkpoint-bundle-import  checkpoint-bundles/<file>.lecp.zip \
    --target-store stores/<new-slug> --project-name "New project"
```

A backup's key, such as `extract.3`, is its stage folder and version under `_checkpoints/`. To
restore it: `living-evidence checkpoint-restore --store stores/<slug> --phase extract --version 3`.

The older commands `checkpoint-create`, `checkpoints` and `checkpoint-export` still work.

## Packages made by earlier versions

They open as before. A package saved in the older pipeline (at its normalize, canonicalize or
mismatch stage) continues at **Standardize terms**; those older steps are never needed.

The file format is described in [checkpoint-bundle-format.md](checkpoint-bundle-format.md).
