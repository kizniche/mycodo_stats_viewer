# -*- coding: utf-8 -*-
"""The stored copy, against a fake InfluxDB that answers the queries store.py makes."""
import json
import re
import sqlite3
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
    # Mycodo 9 beside Mycodo 8 on install b's computer, with the same ID
    ('Mycodo_revision', 'bbbbbbbbbb', '9'): [(NOW - 2 * 86400, '9.0.0.dev0'), (NOW - 7200, '9.0.0.dev0')],
    ('num_relays', 'bbbbbbbbbb', '9'): [(NOW - 2 * 86400, '0'), (NOW - 7200, '1')],
}


def tags(key):
    """InfluxDB gives a tag that a series doesn't have as an empty text."""
    return {'anonymous_id': key[1], 'major': key[2] if len(key) > 2 else ''}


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
            for key, points in DETAIL_POINTS.items():
                name = key[0]
                inside = [(t, fields) for t, fields in points if in_window(query, t)]
                if f'"{name}"' in query and inside:
                    # Like InfluxDB: a column for every field of the measurement, None where a point has none
                    keys = sorted({field for (n, _), ps in DETAIL_POINTS.items() if n == name for _, f in ps for field in f})
                    t, fields = inside[-1]
                    series.append({'name': name, 'tags': tags(key), 'columns': ['time'] + keys,
                                   'values': [[t * scale] + [fields.get(field) for field in keys]]})
        elif 'DISTINCT' in query:  # installs per week (weekly)
            weeks = {}
            for (name, install, *_), points in POINTS.items():
                if name == 'num_relays':
                    for t, _ in points:
                        if in_window(query, t):
                            weeks.setdefault(week(t), set()).add(install)
            values = [[w, i] for w in sorted(weeks) for i in sorted(weeks[w])]
            if values:
                series.append({'name': 'num_relays', 'columns': ['time', 'distinct'], 'values': values})
        elif 'GROUP BY time(7d), anonymous_id, major' in query:  # versions per week
            for key, points in POINTS.items():
                name = key[0]
                if name == 'Mycodo_revision':
                    last = {}
                    for t, v in points:
                        if in_window(query, t):
                            last[week(t)] = v
                    if last:
                        series.append({'name': name, 'tags': tags(key),
                                       'values': [[w, last[w]] for w in sorted(last)]})
        else:  # last() or first() per install
            assert query.endswith('GROUP BY anonymous_id, major')
            first = 'first(value)' in query
            for key, points in POINTS.items():
                name = key[0]
                if f'"{name}"' not in query:
                    continue
                inside = [(t, v) for t, v in points if in_window(query, t)]
                if inside:
                    t, v = inside[0] if first else inside[-1]
                    series.append({'name': name, 'tags': tags(key), 'values': [[t * scale, v]]})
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
    assert latest['aaaaaaaaaa'][8]['Mycodo_revision'][0] == '8.19.0'
    assert latest['bbbbbbbbbb'][8]['Mycodo_revision'][0] == '8.16.2'
    assert latest['bbbbbbbbbb'][8]['num_sensors'][0] == '2'

    first = store.first_seen()
    assert first['bbbbbbbbbb'] == {8: 1600000000, 9: NOW - 2 * 86400}
    assert first['aaaaaaaaaa'] == {8: NOW - 10 * 86400}

    weekly = store.weekly()
    assert weekly[week(NOW - 86400)] >= 1
    assert sum(weekly.values()) >= 3

    versions = {(w, v): n for w, v, n in store.version_weeks()}
    assert versions[(week(1600000000), '8.8')] == 1
    assert versions[(week(NOW - 3 * 86400), '8.19')] == 1


