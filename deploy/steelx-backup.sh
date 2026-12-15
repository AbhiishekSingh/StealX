#!/bin/bash
# Nightly database backup (control C14). Run by steelx-backup.timer as the postgres user.
# Keeps 14 days of compressed dumps in /var/backups/steelx. Copy them off the server regularly:
# a backup on the same disk doesn't survive a lost server.
set -euo pipefail
DIR=/var/backups/steelx
KEEP_DAYS=14
mkdir -p "$DIR"
# Skip (and fail loudly) if the disk is nearly full rather than filling it up.
USED=$(df --output=pcent "$DIR" | tail -1 | tr -dc '0-9')
if [ "$USED" -ge 92 ]; then echo "Disk ${USED}% full: backup skipped" >&2; exit 1; fi
FILE="$DIR/steelx-$(date +%F-%H%M).dump"
pg_dump -Fc steelx > "$FILE.part"
mv "$FILE.part" "$FILE"
pg_restore --list "$FILE" > /dev/null   # check the dump is readable
find "$DIR" -name 'steelx-*.dump' -mtime +"$KEEP_DAYS" -delete
echo "Backup OK: $FILE ($(du -h "$FILE" | cut -f1))"
