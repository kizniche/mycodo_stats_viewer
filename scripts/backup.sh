#!/bin/sh
# Back up the statistics database to backups/<date and time>, then delete
# backups older than KEEP_DAYS days (default 35). Run as root (the backup
# files are written by the container as root), for example weekly from cron.
set -eu
cd "$(dirname "$0")/.."

NAME="$(date +%Y-%m-%d_%H%M%S)"
KEEP_DAYS="${KEEP_DAYS:-35}"

# InfluxDB runs as user 1500 in its container and writes the backup there
mkdir -p backups
chown 1500:1500 backups

docker compose exec -T influxdb sh -c 'influxd backup -portable -db "$INFLUXDB_DB" "/backups/$1"' sh "$NAME"
echo "Backup written to backups/$NAME"

find backups -mindepth 1 -maxdepth 1 -type d -mtime "+$KEEP_DAYS" -exec rm -rf {} +
