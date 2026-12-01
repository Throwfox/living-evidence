#!/usr/bin/env bash
# Local install for macOS and Linux. Run from anywhere:  ./scripts/install.sh
#
# Builds two virtual environments, because the citation gate is a separate
# package that the pipeline runs as a subprocess and never imports:
#   .venv/                          living-evidence, its web app and test tools
#   skills/citation-verify/.venv/   the citation gate
# and creates config.json from config.example.json if there is none yet.
#
# Safe to run again: existing environments are reused and config.json is never
# overwritten. Set PYTHON=/path/to/python to choose the interpreter.
set -euo pipefail

cd "$(dirname "$0")/.."

is_supported() {
  "$1" -c 'import sys; sys.exit(0 if sys.version_info[:2] >= (3, 12) else 1)' 2>/dev/null
}

find_python() {
  if [ -n "${PYTHON:-}" ]; then
    if is_supported "$PYTHON"; then echo "$PYTHON"; return 0; fi
    echo "PYTHON=$PYTHON is not Python 3.12 or newer." >&2
    return 1
  fi
  for candidate in python3.12 python3.13 python3.14 python3 python; do
    if command -v "$candidate" >/dev/null 2>&1 && is_supported "$candidate"; then
      echo "$candidate"
      return 0
    fi
  done
  return 1
}

if ! PY="$(find_python)"; then
  cat >&2 <<'EOF'
Python 3.12 or newer was not found (the citation gate needs it).
  macOS:          brew install python@3.12
  Ubuntu/Debian:  sudo apt install python3.12 python3.12-venv
Then run this script again, or point it at an interpreter:
  PYTHON=/path/to/python3.12 ./scripts/install.sh
EOF
  exit 1
fi
echo "Using $("$PY" --version) at $(command -v "$PY")"

make_venv() {
  # $1 = directory. Reuse a working environment; otherwise (re)create it.
  if [ -x "$1/bin/python" ] && is_supported "$1/bin/python"; then
    echo "Reusing $1"
  else
    echo "Creating $1"
    rm -rf "$1"
    if ! "$PY" -m venv "$1"; then
      echo "Could not create a virtual environment. On Ubuntu/Debian install the venv package, e.g. sudo apt install python3.12-venv" >&2
      exit 1
    fi
  fi
  "$1/bin/python" -m pip install --quiet --upgrade pip
}

make_venv .venv
echo "Installing living-evidence into .venv"
.venv/bin/python -m pip install --quiet -e ".[dev]"

make_venv skills/citation-verify/.venv
echo "Installing the citation gate into skills/citation-verify/.venv"
# setuptools prints an informational notice about editable installs here; hide it.
PYTHONWARNINGS="ignore" skills/citation-verify/.venv/bin/python -m pip install --quiet -e skills/citation-verify

if [ -f config.json ]; then
  echo "Keeping your existing config.json"
else
  cp config.example.json config.json
  echo "Created config.json from config.example.json"
fi

cat <<'EOF'

Installed. Next:
  source .venv/bin/activate
  pytest                      # offline, about a minute
Then put your API keys in config.json (see the README).
EOF
