#!/usr/bin/env bash
# Put the exported public site on Cloudflare Pages, from your own terminal.
#
#   scripts/deploy_site.sh preview    locked with a password, never indexed
#   scripts/deploy_site.sh public     open to everyone, may be indexed
#
# Options: --site <folder>   the export (default: the one folder in public-site/)
#          --name <project>  the Pages project (default: living-evidence-glp1)
#          --new-password    (preview) replace the password
#          --check           say what would happen, and stop before Cloudflare is asked anything
#
# Log in first with `npx wrangler login`. The password is made here, kept by Cloudflare as a
# secret and shown to you once; it is not written to any file. See docs/public-site.md.
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
lock="$root/deploy/public-site/functions"
mode="${1:-}"; name="living-evidence-glp1"; site=""; renew=""; dry=""
[ $# -gt 0 ] && shift
usage() { sed -n '2,14p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; }
stop() { echo "Stopped: $1" >&2; exit 1; }
while [ $# -gt 0 ]; do
  case "$1" in
    --site) site="${2:-}"; [ -n "$site" ] || stop "--site needs a folder"; shift 2 ;;
    --name) name="${2:-}"; [ -n "$name" ] || stop "--name needs a project name"; shift 2 ;;
    --new-password) renew=yes; shift ;;
    --check) dry=yes; shift ;;
    *) usage >&2; stop "unknown option $1" ;;
  esac
done
case "$mode" in
  preview|public) ;;
  -h|--help|help) usage; exit 0 ;;
  *) usage >&2; exit 2 ;;
esac
printf '%s' "$name" | grep -Eq '^[a-z0-9]([a-z0-9-]{0,56}[a-z0-9])?$' || stop "a project name has small letters, digits and hyphens only"

# ---- the folder: a finished export, which export-site writes only after its privacy check ----
if [ -z "$site" ]; then
  found=""
  for one in "$root"/public-site/*/site.json; do
    [ -f "$one" ] || continue
    [ -z "$found" ] || stop "public-site/ holds several exports; choose one with --site"
    found="$(dirname "$one")"
  done
  [ -n "$found" ] || stop "no export in public-site/. Build it first: living-evidence export-site --project <name>"
  site="$found"
fi
[ -d "$site" ] || stop "no folder at $site"
site="$(cd "$site" && pwd)"
grep -q '"made_by": "living-evidence export-site"' "$site/site.json" 2>/dev/null && [ -f "$site/index.html" ] \
  || stop "$site is not an export made by living-evidence export-site"
[ ! -e "$site/functions" ] && [ ! -e "$site/_worker.js" ] || stop "$site holds server code; export it again"

files="$(find "$site" -type f | wc -l | tr -d ' ')"
echo "Site:     $site"
echo "          $files files, built $(date -r "$site/site.json" '+%Y-%m-%d %H:%M' 2>/dev/null || echo 'at an unknown time')"
if [ "$mode" = preview ]; then
  echo "Goes to:  the preview of the Pages project $name (asks for a password, not indexed)"
else
  echo "Goes to:  the public address of the Pages project $name (open to everyone, may be indexed)"
fi
[ -z "$dry" ] || { echo "Checked only; nothing was sent."; exit 0; }

# Wrangler uploads a `functions` folder from the folder it is started in, so it is started in
# an empty one, which gets the lock for a preview and nothing for the public site.
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
cd "$work"
wrangler() { npx --yes wrangler@4 "$@"; }

wrangler whoami >"$work/who.txt" 2>&1 || true
grep -qi "not authenticated\|not logged in" "$work/who.txt" && stop "log in first: npx wrangler login"
rm -f "$work/who.txt"

if [ "$mode" = public ]; then
  printf 'This puts the site online for everyone. Type "public" to go on: '
  read -r answer
  [ "$answer" = public ] || stop "nothing was sent"
fi

# The project's own address. Cloudflare adds letters to it when the name is taken by someone else.
domain() {
  wrangler pages project list --json >"$work/projects.json"
  node -e '
    const [file, name] = process.argv.slice(1), text = require("fs").readFileSync(file, "utf8");
    const project = JSON.parse(text.slice(text.indexOf("["))).find((p) => p["Project Name"] === name);
    const found = String((project || {})["Project Domains"] || "").split(/[\s,]+/).find((d) => d.endsWith(".pages.dev"));
    if (found) console.log(found);' "$work/projects.json" "$name"
  rm -f "$work/projects.json"
}
host="$(domain)"
if [ -z "$host" ]; then
  echo "Creating the Pages project $name…"
  wrangler pages project create "$name" --production-branch public
  host="$(domain)"
  [ -n "$host" ] || stop "the project $name was not created"
fi

if [ "$mode" = public ]; then
  wrangler pages deploy "$site" --project-name "$name" --branch public --commit-dirty=true --commit-message "public"
  echo "Public: https://$host"
  exit 0
fi

# ---- the lock: the secret comes before the upload that uses it ----
password="${SITE_PASSWORD:-}"
secrets="$(wrangler pages secret list --project-name "$name" --env preview 2>&1 || true)"
case "$secrets" in *SITE_PASSWORD*) known=yes ;; *) known="" ;; esac
if [ -z "$password" ] && { [ -z "$known" ] || [ -n "$renew" ]; }; then
  password="$(openssl rand -base64 48 | tr -dc 'A-Za-z0-9' | cut -c1-28)"
  [ "${#password}" -ge 24 ] || stop "could not make a password"
fi
if [ -n "$password" ]; then
  printf '%s' "$password" | wrangler pages secret put SITE_PASSWORD --project-name "$name" --env preview
fi
mkdir functions
cp "$lock/_middleware.js" functions/
wrangler pages deploy "$site" --project-name "$name" --branch preview --commit-dirty=true --commit-message "locked preview"

# ---- look at it from outside ----
address="https://preview.$host"
status() { curl -s -o "$1" -w '%{http_code}' -A "living-evidence-deploy-check" "${@:2}" || true; }
echo "Checking the lock…"
got=""
for _ in 1 2 3 4 5 6 7 8 9 10 11 12; do          # a first address can take a minute to appear
  got="$(status /dev/null "$address/")"
  [ "$got" = 401 ] && break
  sleep 5
done
question=""
for one in "$site"/q/*/; do question="q/$(basename "$one")/"; break; done
if [ "$got" != 401 ] || [ "$(status /dev/null "$address/$question")" != 401 ] || [ "$(status /dev/null "$address/data/estimates.csv")" != 401 ]; then
  stop "$address answered $got without a password, not 401. Open it in a private window. If it shows the site without asking, delete that deployment in the Cloudflare dashboard."
fi
echo "Without the password: 401, as it should be."
if [ -n "$password" ]; then
  for page in "" "$question"; do
    code="$(printf 'user = "preview:%s"\n' "$password" | status "$work/page.html" -K - "$address/$page")"
    [ "$code" = 200 ] && cmp -s "$work/page.html" "$site/${page}index.html" \
      && echo "With the password: /$page is the same as the page on this computer." \
      || echo "With the password: /$page answered $code or differs from the page on this computer. Look at it in a browser."
  done
fi
echo
echo "Preview:  $address"
echo "User:     preview (any name works)"
if [ -n "$password" ]; then echo "Password: $password   (shown once: keep it now)"; else echo "Password: unchanged (make a new one with --new-password)"; fi
echo "Once, in the Cloudflare dashboard: this project > Settings > Runtime > choose \"Fail closed\","
echo "so that the lock also holds if the day's free requests run out."
