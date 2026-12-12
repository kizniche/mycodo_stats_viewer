# -*- coding: utf-8 -*-
"""
A stored copy of what the main page shows, so a page doesn't read the whole
history from InfluxDB each time:

- latest: the latest value of each statistic for each install
- first_seen: when each install first reported
- weekly: how many installs reported in each week
- version_weeks: how many installs reported each major.minor version, per week
- latest also keeps each install's newest install_details and module_counts
  points (sent from Mycodo 8.20), each as one JSON object of its fields

It's updated when a page is opened, from only the data that arrived since
the last update. The first update reads the whole history, in pieces so
InfluxDB's memory use stays low. To do the first update ahead of time:

    docker compose exec viewer python store.py
"""
import json
import os
import sqlite3
import threading
import time
import timeit

import influx
from config import STATS
from display import minor_version

STORE_PATH = os.environ.get('STORE_PATH', '/data/viewer.db')

# The measurements to store: the statistics shown, plus 'id', which the
# page can sort by
MEASUREMENTS = [stat for stat, _, _ in STATS] + ['id']

NS = 1_000_000_000

# Statistics were first sent in 2016
HISTORY_START = int(os.environ.get('HISTORY_START', '1451606400'))  # 2016-01-01 UTC

# Measurements with several fields per point, sent from Mycodo 8.20, which
# came out after this date
DETAILS = ['install_details', 'module_counts']
DETAILS_START = int(os.environ.get('DETAILS_START', '1796083200'))  # 2026-12-01 UTC

# Read history in 30-day pieces. One query over the whole history needs more
# memory than a 4 GB Pi has.
WINDOW_SECONDS = 30 * 86400

# Read again this much before the last update, so nothing written around the
# time of the last update is missed
OVERLAP_SECONDS = 3600

# InfluxDB's GROUP BY time(7d) weeks start on Thursdays, counted from
# 1970-01-01. Recount 26 weeks per query.
WEEK_SECONDS = 7 * 86400
WEEKS_PER_QUERY = 26

update_lock = threading.Lock()


def connect():
    db = sqlite3.connect(STORE_PATH)
    db.execute("""CREATE TABLE IF NOT EXISTS latest (
                      anonymous_id TEXT,
                      stat TEXT,
                      value TEXT,
                      time INTEGER,
                      PRIMARY KEY (anonymous_id, stat))""")
    db.execute("CREATE TABLE IF NOT EXISTS weekly (week TEXT PRIMARY KEY, installs INTEGER)")
    db.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value INTEGER)")
    db.execute("CREATE TABLE IF NOT EXISTS first_seen (anonymous_id TEXT PRIMARY KEY, time INTEGER)")
    db.execute("""CREATE TABLE IF NOT EXISTS version_weeks (
                      week TEXT,
                      version TEXT,
                      installs INTEGER,
                      PRIMARY KEY (week, version))""")
    return db


def get_meta(db, key):
    row = db.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return row[0] if row else None


def set_meta(db, key, value):
    db.execute("INSERT INTO meta (key, value) VALUES (?, ?) "
               "ON CONFLICT (key) DO UPDATE SET value = excluded.value", (key, value))


def update_latest(db, now):
    """Read the last value of each statistic since the previous update."""
    until = get_meta(db, 'latest_until')
    start = HISTORY_START if until is None else until - OVERLAP_SECONDS
    measurements = ','.join(f'"{name}"' for name in MEASUREMENTS)

    while start < now:
        end = min(start + WINDOW_SECONDS, now)
        where = f"time > {start * NS}"
        if end < now:
            where += f" AND time <= {end * NS}"
        # (The last piece has no end, so points from this second are read too)
        result = influx.query(
            f"SELECT last(value) FROM {measurements} WHERE {where} GROUP BY anonymous_id",
            epoch='ns')
        rows = [(series['tags']['anonymous_id'],
                 series['name'],
                 str(series['values'][0][1]),
                 series['values'][0][0])
                for series in result['series']]
        # Keep a stored value if it's newer than the one read
        db.executemany("""INSERT INTO latest (anonymous_id, stat, value, time)
                          VALUES (?, ?, ?, ?)
                          ON CONFLICT (anonymous_id, stat) DO UPDATE
                          SET value = excluded.value, time = excluded.time
                          WHERE excluded.time >= latest.time""", rows)
        set_meta(db, 'latest_until', end)
        db.commit()
        start = end


def update_details(db, now):
    """
    Read each install's newest install_details and module_counts points since
    the previous update. The whole point is kept, not the last value of each
    field, so a module type an install no longer uses doesn't linger.
    """
    until = get_meta(db, 'details_until')
    start = DETAILS_START if until is None else until - OVERLAP_SECONDS
    measurements = ','.join(f'"{name}"' for name in DETAILS)

    while start < now:
        end = min(start + WINDOW_SECONDS, now)
        where = f"time > {start * NS}"
        if end < now:
            where += f" AND time <= {end * NS}"
        result = influx.query(
            f"SELECT * FROM {measurements} WHERE {where} GROUP BY anonymous_id ORDER BY time DESC LIMIT 1",
            epoch='ns')
        rows = []
        for series in result['series']:
            point = dict(zip(series['columns'], series['values'][0]))
            point_time = point.pop('time')
            fields = {key: value for key, value in point.items() if value is not None}
            rows.append((series['tags']['anonymous_id'], series['name'],
                         json.dumps(fields, sort_keys=True), point_time))
        db.executemany("""INSERT INTO latest (anonymous_id, stat, value, time)
                          VALUES (?, ?, ?, ?)
                          ON CONFLICT (anonymous_id, stat) DO UPDATE
                          SET value = excluded.value, time = excluded.time
                          WHERE excluded.time >= latest.time""", rows)
        set_meta(db, 'details_until', end)
        db.commit()
        start = end


