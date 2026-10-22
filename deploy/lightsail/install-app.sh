#!/usr/bin/env bash
set -euo pipefail

APP_ROOT="/srv/living-evidence"
APP_DIR="${APP_ROOT}/app"
VENV_DIR="${APP_ROOT}/venv"
STORES_DIR="${APP_ROOT}/stores"
BUNDLES_DIR="${APP_ROOT}/checkpoint-bundles"
CONFIG_DIR="/etc/living-evidence"
SERVICE_USER="living-evidence"
EXPECTED_BRANCH="checkpoint-import-and-ui-integration-2026-10"
EXPECTED_COMMIT="${EXPECTED_COMMIT:-}"

if [[ "$(id -u)" -ne 0 ]]; then
    echo "Run this script with sudo." >&2
    exit 1
fi

if [[ -d "${APP_DIR}/.git" ]]; then
    actual_branch="$(git -C "${APP_DIR}" branch --show-current)"
    actual_commit="$(git -C "${APP_DIR}" rev-parse HEAD)"
elif [[ -f "${APP_DIR}/.deployment-source" ]]; then
    # shellcheck disable=SC1091
    source "${APP_DIR}/.deployment-source"
    actual_branch="${DEPLOY_BRANCH:-}"
    actual_commit="${DEPLOY_COMMIT:-}"
else
    echo "Expected a Git checkout or .deployment-source at ${APP_DIR}." >&2
    exit 1
fi

if [[ "${actual_branch}" != "${EXPECTED_BRANCH}" ]]; then
    echo "Expected branch ${EXPECTED_BRANCH}; found ${actual_branch}." >&2
    exit 1
fi
if [[ -n "${EXPECTED_COMMIT}" && "${actual_commit}" != "${EXPECTED_COMMIT}" ]]; then
    echo "Expected commit ${EXPECTED_COMMIT}; found ${actual_commit}." >&2
    exit 1
fi

if ! id "${SERVICE_USER}" >/dev/null 2>&1; then
    useradd --system --home-dir "${APP_ROOT}" --shell /usr/sbin/nologin "${SERVICE_USER}"
fi

install -d -o "${SERVICE_USER}" -g "${SERVICE_USER}" -m 0750 \
    "${APP_ROOT}" "${STORES_DIR}" "${BUNDLES_DIR}"
install -d -o root -g "${SERVICE_USER}" -m 0750 "${CONFIG_DIR}"

chown -R root:"${SERVICE_USER}" "${APP_DIR}"
chmod -R g=rX,o= "${APP_DIR}"

if [[ ! -f "${CONFIG_DIR}/config.json" ]]; then
    printf '{}\n' > "${CONFIG_DIR}/config.json"
fi
chown root:"${SERVICE_USER}" "${CONFIG_DIR}/config.json"
chmod 0640 "${CONFIG_DIR}/config.json"

python3 -m venv "${VENV_DIR}"
"${VENV_DIR}/bin/python" -m pip install --upgrade pip
"${VENV_DIR}/bin/python" -m pip install "${APP_DIR}[ui]"
chown -R root:"${SERVICE_USER}" "${VENV_DIR}"
chmod -R g=rX,o= "${VENV_DIR}"

install -o root -g root -m 0644 \
    "${APP_DIR}/deploy/lightsail/living-evidence.service" \
    /etc/systemd/system/living-evidence.service

systemctl daemon-reload
systemctl enable living-evidence.service
systemctl restart living-evidence.service

healthy=0
for _ in {1..20}; do
    if curl --fail --silent --max-time 2 http://127.0.0.1:8010/ >/dev/null; then
        healthy=1
        break
    fi
    sleep 1
done
if [[ "${healthy}" -ne 1 ]]; then
    systemctl --no-pager --full status living-evidence.service
    journalctl -u living-evidence.service -n 100 --no-pager
    exit 1
fi

echo "Living Evidence is healthy on http://127.0.0.1:8010/."
echo "Deployed branch ${actual_branch} at commit ${actual_commit}."
