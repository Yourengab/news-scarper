#!/usr/bin/env bash
set -euo pipefail

DB_PATH="${1:-/opt/newsbot/history.db}"
BACKUP_DIR="${2:-/mnt/hdd/backup/newsbot}"
RETENTION_DAYS=14

mkdir -p "$BACKUP_DIR"
STAMP=$(date +"%Y%m%d_%H%M%S")
TARGET="$BACKUP_DIR/history_${STAMP}.db"

sqlite3 "$DB_PATH" ".backup '$TARGET'"
find "$BACKUP_DIR" -name "history_*.db" -type f -mtime +"$RETENTION_DAYS" -delete
echo "Backup completed: $TARGET"