def update_first_seen(db, now):
    """Record when each install first reported (its oldest Mycodo_revision point)."""
    until = get_meta(db, 'first_until')
    start = HISTORY_START if until is None else until - OVERLAP_SECONDS

    while start < now:
        end = min(start + WINDOW_SECONDS, now)
        where = f"time > {start * NS}"
        if end < now:
            where += f" AND time <= {end * NS}"
        result = influx.query(
            f'SELECT first(value) FROM "Mycodo_revision" WHERE {where} GROUP BY anonymous_id',
            epoch='ns')
        rows = [(series['tags']['anonymous_id'], series['values'][0][0]) for series in result['series']]
        # Keep the oldest
        db.executemany("""INSERT INTO first_seen (anonymous_id, time) VALUES (?, ?)
                          ON CONFLICT (anonymous_id) DO UPDATE
                          SET time = min(first_seen.time, excluded.time)""", rows)
        set_meta(db, 'first_until', end)
        db.commit()
        start = end


def week_start(until):
    """Where to recount weeks from: the week before the one `until` falls in."""
    if until is None:
        return (HISTORY_START // WEEK_SECONDS) * WEEK_SECONDS
    # The week of the previous update was still filling then
    return (until // WEEK_SECONDS) * WEEK_SECONDS - WEEK_SECONDS


def update_weekly(db, now):
    """Count the installs reporting each week, from the week before the previous update."""
    start = week_start(get_meta(db, 'weekly_until'))

    while start <= now:
        end = start + WEEKS_PER_QUERY * WEEK_SECONDS
        where = f"time >= {start * NS} AND time < {end * NS}"
        result = influx.query(
            f'SELECT DISTINCT("anonymous_id") '
            f'FROM (SELECT value, "anonymous_id" FROM num_relays WHERE {where}) '
            f'WHERE {where} GROUP BY time(7d)')
        installs = {}
        for series in result['series']:
            for week, anonymous_id in series['values']:
                if anonymous_id is not None:  # empty weeks
                    installs[week] = installs.get(week, 0) + 1
        db.executemany("INSERT INTO weekly (week, installs) VALUES (?, ?) "
                       "ON CONFLICT (week) DO UPDATE SET installs = excluded.installs",
                       installs.items())
        db.commit()
        start = end

    set_meta(db, 'weekly_until', now)
    db.commit()


def update_version_weeks(db, now):
    """
    Count the installs reporting each major.minor version per week (an install's
    last report that week), from the week before the previous update.
    """
    start = week_start(get_meta(db, 'version_weeks_until'))

    while start <= now:
        end = start + WEEKS_PER_QUERY * WEEK_SECONDS
        where = f"time >= {start * NS} AND time < {end * NS}"
        result = influx.query(
            f'SELECT last(value) FROM "Mycodo_revision" WHERE {where} '
            f'GROUP BY time(7d), anonymous_id fill(none)')
        counts = {}
        for series in result['series']:
            for week, version in series['values']:
                if version is not None:
                    key = (week, minor_version(version))
                    counts[key] = counts.get(key, 0) + 1
        # These weeks are counted again in full, so replace them
        db.execute("DELETE FROM version_weeks WHERE week >= ? AND week < ?",
                   (iso_week(start), iso_week(end)))
        db.executemany("INSERT INTO version_weeks (week, version, installs) VALUES (?, ?, ?)",
                       [(week, version, n) for (week, version), n in counts.items()])
        db.commit()
        start = end

    set_meta(db, 'version_weeks_until', now)
    db.commit()


def iso_week(seconds):
    """A week start as InfluxDB writes it: '2026-12-03T00:00:00Z'."""
    return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(seconds))


def update():
    """Bring the stored copy up to date. One update at a time."""
    with update_lock:
        now = int(time.time())
        db = connect()
        try:
            update_latest(db, now)
            update_details(db, now)
            update_first_seen(db, now)
            update_weekly(db, now)
            update_version_weeks(db, now)
        finally:
            db.close()


def latest(since_seconds):
    """
    The stored values reported after since_seconds:
    {anonymous_id: {stat: (value, time in ns)}}
    """
    db = connect()
    try:
        values = {}
        for anonymous_id, stat, value, time_ns in db.execute(
                "SELECT anonymous_id, stat, value, time FROM latest WHERE time > ? "
                "ORDER BY anonymous_id",  # the order InfluxDB returned them in
                (since_seconds * NS,)):
            values.setdefault(anonymous_id, {})[stat] = (value, time_ns)
        return values
    finally:
        db.close()


def weekly():
    """Installs per week, oldest first: {'2026-12-03T00:00:00Z': 268, ...}"""
    db = connect()
    try:
        return dict(db.execute("SELECT week, installs FROM weekly ORDER BY week"))
    finally:
        db.close()


def first_seen():
    """When each install first reported, in seconds: {anonymous_id: seconds}"""
    db = connect()
    try:
        return {anonymous_id: time_ns // NS
                for anonymous_id, time_ns in db.execute("SELECT anonymous_id, time FROM first_seen")}
    finally:
        db.close()


def version_weeks():
    """Installs per week and major.minor version, oldest first: [(week, version, installs), ...]"""
    db = connect()
    try:
        return db.execute("SELECT week, version, installs FROM version_weeks ORDER BY week").fetchall()
    finally:
        db.close()


if __name__ == '__main__':
    timer = timeit.default_timer()
    update()
    print(f"Updated {STORE_PATH} in {timeit.default_timer() - timer:.1f} s: "
          f"{len(latest(0))} installs, {len(weekly())} weeks")
