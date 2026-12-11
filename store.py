# -*- coding: utf-8 -*-
"""
A stored copy of what the main page shows, so a page doesn't read the whole
history from InfluxDB each time:

- latest: the latest value of each statistic for each install
- weekly: how many installs reported in each week

It's updated when a page is opened, from only the data that arrived since
the last update. The first update reads the whole history, in pieces so
InfluxDB's memory use stays low. To do the first update ahead of time:

    docker compose exec viewer python store.py
"""
import os
import sqlite3
import threading
import time
import timeit

import influx
from config import STATS

STORE_PATH = os.environ.get('STORE_PATH', '/data/viewer.db')

# The measurements to store: the statistics shown, plus 'id', which the
# page can sort by
MEASUREMENTS = [stat for stat, _, _ in STATS] + ['id']

NS = 1_000_000_000

# Statistics were first sent in 2016
HISTORY_START = int(os.environ.get('HISTORY_START', '1451606400'))  # 2016-01-01 UTC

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


def update_weekly(db, now):
    """Count the installs reporting each week, from the week before the previous update."""
    until = get_meta(db, 'weekly_until')
    if until is None:
        start = (HISTORY_START // WEEK_SECONDS) * WEEK_SECONDS
    else:
        # The week of the previous update was still filling then
        start = (until // WEEK_SECONDS) * WEEK_SECONDS - WEEK_SECONDS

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


def update():
    """Bring the stored copy up to date. One update at a time."""
    with update_lock:
        now = int(time.time())
        db = connect()
        try:
            update_latest(db, now)
            update_weekly(db, now)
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


if __name__ == '__main__':
    timer = timeit.default_timer()
    update()
    print(f"Updated {STORE_PATH} in {timeit.default_timer() - timer:.1f} s: "
          f"{len(latest(0))} installs, {len(weekly())} weeks")
