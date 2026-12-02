#!/usr/bin/env bash
# Nightly PostgreSQL backup for Tn25 (Constitution Principle VIII).
# Runs as the postgres user from tn25-backup.service. Keeps TN25_BACKUP_KEEP_DAYS days.
set -euo pipefail

backup_dir="${TN25_BACKUP_DIR:-/var/backups/tn25}"
keep_days="${TN25_BACKUP_KEEP_DAYS:-30}"

case "$keep_days" in
  ''|*[!0-9]*) echo "TN25_BACKUP_KEEP_DAYS must be a whole number" >&2; exit 1 ;;
esac

mkdir -p "$backup_dir"
file="$backup_dir/tn25-$(date +%Y%m%d-%H%M%S).dump"
pg_dump --format=custom --file="$file" tn25
echo "Backup written: $file"

# Remove only our own old dump files in the backup folder.
find "$backup_dir" -maxdepth 1 -type f -name 'tn25-*.dump' -mtime +"$keep_days" -print -delete
