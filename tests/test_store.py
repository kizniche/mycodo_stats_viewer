# -*- coding: utf-8 -*-
"""The stored copy, against a fake InfluxDB that answers the queries store.py makes."""
import json
import re
import time

import pytest

import influx
import store

NS = store.NS
NOW = int(time.time())
WEEK = store.WEEK_SECONDS
THIS_WEEK = (NOW // WEEK) * WEEK


def week(seconds):
    return store.iso_week((seconds // WEEK) * WEEK)


# Two installs: one upgraded last week, one reporting since long ago
POINTS = {
    # (measurement, anonymous_id): [(seconds, value), ...]
    ('Mycodo_revision', 'aaaaaaaaaa'): [(NOW - 10 * 86400, '8.18.0'), (NOW - 3 * 86400, '8.19.0')],
    ('Mycodo_revision', 'bbbbbbbbbb'): [(1600000000, '8.8.8'), (NOW - 86400, '8.16.2')],
    ('num_sensors', 'aaaaaaaaaa'): [(NOW - 3 * 86400, '4')],
    ('num_sensors', 'bbbbbbbbbb'): [(NOW - 86400, '2')],
    ('num_relays', 'aaaaaaaaaa'): [(NOW - 10 * 86400, '1'), (NOW - 3 * 86400, '1')],
    ('num_relays', 'bbbbbbbbbb'): [(1600000000, '0'), (NOW - 86400, '3')],
}


# install_details and module_counts (Mycodo 8.20): several fields per point.
# Install a moved to 64-bit and stopped using its output.
DETAIL_POINTS = {
    ('install_details', 'aaaaaaaaaa'): [
        (NOW - 10 * 86400, {'architecture': 'armv7l', 'docker': 0, 'os_release': 'raspbian 11', 'python_version': '3.9.2'}),
        (NOW - 3 * 86400, {'architecture': 'aarch64', 'docker': 0, 'os_release': 'debian 12', 'python_bits': 64,
                           'python_version': '3.11.2'})],
    ('module_counts', 'aaaaaaaaaa'): [
        (NOW - 10 * 86400, {'input:DHT22': 2, 'output:wired': 1}),
        (NOW - 3 * 86400, {'input:DHT22': 3})],
}


def in_window(query, seconds):
    lower = re.search(r'time (>=?) (\d+)', query)
    upper = re.search(r'time (<=?) (\d+)', query)
    t = seconds * NS
    ok = True
    if lower:
        ok &= t >= int(lower.group(2)) if lower.group(1) == '>=' else t > int(lower.group(2))
    if upper:
        ok &= t <= int(upper.group(2)) if upper.group(1) == '<=' else t < int(upper.group(2))
    return ok


class FakeInflux:
    """Answers store.py's four kinds of queries from POINTS."""

    def __init__(self):
        self.queries = []

    def __call__(self, query, epoch=None):
        self.queries.append(query)
        scale = NS if epoch == 'ns' else 1
        series = []
        if 'ORDER BY time DESC LIMIT 1' in query:  # newest install_details and module_counts
            for (name, install), points in DETAIL_POINTS.items():
                inside = [(t, fields) for t, fields in points if in_window(query, t)]
                if f'"{name}"' in query and inside:
                    # Like InfluxDB: a column for every field of the measurement, None where a point has none
                    keys = sorted({key for (n, _), ps in DETAIL_POINTS.items() if n == name for _, f in ps for key in f})
                    t, fields = inside[-1]
                    series.append({'name': name, 'tags': {'anonymous_id': install}, 'columns': ['time'] + keys,
                                   'values': [[t * scale] + [fields.get(key) for key in keys]]})
        elif 'DISTINCT' in query:  # installs per week (weekly)
            weeks = {}
            for (name, install), points in POINTS.items():
                if name == 'num_relays':
                    for t, _ in points:
                        if in_window(query, t):
                            weeks.setdefault(week(t), set()).add(install)
            values = [[w, i] for w in sorted(weeks) for i in sorted(weeks[w])]
            if values:
                series.append({'name': 'num_relays', 'columns': ['time', 'distinct'], 'values': values})
        elif 'GROUP BY time(7d), anonymous_id' in query:  # versions per week
            for (name, install), points in POINTS.items():
                if name == 'Mycodo_revision':
                    last = {}
                    for t, v in points:
                        if in_window(query, t):
                            last[week(t)] = v
                    if last:
                        series.append({'name': name, 'tags': {'anonymous_id': install},
                                       'values': [[w, last[w]] for w in sorted(last)]})
        else:  # last() or first() per install
            first = 'first(value)' in query
            for (name, install), points in POINTS.items():
                if f'"{name}"' not in query:
                    continue
                inside = [(t, v) for t, v in points if in_window(query, t)]
                if inside:
                    t, v = inside[0] if first else inside[-1]
                    series.append({'name': name, 'tags': {'anonymous_id': install}, 'values': [[t * scale, v]]})
        return {'series': series}


@pytest.fixture
def fake(tmp_path, monkeypatch):
    monkeypatch.setattr(store, 'STORE_PATH', str(tmp_path / 'viewer.db'))
    monkeypatch.setattr(store, 'HISTORY_START', 1577836800)  # 2020-01-01, to keep the test quick
    monkeypatch.setattr(store, 'DETAILS_START', NOW - 60 * 86400)
    fake = FakeInflux()
    monkeypatch.setattr(influx, 'query', fake)
    return fake


def test_first_update_fills_everything(fake):
    store.update()

    latest = store.latest(0)
    assert latest['aaaaaaaaaa']['Mycodo_revision'][0] == '8.19.0'
    assert latest['bbbbbbbbbb']['Mycodo_revision'][0] == '8.16.2'
    assert latest['bbbbbbbbbb']['num_sensors'][0] == '2'

    first = store.first_seen()
    assert first['bbbbbbbbbb'] == 1600000000
    assert first['aaaaaaaaaa'] == NOW - 10 * 86400

    weekly = store.weekly()
    assert weekly[week(NOW - 86400)] >= 1
    assert sum(weekly.values()) >= 3

    versions = {(w, v): n for w, v, n in store.version_weeks()}
    assert versions[(week(1600000000), '8.8')] == 1
    assert versions[(week(NOW - 3 * 86400), '8.19')] == 1


def test_timeframe_filters_by_last_report(fake):
    store.update()
    assert set(store.latest(NOW - 2 * 86400)) == {'bbbbbbbbbb'}   # only b reported in the last 2 days
    assert set(store.latest(NOW - 7 * 86400)) == {'aaaaaaaaaa', 'bbbbbbbbbb'}


def test_next_update_reads_only_new_data(fake):
    store.update()
    fake.queries.clear()
    store.update()
    # One piece of the latest values, details and first reports, and the recent weeks only
    assert len(fake.queries) == 5
    starts = [int(m.group(1)) // NS for q in fake.queries for m in [re.search(r'time >=? (\d+)', q)] if m]
    assert all(s > NOW - 3 * WEEK for s in starts)


def test_a_new_report_shows_on_the_next_update(fake):
    store.update()
    POINTS[('Mycodo_revision', 'cccccccccc')] = [(int(time.time()), '8.19.0')]
    try:
        store.update()
        assert store.latest(0)['cccccccccc']['Mycodo_revision'][0] == '8.19.0'
        assert 'cccccccccc' in store.first_seen()
    finally:
        del POINTS[('Mycodo_revision', 'cccccccccc')]


def test_details_keep_the_newest_point(fake):
    store.update()
    latest = store.latest(0)['aaaaaaaaaa']
    assert json.loads(latest['install_details'][0]) == {
        'architecture': 'aarch64', 'docker': 0, 'os_release': 'debian 12', 'python_bits': 64, 'python_version': '3.11.2'}
    # The output it stopped using is gone, not kept from the older point
    assert json.loads(latest['module_counts'][0]) == {'input:DHT22': 3}
    assert latest['module_counts'][1] == (NOW - 3 * 86400) * NS
    assert 'install_details' not in store.latest(0)['bbbbbbbbbb']
