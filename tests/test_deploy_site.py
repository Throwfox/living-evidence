"""Putting the public site online. Nothing here reaches Cloudflare: the lock runs in Node, and
the script meets stand-ins for `npx` and `curl` that only write down what they were asked."""
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
LOCK = ROOT / "deploy" / "public-site" / "functions" / "_middleware.js"
SCRIPT = ROOT / "scripts" / "deploy_site.sh"
needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
needs_bash = pytest.mark.skipif(shutil.which("bash") is None or os.name == "nt" or shutil.which("node") is None, reason="bash and node are needed")


# ---- the lock ----

@needs_node
def test_the_lock_opens_only_with_the_password_and_never_without_one_set(tmp_path):
    shutil.copy(LOCK, tmp_path / "lock.mjs")
    (tmp_path / "run.mjs").write_text("""
import {onRequest} from "./lock.mjs";
let served=0;
const next=async()=>{served++;return new Response("the site",{status:200,headers:{"Content-Type":"text/html","Cache-Control":"public, max-age=3600"}});};
const ask=async(header,{password="pass:wörd-1",url="https://preview.x.pages.dev/q/one/"}={})=>{
  const before=served, r=await onRequest({request:new Request(url,{headers:header?{Authorization:header}:{}}),env:password?{SITE_PASSWORD:password}:{},next});
  return {status:r.status,text:await r.text(),served:served-before,robots:r.headers.get("X-Robots-Tag"),cache:r.headers.get("Cache-Control"),
    asks:r.headers.get("WWW-Authenticate"),to:r.headers.get("Location"),type:r.headers.get("Content-Type")};};
const basic=t=>"Basic "+Buffer.from(t,"utf8").toString("base64");
console.log(JSON.stringify({none:await ask(),wrong:await ask(basic("preview:nope")),empty:await ask(basic("preview:")),broken:await ask("Basic !!!"),
  bearer:await ask("Bearer pass:wörd-1".replace("ö","o")),right:await ask(basic("anyone:pass:wörd-1")),unset:await ask(basic("a:"),{password:""}),
  http:await ask(basic("a:pass:wörd-1"),{url:"http://preview.x.pages.dev/data/estimates.csv"})}));
""", encoding="utf-8")
    run = subprocess.run(["node", str(tmp_path / "run.mjs")], capture_output=True, text=True, timeout=60)
    assert run.returncode == 0, run.stderr[-2000:]
    out = json.loads(run.stdout)
    for name in ("none", "wrong", "empty", "broken", "bearer"):
        assert out[name]["status"] == 401 and out[name]["served"] == 0 and out[name]["asks"].startswith("Basic "), name
    assert out["unset"]["status"] == 503 and out["unset"]["served"] == 0                       # closed, not open
    assert out["http"]["status"] == 301 and out["http"]["to"].startswith("https://") and out["http"]["served"] == 0
    assert out["right"]["status"] == 200 and out["right"]["text"] == "the site" and out["right"]["type"] == "text/html"
    for answer in out.values():
        assert "noindex" in answer["robots"] and "no-store" in answer["cache"] and "wörd" not in json.dumps(answer, ensure_ascii=False)


# ---- the script ----

NPX = """#!/usr/bin/env bash
# stands in for npx: writes down what was asked, answers like wrangler
echo "$* | in: $(ls -A | tr '\\n' ' ')" >> "$LOG"
case "$*" in
  *whoami*) echo "${WHO:-You are logged in}" ;;
  *"project list"*) if [ -f "$LOG.made" ]; then echo '[{"Project Name":"living-evidence-glp1","Project Domains":"living-evidence-glp1-x9.pages.dev"}]'; else echo '[]'; fi ;;
  *"project create"*) touch "$LOG.made" ;;
  *"secret list"*) [ -f "$LOG.secret" ] && echo "  - SITE_PASSWORD: Value Encrypted" || true ;;
  *"secret put"*) cat > "$LOG.secret" ;;
esac
"""
CURL = """#!/usr/bin/env bash
# stands in for curl: the site, behind a lock unless OPEN is set
out=/dev/null; url=""; key=""
while [ $# -gt 0 ]; do case "$1" in -o) out="$2"; shift 2 ;; -w|-A) shift 2 ;; -K) key="$(cat)"; shift 2 ;; -s) shift ;; *) url="$1"; shift ;; esac; done
echo "curl $url" >> "$LOG"
path="${url#https://preview.living-evidence-glp1-x9.pages.dev/}"
if [ -n "${OPEN:-}" ] || [ "$key" = "user = \\"preview:$(cat "$LOG.secret" 2>/dev/null)\\"" ]; then cat "$SITE/${path}index.html" > "$out" 2>/dev/null; printf 200; else printf 401; fi
"""


