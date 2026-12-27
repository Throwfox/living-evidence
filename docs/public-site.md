# The public site

The dashboard can also be written as a website that anyone can read: an index of the questions,
one page per question, how it is made, and tables to download. It is a folder of plain files.
Building it is free, uses no model and puts nothing online.

## Build it

In the app: **Dashboard** → **Build public site (free)**. Or:

```bash
living-evidence export-site --project <project name>
```

The folder is `public-site/<project name>/` in this repository (ignored by git). To look at it:

```bash
python3 -m http.server 8080 --directory public-site/<project name>
```

and open <http://127.0.0.1:8080>.

Internal notes, reviewer actions, costs, IDs, file paths and settings are left out, and passages
from papers are cut short. Before the folder replaces the last one, every file in it is checked
for internal IDs, paths, keys, words that judge authors, and passages that are too long. If
anything is found, nothing is written and the command says where it was.

Settings, in `config.json` under `public_site`:

| Setting | What it does | Default |
|---|---|---|
| `passage_words` | The most words of a passage. `0` gives only the place in the paper. | `20` |
| `report_url` | Where "Report a problem" leads: an `https://` page or a `mailto:` address. Empty hides the link. It is shown to everyone. | empty |
| `version` | The version in the citation, if it should differ from the program's. | the program's |

After Group by question or Dashboard has run again, build the site again, then upload it again.

## Before you put it online

Both ways below use Cloudflare Pages and the same idea: the real site goes to a **preview**
deployment, which is locked. The project's main address stays empty, or shows a placeholder,
until you decide to go public.

|  | (a) Cloudflare dashboard | (b) `scripts/deploy_site.sh` |
|---|---|---|
| Command line | not needed | needed |
| Lock | Cloudflare Access: a sign-in with your email | a password |
| Limit | 1,000 files for each upload | 20,000 files |

A dashboard upload does not run the password lock, so in (a) Cloudflare Access is the only lock.

## (a) Upload in the Cloudflare dashboard, lock with Access

The order matters: the lock is on before the real site is uploaded.

1. Build the site. Check that the folder has fewer than 1,000 files:
   `find public-site/<project name> -type f | wc -l`.
2. In the [Cloudflare dashboard](https://dash.cloudflare.com), open **Workers & Pages** →
   **Create application** → **Get started**, next to *Drag and drop your files*.
3. Give the project a name, such as `living-evidence-glp1`. Upload the folder
   `deploy/public-site/placeholder` (a page that says "Nothing here yet") and choose **Deploy
   site**. This page is public and holds nothing.
4. Open the project → **Settings** → **General** → **Enable access policy**. Preview deployments
   now ask for a sign-in.
5. Choose **Manage** beside that policy. In its *Allow* policy, keep a single *Include* rule:
   selector **Emails**, value your email address. Save.
6. If the sign-in page later offers no way to get a code by email, add it in **Zero Trust** →
   **Integrations** → **Identity providers** → **Add new** → **One-time PIN**.
7. Test the lock with the placeholder: in the project choose **Create a new deployment**, choose
   **Preview** (not Production), name the branch `preview`, and upload the placeholder folder
   again. Open the address it gives in a private window. It must ask you to sign in. If it
   shows "Nothing here yet" straight away, the lock is not on: go back to step 4.
8. **Create a new deployment** again → **Preview** → branch `preview` → upload
   `public-site/<project name>`. Open its address in a private window: first the sign-in, then
   the index and any question page.

Leave **Production** alone until you want the site to be public: the access policy of step 4
covers preview deployments only.

To update the preview, repeat step 8. **To go public**, repeat step 8 with **Production** instead
of Preview. No lock has to be removed.

## (b) Deploy from your own terminal, lock with a password

Needs Node.js. You log in yourself; the script only uses that login.

```bash
npx wrangler login                 # once; opens the browser
scripts/deploy_site.sh preview     # locked with a password, not indexed
```

The script takes the export in `public-site/` (name another with `--site`), creates the Pages
project if it is missing, makes a password, saves it at Cloudflare as a secret, and uploads the
site with the lock (`deploy/public-site/functions/_middleware.js`). Then it checks the address:
without the password the answer must be 401, and with it the index and a question page must be the
same as on this computer. It prints the address and the password **once**. The password is not
written to a file, so keep it somewhere safe.

Then, once, in the Cloudflare dashboard: the project → **Settings** → **Runtime** → choose **Fail
closed**. Without it, the site could be served without the lock if the day's free requests ran out.

| Command | What it does |
|---|---|
| `scripts/deploy_site.sh preview` | Update the locked preview. The password stays. |
| `scripts/deploy_site.sh preview --new-password` | Update it and make a new password. |
| `scripts/deploy_site.sh public` | **Make the site public**: no lock, and search engines may list it. Asks you to type `public` first. |
| `scripts/deploy_site.sh preview --check` | Say what would happen; send nothing. |

`--name` sets the Pages project (default `living-evidence-glp1`). If that name is taken, Cloudflare
adds letters to the address; the script prints the real one.

To take the site down, delete the deployment, or the project, in the Cloudflare dashboard.

## Another host

The folder has only relative links, so it runs on any static host. `404.html` and `_headers` are
read by Cloudflare Pages and do no harm elsewhere. Other hosts need their own lock.
