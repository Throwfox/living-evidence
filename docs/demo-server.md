# The public demo server

`living-evidence-ui --demo` starts a copy of the web app that can only be read. This page sets it up as a second instance on the VM, at `demo.living-evidence.fyi`. The internal copy at `app.living-evidence.fyi` is not touched.

|  | Internal copy | Demo |
|---|---|---|
| Address | `app.living-evidence.fyi` | `demo.living-evidence.fyi` |
| Listens on | as it is now | `127.0.0.2:8001` |
| Sign-in | yes | no |
| Projects | its own `stores` folder | `/srv/living-evidence-demo/stores` |
| Settings | with keys | `/etc/living-evidence-demo/config.json`, without keys |
| systemd unit | as it is now | `living-evidence-demo.service` |

## What a visitor can and cannot do

Visitors can open the project page, every step page, the dashboard with its question pages, and the three public tables (CSV).

The server answers 403 to every other request: runs, uploads, reviewer actions, settings, Back up & share, and creating, importing or deleting a project. It works from a list of what is open, so a page added to the app later stays closed until it is put on that list (`_OPEN` in `src/living_evidence/webapp/demo.py`). Buttons stay visible but are switched off, with a line that says why.

The pages leave out costs, folder paths, reviewers' notes and the names of uploaded files. Passages from papers are cut to 20 words, or fewer if `public_site.passage_words` is lower. Full texts have to be in the project folder, because the app uses them to work out each step's status, but no address serves them.

## Set it up

The commands assume Ubuntu and a user who can use `sudo`. Port 8001 on `127.0.0.2` must be free: `sudo ss -lntp | grep 8001` should print nothing.

### 1. Its own user, code and folders

```bash
sudo useradd --system --home-dir /srv/living-evidence-demo --shell /usr/sbin/nologin living-evidence-demo
sudo install -d -o root -g living-evidence-demo -m 0750 /srv/living-evidence-demo /srv/living-evidence-demo/stores /etc/living-evidence-demo
sudo git clone --branch dev https://github.com/Throwfox/living-evidence.git /srv/living-evidence-demo/app
sudo python3 -m venv /srv/living-evidence-demo/venv          # needs Python 3.11 or later
sudo /srv/living-evidence-demo/venv/bin/pip install '/srv/living-evidence-demo/app[ui]'
sudo chgrp -R living-evidence-demo /srv/living-evidence-demo/app /srv/living-evidence-demo/venv
```

### 2. Its settings, without keys

```bash
echo '{ "demo": { "noindex": true } }' | sudo tee /etc/living-evidence-demo/config.json
sudo chown root:living-evidence-demo /etc/living-evidence-demo/config.json
sudo chmod 0640 /etc/living-evidence-demo/config.json
```

Do not copy the internal `config.json`. The demo never calls a model, and at start it prints a warning if its settings hold a key.

### 3. The project

On your own computer, from the repository folder, copy the project without what the pages do not use:

```bash
rsync -a --delete \
  --exclude .DS_Store --exclude .progress.json \
  --exclude _checkpoints --exclude '_audit/chunk-checkpoints' \
  --exclude '_audit/runs/extract*' --exclude '_audit/runs/fidelity*' \
  stores/glp-1-hao-dec26 YOU@YOUR-VM:demo-upload/
```

For `glp-1-hao-dec26` this is about 290 MB instead of 1.2 GB. Every page is the same as with the full folder, with one exception: the Extract page no longer marks the studies that were extracted a second time.

Then on the VM:

```bash
sudo rsync -a --delete ~/demo-upload/ /srv/living-evidence-demo/stores/
sudo chown -R root:living-evidence-demo /srv/living-evidence-demo/stores
sudo chmod -R u=rwX,g=rX,o= /srv/living-evidence-demo/stores
```

The files belong to `root` and the demo's user can only read them.

