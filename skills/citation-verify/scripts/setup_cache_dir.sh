#!/usr/bin/env bash
# Verify the cache directory is excluded from iCloud sync. Falls back to .cache.nosync
# if the leading-dot exclusion is unreliable.
set -euo pipefail

VAULT="${OBSIDIAN_VAULT:-/Users/bianjiang/Library/Mobile Documents/iCloud~md~obsidian/Documents/ji0ng.bi0n}"
DIR="$VAULT/.cache/citation-verify"
ALT_DIR="$VAULT/.cache.nosync/citation-verify"

mkdir -p "$DIR"
DB="$DIR/cache.db"

sqlite3 "$DB" <<SQL
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS probe(id INTEGER);
INSERT INTO probe(id) VALUES (1);
SQL

sleep 2

needs_fallback=0
for sidecar in "$DB-wal" "$DB-shm"; do
    if [[ -f "$sidecar" ]]; then
        if xattr "$sidecar" 2>/dev/null | grep -q "com.apple.fileproviderfp"; then
            needs_fallback=1
            break
        fi
    fi
done

if [[ $needs_fallback -eq 1 ]]; then
    echo "iCloud is touching WAL/SHM in $DIR; switching to $ALT_DIR"
    mkdir -p "$(dirname "$ALT_DIR")"
    mkdir -p "$ALT_DIR"
    rsync -a "$DIR/" "$ALT_DIR/"
    rm -rf "$DIR"
    ln -sf "$ALT_DIR" "$DIR"
    echo "Cache now at $ALT_DIR (symlinked from $DIR)"
else
    echo "Cache verified at $DIR (iCloud-excluded)"
fi
