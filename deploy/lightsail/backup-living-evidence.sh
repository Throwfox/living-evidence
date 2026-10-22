#!/usr/bin/env bash
set -euo pipefail

SOURCE_ROOT="/srv/living-evidence"
BACKUP_ROOT="/srv/living-evidence/backups"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
ARCHIVE="${BACKUP_ROOT}/living-evidence-data-${STAMP}.tar.gz"

install -d -o root -g living-evidence -m 0750 "${BACKUP_ROOT}"
tar -C "${SOURCE_ROOT}" -czf "${ARCHIVE}" stores checkpoint-bundles
chmod 0640 "${ARCHIVE}"
find "${BACKUP_ROOT}" -maxdepth 1 -type f -name 'living-evidence-data-*.tar.gz' -mtime +13 -delete

echo "Created ${ARCHIVE}"