@pytest.fixture
def deploy(tmp_path):
    tools, site, log = tmp_path / "bin", tmp_path / "site", tmp_path / "log"
    tools.mkdir()
    for name, text in (("npx", NPX), ("curl", CURL), ("sleep", "#!/usr/bin/env bash\n")):
        (tools / name).write_text(text)
        (tools / name).chmod(0o755)
    (site / "q" / "one").mkdir(parents=True)
    (site / "index.html").write_text("home")
    (site / "q" / "one" / "index.html").write_text("question")
    (site / "site.json").write_text(json.dumps({"made_by": "living-evidence export-site"}, indent=1))

    def run(*given, answer="", **extra):
        done = subprocess.run(["bash", str(SCRIPT), *given], input=answer, capture_output=True, text=True, timeout=60, cwd=tmp_path,
                              env={"PATH": f"{tools}:{os.environ['PATH']}", "HOME": str(tmp_path), "LOG": str(log), "SITE": str(site), **extra})
        return done, (log.read_text().splitlines() if log.exists() else [])
    run.site, run.log = site, log
    return run


@needs_bash
def test_a_preview_sets_the_password_before_it_uploads_and_checks_the_lock(deploy):
    done, asked = deploy("preview", "--site", str(deploy.site))
    assert done.returncode == 0, done.stderr
    password = Path(f"{deploy.log}.secret").read_text()
    assert len(password) >= 24 and f"Password: {password}" in done.stdout
    order = [next(i for i, line in enumerate(asked) if part in line) for part in ("project create", "secret put SITE_PASSWORD", "pages deploy")]
    assert order == sorted(order)
    upload = next(line for line in asked if "pages deploy" in line)
    assert "--branch preview" in upload and "in: functions " in upload                    # the lock goes with it
    assert "--env preview" in next(line for line in asked if "secret put" in line) and not any(password in line for line in asked)
    assert "Without the password: 401" in done.stdout and done.stdout.count("is the same as the page on this computer") == 2
    assert "https://preview.living-evidence-glp1-x9.pages.dev" in done.stdout             # the address Cloudflare really gave
    again, _ = deploy("preview", "--site", str(deploy.site))
    assert again.returncode == 0 and "Password: unchanged" in again.stdout and Path(f"{deploy.log}.secret").read_text() == password


@needs_bash
def test_a_preview_that_opens_without_the_password_is_reported(deploy):
    done, _ = deploy("preview", "--site", str(deploy.site), OPEN="yes")
    assert done.returncode == 1 and "without a password, not 401" in done.stderr


@needs_bash
def test_going_public_leaves_the_lock_out_and_asks_first(deploy):
    done, asked = deploy("public", "--site", str(deploy.site), answer="no\n")
    assert done.returncode == 1 and "nothing was sent" in done.stderr and not any("pages deploy" in line for line in asked)
    done, asked = deploy("public", "--site", str(deploy.site), answer="public\n")
    upload = next(line for line in asked if "pages deploy" in line)
    assert done.returncode == 0 and "--branch public" in upload and upload.endswith("| in: ") and "secret" not in " ".join(asked)
    assert "Public: https://living-evidence-glp1-x9.pages.dev" in done.stdout


@needs_bash
def test_nothing_is_asked_of_cloudflare_until_everything_is_right(deploy, tmp_path):
    done, asked = deploy("preview", "--site", str(deploy.site), "--check")
    assert done.returncode == 0 and "nothing was sent" in done.stdout and asked == []
    (tmp_path / "photos").mkdir()
    for given in (("preview", "--site", str(tmp_path / "photos")), ("preview", "--name", "Bad Name!"), ("sideways",), (), ("preview", "--what")):
        done, asked = deploy(*given)
        assert done.returncode != 0 and asked == [], given
    done, asked = deploy("preview", "--site", str(deploy.site), WHO="You are not authenticated. Please run `wrangler login`.")
    assert done.returncode == 1 and "log in first" in done.stderr and len(asked) == 1


def test_no_password_or_address_of_a_person_is_in_these_files():
    import re
    for path in (LOCK, SCRIPT, ROOT / "docs" / "public-site.md", ROOT / "deploy" / "public-site" / "placeholder" / "index.html"):
        text = path.read_text(encoding="utf-8")
        assert not re.search(r"[\w.+-]+@(?!4\b)[\w-]+\.[a-z]{2,}", text) and "/Users/" not in text, path.name
