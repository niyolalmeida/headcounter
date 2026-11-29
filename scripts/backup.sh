#!/usr/bin/env bash
# Nightly PostgreSQL backup. Keeps BACKUP_KEEP_DAYS days of dumps.
# Copy the backup folder to an external drive or cloud for extra safety.
set -euo pipefail
BACKUP_DIR="${BACKUP_DIR:-/var/backups/headcounter}"
KEEP="${BACKUP_KEEP_DAYS:-7}"
mkdir -p "$BACKUP_DIR"
STAMP="$(date +%Y-%m-%d_%H%M)"
OUT="$BACKUP_DIR/headcounter_$STAMP.dump"
pg_dump --format=custom --file="$OUT.tmp" "${DATABASE_URL:?DATABASE_URL not set}"
mv "$OUT.tmp" "$OUT"
find "$BACKUP_DIR" -name 'headcounter_*.dump' -mtime +"$KEEP" -delete
echo "backup written: $OUT"
# Restore with:  pg_restore --clean --if-exists -d "$DATABASE_URL" <file>.dump