**Another name for visitors.** The folder name is part of every address, and the project name is the title of the project page. To show something other than `glp-1-hao-dec26`, change the copy on the VM, not the original:

```bash
cd /srv/living-evidence-demo/stores
sudo mv glp-1-hao-dec26 glp-1-and-cancer
sudo mv glp-1-and-cancer/reviews/glp-1-hao-dec26.json glp-1-and-cancer/reviews/glp-1-and-cancer.json
sudo python3 - <<'PY'
import json, pathlib
path = pathlib.Path("glp-1-and-cancer/state.json")
state = json.loads(path.read_text())
state["project_name"] = "GLP-1 receptor agonists and cancer"
path.write_text(json.dumps(state, indent=2, ensure_ascii=False))
PY
```

With one project in the folder, the first page of the demo is that project. With several, it is a list of them.

### 4. The service

```bash
sudo install -o root -g root -m 0644 /srv/living-evidence-demo/app/deploy/demo/living-evidence-demo.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now living-evidence-demo
systemctl status living-evidence-demo --no-pager
```

The unit lets the demo write nothing and connect to nothing outside the VM. It also hides `/srv/living-evidence` and `/etc/living-evidence`, the folders of the setup in `deploy/lightsail`. If your internal copy lives somewhere else, put its folders in `InaccessiblePaths`.

On start the unit reads the project once, which takes a few seconds. After that the demo uses a little under 1 GB of memory for this project.

### 5. The address

Point `demo.living-evidence.fyi` at the VM and send it to `127.0.0.2:8001`. Use the block for the proxy you already have.

Caddy:

```
demo.living-evidence.fyi {
    encode gzip zstd
    reverse_proxy 127.0.0.2:8001
}
```

nginx, inside a `server` block with your certificate:

```
server_name demo.living-evidence.fyi;
location / {
    proxy_pass http://127.0.0.2:8001;
    proxy_set_header Host $host;
}
```

If the proxy runs in a container, it needs the host's network to reach `127.0.0.2`. Do not put a password in front of the demo, and do not open port 8001 in the firewall or in the Jetstream2 security group: the demo listens on the VM only.

## Check it

```bash
D=https://demo.living-evidence.fyi
curl -sI $D/ | grep -i x-robots-tag                                   # noindex, nofollow
curl -s -o /dev/null -w '%{http_code}\n' -L $D/                       # 200
curl -s -o /dev/null -w '%{http_code}\n' $D/setup                     # 403
curl -s -o /dev/null -w '%{http_code}\n' -X POST $D/store/x/step/extract/run    # 403
```

Then open the site in a private window: it asks for no sign-in, the Run buttons are switched off, and the tour is offered.

## Search engines

While `demo.noindex` is `true`, or missing, every answer carries `X-Robots-Tag: noindex, nofollow`, so search engines leave the demo out. To let them in, set it to `false` in `/etc/living-evidence-demo/config.json` and run `sudo systemctl restart living-evidence-demo`. There is no `robots.txt`, on purpose: a search engine has to be able to read a page to see that header.

## Update it

- **New results:** run step 3 again. The demo notices changed files by itself. If you gave the copy another name, use `~/demo-upload/glp-1-hao-dec26/` and `stores/glp-1-and-cancer/` as the two folders, then rename the reviews file and set the project name again.
- **New version of the app:** `sudo git -C /srv/living-evidence-demo/app pull`, then the `pip install` line of step 1 with `--upgrade`, then `sudo systemctl restart living-evidence-demo`.
- **Tour text:** it is in `src/living_evidence/tools/dashboard/site/tour.json` and changes with the version of the app.

To stop the demo: `sudo systemctl disable --now living-evidence-demo`.

## Names of standard terms

The Standardize terms page shows concept names only if `standard_vocab.index_path` in the settings points to a vocabulary index. Without one it shows concept numbers, and nothing else changes. The index holds SNOMED CT, which has its own licence. Check that your licence covers showing its terms on a public site before you copy the index to the VM.
