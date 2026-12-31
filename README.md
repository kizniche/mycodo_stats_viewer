## Mycodo Anonymous Statistics Viewer

Version: 2.2.0

#### For use with [Mycodo](https://github.com/kizniche/Mycodo)

Mycodo installs that haven't turned off anonymous statistics send them to an InfluxDB 1.x database. This repository runs that database and a web page to view the statistics, with Docker.

This is not meant for public use (my server stores the data and is only readable by me). It's here to show how the statistics are viewed, and to preserve the code.

![Overview page, dark theme](screenshots/overview.png)

![Installs page, light theme (install IDs hidden)](screenshots/installs.png)

### What runs

- **influxdb**: InfluxDB 1.13 with authentication on. Mycodo installs write with a write-only user; the viewer reads with a read-only user.
- **viewer**: the web pages (Flask and gunicorn), at `http://<server>:5000` by default:
  - **Overview** (`/`): what every version sends, for a chosen timeframe: installs per week (total, Mycodo 8 beside 9, or by version), versions, operating systems, hardware, a map of countries, and how many moved from Mycodo 8 to 9, run both, started with 9 or went back to 8.
  - **Mycodo 8** (`/mycodo/8`): only what Mycodo 8 and older send, also the features in use, and from 8.20 on the CPU architecture, Python version, Docker or native install, and the module types in use.
  - **Mycodo 9** (`/mycodo/9`): only what Mycodo 9 sends, also the number of Outputs.
  - **Installs** (`/installs`): every computer that reported in the timeframe, with search, filters (also by what became of Mycodo 8 and 9 on it), sorting and pages.
  - **Install** (`/install/<id>`): one install's details, version history, configuration over time, module types in use (from 8.20) and reports.

Mycodo 8 and 9 give a Raspberry Pi the same anonymous ID, and most other computers too. Mycodo 9 adds the tag `major` with the value 9 to what it sends; reports without it are from Mycodo 8 or older. A computer that runs both counts once as a computer, and once in each version.

The database is kept in the Docker volume `mycodo-stats_influxdb-data`, and backups in `backups/` next to this file.

The viewer keeps a copy of what the pages show (the latest statistics and first report of each install, installs per week, and installs per version per week) in the volume `mycodo-stats_viewer-data`. Opening the page first reads only what arrived since the last time. The first time reads the whole history, in pieces, which takes a few minutes; to do it ahead of time:

```bash
docker compose exec viewer python store.py
```

### Setup

Needs Docker with the compose plugin.

```bash
git clone https://github.com/kizniche/mycodo_stats_viewer.git
cd mycodo_stats_viewer
cp .env.example .env
nano .env
```

In `.env`, set the three passwords. `INFLUXDB_WRITE_USER` and `INFLUXDB_WRITE_USER_PASSWORD` must match `STATS_USER` and `STATS_PASSWORD` in Mycodo's `mycodo/config.py`, because that's what installs send. Set `INFLUXDB_PORT` if 8086 is already used on the server.

```bash
docker compose up -d
```

The users and the database are created on the first start.

To show names instead of anonymous IDs for your own installs, copy `config/own_ids.example.json` to `config/own_ids.json`, edit it, and restart the viewer (`docker compose restart viewer`).

**Port forwarding:** Mycodo installs send to `STATS_HOST:STATS_PORT` from Mycodo's `config.py`. Forward that port from the router to this server's `INFLUXDB_PORT`.

### Moving the data from another server

On the old server:

```bash
influxd backup -portable -db mycodo_stats ~/mycodo_stats_backup
```

Copy the `mycodo_stats_backup` folder into `backups/` here, then:

```bash
sudo scripts/restore.sh mycodo_stats_backup
```

This replaces the data in the database with the backup and sets the users' permissions again. Then switch the port forwarding to this server.

### Backups

```bash
sudo scripts/backup.sh
```

writes `backups/<date and time>` and deletes backups older than 35 days (`KEEP_DAYS` changes that). For a weekly backup, add to root's crontab (`sudo crontab -e`), with the path to this folder:

```
0 4 * * 0 /opt/mycodo-stats/scripts/backup.sh >> /var/log/mycodo-stats-backup.log 2>&1
```

Restore a backup with `sudo scripts/restore.sh <folder in backups/>`.

### Updating

```bash
git pull
docker compose up -d --build
```

Install 2.2.0 of the viewer before any Mycodo 9 sends statistics: an older one doesn't look at `major` and stores what Mycodo 9 sends as Mycodo 8's. If that happened, or to go back to a version before 2.2.0, delete the viewer's copy. It reads the whole history again the next time a page is opened:

```bash
docker compose exec viewer rm /data/viewer.db
docker compose restart viewer
```

### Queries from the command line

```bash
docker compose exec influxdb sh -c 'influx -username "$INFLUXDB_READ_USER" -password "$INFLUXDB_READ_USER_PASSWORD" -database "$INFLUXDB_DB"'
```

uses the read-only user from `.env` without typing the password.

### Development and tests

```bash
python -m venv env
env/bin/pip install -r requirements.txt pytest
env/bin/python -m pytest tests
```

The tests replace InfluxDB and the stored copy with sample data, so they need neither.

### Licence

GPL-3.0, see `LICENSE`.

Included from elsewhere:

- `static/vendor/echarts/`: [Apache ECharts](https://echarts.apache.org/) 5.5.1, Apache License 2.0 (its `LICENSE` and `NOTICE` are next to it).
- `static/vendor/natural-earth/`: country shapes from [Natural Earth](https://www.naturalearthdata.com/), public domain.
