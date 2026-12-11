#!/bin/sh
# Replace the statistics database with a portable backup in backups/<folder>,
# made by scripts/backup.sh or by "influxd backup -portable -db mycodo_stats"
# on another server. The current data in the database is deleted.
set -eu
cd "$(dirname "$0")/.."

if [ $# -ne 1 ] || [ ! -d "backups/$1" ]; then
    echo "Usage: $0 <folder in backups/>"
    exit 1
fi

printf "This replaces all data in the statistics database with backups/%s. Type yes to continue: " "$1"
read -r answer
[ "$answer" = "yes" ] || exit 1

# Stop before deleting anything if InfluxDB isn't answering (for example
# still on its first start)
if ! docker compose exec -T influxdb sh -c 'influx -username "$INFLUXDB_ADMIN_USER" -password "$INFLUXDB_ADMIN_PASSWORD" -execute "SHOW DATABASES"' > /dev/null; then
    echo "InfluxDB isn't ready. Check \"docker compose logs influxdb\" and try again."
    exit 1
fi

# InfluxDB runs as user 1500 in its container and reads the backup there
chown -R 1500:1500 "backups/$1"

docker compose stop viewer

docker compose exec -T influxdb sh -c '
    set -eu
    run() { influx -username "$INFLUXDB_ADMIN_USER" -password "$INFLUXDB_ADMIN_PASSWORD" -execute "$1"; }
    run "DROP DATABASE \"$INFLUXDB_DB\""
    influxd restore -portable -db "$INFLUXDB_DB" "/backups/$1"
    run "GRANT WRITE ON \"$INFLUXDB_DB\" TO \"$INFLUXDB_WRITE_USER\""
    run "GRANT READ ON \"$INFLUXDB_DB\" TO \"$INFLUXDB_READ_USER\""
' sh "$1"

# The viewer's stored copy of the page data no longer matches; it's rebuilt
# on the next page load
docker compose run --rm --no-deps --entrypoint rm viewer -f /data/viewer.db

docker compose up -d viewer
echo "Restored backups/$1"