def test_timeframe_filters_by_last_report(fake):
    store.update()

    def with_values(days):
        return {install for install, majors in store.latest(NOW - days * 86400).items()
                if any(set(stats) - {'Mycodo_revision', 'country'} for stats in majors.values())}
    assert with_values(2) == {'bbbbbbbbbb'}   # only b reported in the last 2 days
    assert with_values(7) == {'aaaaaaaaaa', 'bbbbbbbbbb'}
    # The last version of each is there however old it is
    assert store.latest(NOW)['aaaaaaaaaa'][8]['Mycodo_revision'] == store.latest(0)['aaaaaaaaaa'][8]['Mycodo_revision']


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
        assert store.latest(0)['cccccccccc'][8]['Mycodo_revision'][0] == '8.19.0'
        assert 'cccccccccc' in store.first_seen()
    finally:
        del POINTS[('Mycodo_revision', 'cccccccccc')]


def test_details_keep_the_newest_point(fake):
    store.update()
    latest = store.latest(0)['aaaaaaaaaa'][8]
    assert json.loads(latest['install_details'][0]) == {
        'architecture': 'aarch64', 'docker': 0, 'os_release': 'debian 12', 'python_bits': 64, 'python_version': '3.11.2'}
    # The output it stopped using is gone, not kept from the older point
    assert json.loads(latest['module_counts'][0]) == {'input:DHT22': 3}
    assert latest['module_counts'][1] == (NOW - 3 * 86400) * NS
    assert 'install_details' not in store.latest(0)['bbbbbbbbbb'][8]


def test_8_and_9_on_one_computer_are_kept_apart(fake):
    store.update()
    latest = store.latest(0)['bbbbbbbbbb']
    assert latest[8]['num_relays'][0] == '3' and latest[9]['num_relays'][0] == '1'
    assert {major: stats['Mycodo_revision'] for major, stats in latest.items()} == {
        8: ('8.16.2', (NOW - 86400) * NS), 9: ('9.0.0.dev0', (NOW - 7200) * NS)}
    # It's one computer in a week, with two installs
    versions = {(w, v): n for w, v, n in store.version_weeks()}
    assert versions[(week(NOW - 7200), '9.0')] == 1
    fake.queries.clear()
    store.update()
    assert store.latest(0)['bbbbbbbbbb'] == latest


def test_a_stored_copy_from_before_mycodo_9_is_kept(fake):
    old = sqlite3.connect(store.STORE_PATH)
    old.execute("""CREATE TABLE latest (anonymous_id TEXT, stat TEXT, value TEXT, time INTEGER,
                                        PRIMARY KEY (anonymous_id, stat))""")
    old.execute("CREATE TABLE first_seen (anonymous_id TEXT PRIMARY KEY, time INTEGER)")
    old.execute("INSERT INTO latest VALUES ('oldoldoldo', 'Mycodo_revision', '7.10.0', ?)", (1500000000 * NS,))
    old.execute("INSERT INTO first_seen VALUES ('oldoldoldo', ?)", (1400000000 * NS,))
    old.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value INTEGER)")
    # The history isn't read again
    old.executemany("INSERT INTO meta VALUES (?, ?)", [(f'{name}_until', NOW - 4 * 86400) for name in (
        'latest', 'details', 'first', 'weekly', 'version_weeks')])
    old.commit()
    old.close()
    store.update()
    assert len(fake.queries) == 5
    assert store.latest(0)['oldoldoldo'] == {8: {'Mycodo_revision': ('7.10.0', 1500000000 * NS)}}
    assert store.first_seen()['oldoldoldo'] == {8: 1400000000}
    assert store.latest(0)['bbbbbbbbbb'][9]['Mycodo_revision'][0] == '9.0.0.dev0'
    db = store.connect()
    assert not [name for name, in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'") if 'before' in name]
    db.close()


@pytest.mark.parametrize('tag,major', [
    ('9', 9), ('10', 10), ('', 8), (None, 8), ('7', 8), ('0', 8), ('²', 8), ('٩', 8), ('-9', 8), ('9.1', 8), ('999', 8),
    ('99999999999999999999', 8)])
def test_a_tag_that_isnt_a_major_version_is_taken_as_none(tag, major):
    assert store.major_of({'tags': {'anonymous_id': 'a', 'major': tag}}) == major
