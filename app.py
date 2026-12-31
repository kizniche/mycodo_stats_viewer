# -*- coding: utf-8 -*-
"""Mycodo statistics viewer: overview, installs and install pages."""
import json
import logging
import math
import os
import re
import time
from collections import Counter

from flask import Flask
from flask import abort
from flask import redirect
from flask import render_template
from flask import request
from flask import url_for

import influx
import store
from display import MODULE_KINDS
from display import architecture_name
from display import country_name
from display import is_release
from display import major_version
from display import minor_version
from display import module_name
from display import newest_minor_versions
from display import os_name
from display import os_release_name
from display import pi_model
from display import python_minor
from display import version_key

app = Flask(__name__)

gunicorn_logger = logging.getLogger('gunicorn.error')
app.logger.handlers = gunicorn_logger.handlers
app.logger.setLevel(gunicorn_logger.level)

# Names for your own installs, shown instead of their anonymous IDs.
# A JSON object of {"anonymous_id": "name"}, kept out of the repository.
OWN_IDS_FILE = os.environ.get('OWN_IDS_FILE', '/config/own_ids.json')

# Timeframes the pages offer, in days (0 is all time)
TIMEFRAMES = {1: '24 h', 7: '7 d', 30: '30 d', 365: '1 y', 0: 'All'}
DEFAULT_DAYS = 30

# Anonymous IDs are letters and digits; allow - and _ for older formats
ID_PATTERN = re.compile(r'^[A-Za-z0-9_-]{1,64}$')

PER_PAGE = 50

# Configured items per install: (key, stored total, stored active or None)
ITEMS = [
    ('inputs', 'num_sensors', 'num_sensors_active'),
    ('outputs', 'num_relays', None),
    ('functions', 'num_functions', 'num_functions_active'),
    ('actions', 'num_actions', None),
    ('triggers', 'num_triggers', 'num_triggers_active'),
    ('conditionals', 'num_conditionals', 'num_conditionals_active'),
    ('pids', 'num_pids', 'num_pids_active'),
    ('methods', 'num_methods', None),
]

# The versions with a page of their own, and what each sends of ITEMS. (Mycodo 8
# includes older ones; they send the same.)
MAJORS = {
    8: [key for key, _, _ in ITEMS],
    9: ['outputs'],
}

# Both versions report once a day. A computer runs both when each of them
# reported this shortly before its last report.
RUNS_BOTH = 3 * 86400

# The statistic each part of a report comes from, to tell what wasn't sent
SOURCES = {
    'os': 'os_version', 'model': 'RPi_revision', 'memory': 'RPi_revision', 'country': 'country',
    'country_name': 'country', 'uptime': 'uptime', 'ram': 'ram_use_mb',
    **{key: 'install_details' for key in ('details', 'arch', 'python', 'os_release', 'docker', 'modules')},
    **{key: total for key, total, _ in ITEMS},
    **{key + '_active': active for key, _, active in ITEMS if active},
}

# What a computer did between Mycodo 8 and 9: (key, name, explanation)
CHANGES = [
    ('moved', 'Moved from 8 to 9', 'Mycodo 8 reported before, and only 9 does now'),
    ('both', 'Run both', 'Both reported within 3 days of each other, also one that only just moved'),
    ('new', 'Started with 9', 'Mycodo 8 never reported'),
    ('back', 'Went back to 8', 'Mycodo 9 reported before, and only 8 does now'),
]
# The installs table's filter on that: (key, name)
RUNS = [('8', 'Runs Mycodo 8'), ('9', 'Runs Mycodo 9')] + [(key, name) for key, name, _ in CHANGES]

# Installs table columns: (key, heading, explanation, numeric)
COLUMNS = [
    ('name', 'Install', 'Anonymous ID, or your name for your own installs', False),
    ('last', 'Last report', 'Most recent daily report', False),
    ('first', 'First report', 'Oldest report on record', False),
    ('version', 'Version', 'Mycodo version', False),
    ('os', 'OS', 'Operating system release', False),
    ('model', 'Hardware', 'Raspberry Pi model and memory', False),
    ('country', 'Country', "From the install's address", False),
    ('uptime', 'Uptime (d)', 'Days since the Mycodo daemon started', True),
    ('inputs', 'Inputs', 'Inputs configured (active in brackets)', True),
    ('outputs', 'Outputs', 'Outputs configured', True),
    ('functions', 'Functions', 'Functions configured (active in brackets)', True),
    ('actions', 'Actions', 'Actions configured', True),
    ('triggers', 'Triggers', 'Triggers configured (active in brackets)', True),
    ('conditionals', 'Cond.', 'Conditionals configured (active in brackets)', True),
    ('pids', 'PIDs', 'PIDs configured (active in brackets)', True),
    ('methods', 'Methods', 'Methods configured', True),
    ('ram', 'RAM (MB)', 'Memory used by the Mycodo daemon', True),
]
SORTS = [column[0] for column in COLUMNS]


def load_own_ids():
    try:
        with open(OWN_IDS_FILE) as own_ids_file:
            return json.load(own_ids_file)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        app.logger.exception(f"Could not read {OWN_IDS_FILE}")
        return {}


OWN_IDS = load_own_ids()


def refresh():
    """
    Update the stored copy. If InfluxDB can't be reached, the pages still show
    the stored data, with this message.
    """
    try:
        store.update()
    except influx.QueryError as err:
        app.logger.error(f"Could not update the stored copy: {err}")
        return 'Could not read new statistics from InfluxDB, so this shows the data stored before. ' + str(err)
    return None


def get_days():
    try:
        days = int(request.args.get('days', DEFAULT_DAYS))
    except ValueError:
        return DEFAULT_DAYS
    return days if days in TIMEFRAMES else DEFAULT_DAYS


def get_page(pages):
    try:
        return min(max(1, int(request.args.get('page', 1))), pages)
    except ValueError:
        return 1


def to_number(value, cast=int):
    try:
        return cast(float(value))
    except (TypeError, ValueError, OverflowError):
        return None


def load_point(stored):
    """The fields of a stored install_details or module_counts point, or None."""
    if not stored:
        return None
    try:
        return json.loads(stored[0])
    except ValueError:
        return None


def report_fields(stats):
    """The last report of one version of Mycodo, as the pages show it."""
    value = {stat: stored[0] for stat, stored in stats.items()}
    model, memory = pi_model(value.get('RPi_revision'))

    # Sent from Mycodo 8.20, all in one write with the other statistics, so
    # each report's points share a time. Older points are from an earlier
    # report: details from before a downgrade, or module counts from before
    # the last module was deleted (an install with none sends no counts).
    report_time = stats['Mycodo_revision'][1]
    details = load_point(stats.get('install_details'))
    if details is not None and stats['install_details'][1] < report_time:
        details = None
    modules = None
    if details is not None:
        modules = load_point(stats.get('module_counts'))
        if modules is None or stats['module_counts'][1] < report_time:
            modules = {}

    fields = {
        'last': report_time // store.NS,
        'version': value['Mycodo_revision'],
        'os': os_name(value.get('os_version')),
        'model': model,
        'memory': memory,
        'country': value.get('country') or 'None',
        'country_name': country_name(value.get('country')),
        'uptime': to_number(value.get('uptime'), float),
        'ram': to_number(value.get('ram_use_mb')),
        'details': details is not None,
        'arch': architecture_name(details.get('architecture'), details.get('python_bits')) if details else None,
        'python': details.get('python_version') if details else None,
        'os_release': os_release_name(details.get('os_release')) if details else None,
        'docker': bool(details.get('docker')) if details else None,
        'modules': modules,
    }
    for key, total, active in ITEMS:
        fields[key] = to_number(value.get(total))
        if active:
            fields[key + '_active'] = to_number(value.get(active))
    return fields


def runs_and_change(reports):
    """
    From the last report of each version on a computer, {major: (version, seconds)}:
    the versions that run there, and the key in CHANGES, or None if it's only had 8.
    """
    newest = max(seconds for _, seconds in reports.values())
    runs = sorted(major for major, (_, seconds) in reports.items() if newest - seconds <= RUNS_BOTH)
    if 9 not in reports:
        return runs, None
    if 8 not in reports:
        return runs, 'new'
    if len(runs) > 1:
        return runs, 'both'
    return runs, 'moved' if runs == [9] else 'back'


def install_rows(days, only=None):
    """
    One row per computer that reported in the timeframe, from the stored copy.
    With `only` a major version, one per install of that version.

    Where Mycodo 8 and 9 both run, a row has what 9 sends from 9, and the rest from 8.
    One that runs beside one that reported in the timeframe counts too, though its
    own last report may be from a little before it.
    """
    since = int(time.time()) - days * 86400 if days else 0
    latest = store.latest(since - RUNS_BOTH if days else 0)
    first = store.first_seen()
    rows = []
    for install_id, majors in latest.items():
        majors = {major: stats for major, stats in majors.items() if 'Mycodo_revision' in stats}
        last = {major: (stats['Mycodo_revision'][0], stats['Mycodo_revision'][1] // store.NS)
                for major, stats in majors.items()}
        if not last or max(seconds for _, seconds in last.values()) <= since:
            continue
        runs, change = runs_and_change(last)
        shown = [major for major in sorted(majors) if last[major][1] > since or major in runs]
        if only and only not in shown:
            continue
        reports = {major: report_fields(majors[major]) for major in shown}
        if only:
            row = dict(reports[only])
            row['first'] = first.get(install_id, {}).get(only)
        else:
            row = {}
            for major in runs:
                row.update({key: value for key, value in reports[major].items()
                            if key not in row or SOURCES.get(key, 'Mycodo_revision') in majors[major]})
            row['last'] = max(seconds for _, seconds in last.values())
            if row['country'] == 'None' and 8 in majors:
                # Mycodo 9 doesn't send one, so a computer that moved keeps what 8 said last
                row['country'] = majors[8].get('country', ('None',))[0] or 'None'
                row['country_name'] = country_name(row['country'])
            row['first'] = min(first.get(install_id, {}).values(), default=None)
        row.update({
            'id': install_id,
            'name': OWN_IDS.get(install_id),
            'runs': runs,
            'change': change,
            # Newest first: {9: '9.0.0', 8: '8.20.4'}
            'versions': {major: last[major][0] for major in reversed(runs)},
        })
        rows.append(row)
    return rows


def latest_release(rows):
    """The newest released version of each major version, among those the installs run."""
    releases = {}
    for row in rows:
        for major, version in row['versions'].items():
            if is_release(version):
                releases[major] = max(releases.get(major, version), version, key=version_key)
    return dict(sorted(releases.items()))


def top(counter, count):
    """The most common `count` entries, plus 'Other' for the rest."""
    pairs = counter.most_common()
    result = pairs[:count]
    rest = sum(n for _, n in pairs[count:])
    if rest:
        result.append(('Other', rest))
    return result


def version_bands(rows, bands=8):
    """
    Installs per week for the newest `bands` major.minor versions, by release
    order, with 'Older' for the rest: {'weeks': [...], 'series': [[name, [n, ...]], ...]}
    """
    weeks = sorted({week for week, _, _ in rows})
    newest = newest_minor_versions([version for _, version, _ in rows], bands)
    index = {week: i for i, week in enumerate(weeks)}
    series = {name: [0] * len(weeks) for name in ['Older'] + newest}
    for week, version, installs in rows:
        series[version if version in newest else 'Older'][index[week]] += installs
    if not any(series['Older']):
        del series['Older']
    return {'weeks': [week[:10] for week in weeks], 'series': list(series.items())}


def recent_rows(rows, days, only=None):
    """Those of the last 30 days, which tell what's the latest release."""
    return rows if 0 < days <= 30 else install_rows(30, only)


def feature_shares(rows, keys):
    """For each kind of item: how many installs have one, and how many they have."""
    features = []
    for key, _, active in ITEMS:
        if key not in keys:
            continue
        used = sorted(r[key] for r in rows if r[key])
        features.append({
            'name': 'PIDs' if key == 'pids' else key.capitalize(),
            'installs': len(used),
            'share': round(100 * len(used) / len(rows), 1) if rows else 0,
            'median': used[len(used) // 2] if used else 0,
            'active': sum(1 for r in rows if r.get(key + '_active')) if active else None,
        })
    features.sort(key=lambda f: -f['share'])
    return features


def reported_details(rows):
    """From Mycodo 8.20: what installs that sent install details and module counts run on, and the modules they use."""
    sent = [r for r in rows if r['details']]
    module_totals = {}
    for r in sent:
        for key, count in r['modules'].items():
            installs_using, in_use = module_totals.get(key, (0, 0))
            module_totals[key] = (installs_using + 1, in_use + (to_number(count) or 0))
    module_types = []
    for key, (installs_using, in_use) in module_totals.items():
        kind, name = module_name(key)
        module_types.append({'kind': kind, 'name': name, 'installs': installs_using, 'in_use': in_use,
                             'share': round(100 * installs_using / len(sent))})
    module_types.sort(key=lambda m: (-m['installs'], -m['in_use'], m['kind'], m['name'].lower()))
    return {
        'installs': len(sent),
        'architectures': top(Counter(r['arch'] for r in sent), 5),
        'pythons': top(Counter(python_minor(r['python']) for r in sent), 5),
        'install_types': Counter('Docker' if r['docker'] else 'Native' for r in sent).most_common(),
    }, module_types


def major_weeks(rows):
    """Installs per week of each major version: {'weeks': [...], 'series': [['Mycodo 8', [n, ...]], ...]}"""
    weeks = sorted({week for week, _, _ in rows})
    index = {week: i for i, week in enumerate(weeks)}
    series = {major: [0] * len(weeks) for major in MAJORS}
    for week, version, installs in rows:
        series[min(major_version(version), max(MAJORS))][index[week]] += installs
    return {'weeks': [week[:10] for week in weeks],
            'series': [[f'Mycodo {major}', counts] for major, counts in series.items()]}


def outputs_spread(rows):
    """How many installs have none, one, ... Outputs"""
    groups = [('None', 0, 0), ('1', 1, 1), ('2 to 4', 2, 4), ('5 to 9', 5, 9), ('10 or more', 10, math.inf)]
    counts = [r['outputs'] for r in rows if r['outputs'] is not None]
    return [(name, sum(1 for n in counts if low <= n <= high)) for name, low, high in groups]


def count_new(rows, days):
    since = int(time.time()) - days * 86400
    return sum(1 for r in rows if r['first'] and r['first'] > since) if days else None


@app.route('/')
def overview():
    notice = refresh()
    days = get_days()
    rows = install_rows(days)
    weeks = list(store.weekly().items())
    version_weeks = store.version_weeks()
    countries = Counter(r['country'] for r in rows)
    changes = Counter(r['change'] for r in rows)

    summary = {
        'installs': len(rows),
        'last_week': weeks[-2] if len(weeks) > 1 else None,  # the newest week is still filling
        'year_ago': weeks[-54] if len(weeks) > 53 else None,
        'on_9': sum(1 for r in rows if 9 in r['runs']),
        'both': changes['both'],
        'releases': latest_release(recent_rows(rows, days)),
        'new': count_new(rows, days),
        'countries': len([c for c in countries if c != 'None']),
        'unknown_country': countries.get('None', 0),
    }
    chart_data = {
        'installs': len(rows),
        'weekly': [[week[:10], n] for week, n in weeks],
        'version_weeks': version_bands(version_weeks),
        'major_weeks': major_weeks(version_weeks),
        'versions': top(Counter(version for r in rows for version in r['versions'].values()), 9),
        'os': top(Counter(r['os'] for r in rows), 7),
        'models': top(Counter(r['model'] for r in rows), 9),
        'countries': [[code, country_name(code), n] for code, n in countries.most_common() if code != 'None'],
    }
    return render_template('overview.html', page='overview', days=days, summary=summary, notice=notice,
                           changes=[(key, name, explanation, changes[key]) for key, name, explanation in CHANGES],
                           countries=[(country_name(c), n) for c, n in countries.most_common()],
                           chart_data=chart_data)


@app.route('/mycodo/<int:major>')
def version_page(major):
    """What only one version of Mycodo sends, or sends in its own way."""
    if major not in MAJORS:
        abort(404)
    notice = refresh()
    days = get_days()
    rows = install_rows(days, major)
    recent = [r['version'] for r in recent_rows(rows, days, major)]
    released = [version for version in recent if is_release(version)]
    recent_minors = newest_minor_versions(released, 3)
    on_recent = sum(1 for r in rows if recent_minors and
                    version_key(minor_version(r['version'])) >= version_key(recent_minors[0]))
    details, module_types = reported_details(rows)
    outputs = sorted(r['outputs'] for r in rows if r['outputs'])
    summary = {
        'installs': len(rows),
        'both': sum(1 for r in rows if r['change'] == 'both'),
        'latest_version': max(released, key=version_key) if released else None,
        'recent_minor': recent_minors[0] if recent_minors else None,
        'on_recent': on_recent,
        'new': count_new(rows, days),
        'with_outputs': len(outputs),
        'median_outputs': outputs[len(outputs) // 2] if outputs else 0,
    }
    chart_data = {
        'installs': len(rows),
        'version_weeks': version_bands([row for row in store.version_weeks()
                                        if min(major_version(row[1]), max(MAJORS)) == major]),
        'versions': top(Counter(r['version'] for r in rows), 9),
        'os': top(Counter(r['os'] for r in rows), 7),
        'models': top(Counter(r['model'] for r in rows), 9),
        'features': feature_shares(rows, MAJORS[major]),
        'outputs': outputs_spread(rows),
        'details': details,
    }
    return render_template('version.html', page=f'mycodo{major}', days=days, major=major, summary=summary,
                           notice=notice, details=details, module_types=module_types,
                           module_kinds=list(MODULE_KINDS.values()), chart_data=chart_data)


@app.route('/installs')
def installs():
    notice = refresh()
    days = get_days()
    all_rows = install_rows(days)

    query = request.args.get('q', '').strip()
    version = request.args.get('version', '')
    country = request.args.get('country', '')
    model = request.args.get('model', '')
    runs = request.args.get('runs', '')
    rows = [r for r in all_rows
            if (not version or version in r['versions'].values())
            and (not runs or runs == r['change'] or runs in [str(major) for major in r['runs']])
            and (not country or r['country'] == country)
            and (not model or r['model'] == model)
            and (not query or query.lower() in ' '.join(str(x) for x in (
                r['id'], r['name'] or '', *r['versions'].values(), r['country_name'], r['model'], r['os'])).lower())]

    sort = request.args.get('sort', 'last')
    if sort not in SORTS:
        sort = 'last'
    descending = request.args.get('dir', 'desc' if sort == 'last' else 'asc') == 'desc'

    def sort_value(row):
        if sort == 'name':
            return (row['name'] or row['id']).lower()
        if sort == 'version':
            return version_key(row['version'])
        if sort == 'country':
            return row['country_name'].lower()
        value = row[sort]
        return value.lower() if isinstance(value, str) else value

    # Rows without a value always go last
    with_value = sorted((r for r in rows if sort_value(r) is not None), key=sort_value, reverse=descending)
    rows = with_value + [r for r in rows if sort_value(r) is None]

    pages = max(1, math.ceil(len(rows) / PER_PAGE))
    page_number = get_page(pages)
    options = {
        'version': sorted({v for r in all_rows for v in r['versions'].values()}, key=version_key, reverse=True),
        'runs': RUNS,
        'country': sorted({(r['country'], r['country_name']) for r in all_rows}, key=lambda c: c[1]),
        'model': sorted({r['model'] for r in all_rows}),
    }
    return render_template('installs.html', page='installs', days=days, columns=COLUMNS, notice=notice,
                           rows=rows[(page_number - 1) * PER_PAGE:page_number * PER_PAGE], total=len(rows),
                           page_number=page_number, pages=pages, sort=sort, descending=descending,
                           filters={'q': query, 'version': version, 'country': country, 'model': model, 'runs': runs},
                           options=options,
                           releases=latest_release(all_rows))


@app.route('/favicon.ico')
def favicon():
    """For browsers and tools that ask for /favicon.ico without reading the page."""
    return redirect(url_for('static', filename='favicon.png'), code=301)


@app.route('/id/<install_id>')
def old_install_link(install_id):
    """Links from the previous version of the viewer."""
    return redirect(url_for('install', install_id=install_id), code=301)


@app.route('/install/<install_id>')
def install(install_id):
    if not ID_PATTERN.match(install_id):
        abort(404)
    notice = refresh()
    summary = next((r for r in install_rows(0) if r['id'] == install_id), None)
    if summary is None:
        abort(404)

    error = None
    reports = []
    try:
        reports = install_reports(install_id)
    except influx.QueryError as err:
        error = str(err)

    # Mycodo 8 and 9 each have a history of their own, also while both run
    upgrades = []
    previous = {}
    for report in reports:
        current, major = report.get('Mycodo_revision'), report['major']
        if current and current != previous.get(major):
            upgrades.append({'time': report['time'], 'version': current, 'from': previous.get(major),
                             'beside': not previous.get(major) and bool(previous)})
            previous[major] = current
    upgrades.reverse()

    chart_series = []
    for key, total, _ in ITEMS:
        if key in ('actions', 'methods'):
            continue
        for major in sorted({report['major'] for report in reports}):
            points = [[report['time'] * 1000, to_number(report.get(total))] for report in reports
                      if report['major'] == major and to_number(report.get(total)) is not None]
            if major > 8 and not points:
                continue
            name = 'PIDs' if key == 'pids' else key.capitalize()
            chart_series.append([name if major == 8 else f'{name} ({major})', points])

    kind_order = list(MODULE_KINDS.values())
    modules = []
    for key, count in (summary['modules'] or {}).items():
        kind, name = module_name(key)
        modules.append((kind, name, to_number(count)))
    modules.sort(key=lambda m: (kind_order.index(m[0]) if m[0] in kind_order else len(kind_order),
                                -(m[2] or 0), m[1].lower()))

    newest_first = list(reversed(reports))
    pages = max(1, math.ceil(len(newest_first) / PER_PAGE))
    page_number = get_page(pages)
    return render_template('install.html', page='install', days=None, install=summary, notice=notice,
                           upgrades=upgrades, error=error, report_count=len(reports),
                           reports=newest_first[(page_number - 1) * PER_PAGE:page_number * PER_PAGE],
                           page_number=page_number, pages=pages, items=ITEMS, modules=modules,
                           chart_data={'series': chart_series})


def install_reports(install_id):
    """Every report of one install, oldest first: [{'time': seconds, 'major': 8, stat: value, ...}]"""
    result = influx.query(
        f"SELECT value FROM /.*/ WHERE anonymous_id = '{install_id}' GROUP BY anonymous_id, major",
        epoch='s')
    reports = {}
    for series in result['series']:
        major = store.major_of(series)
        for report_time, value in series['values']:
            reports.setdefault((report_time, major), {'time': report_time, 'major': major})[series['name']] = value
    return [reports[key] for key in sorted(reports)]


@app.template_filter('date')
def format_date(seconds):
    return time.strftime('%b %d, %Y', time.localtime(seconds)) if seconds else '–'


@app.template_filter('datetime')
def format_datetime(seconds):
    return time.strftime('%b %d, %H:%M', time.localtime(seconds)) if seconds else '–'


@app.template_filter('number')
def format_number(value):
    if value is None:
        return '–'
    return f'{value:,}' if isinstance(value, int) else f'{value:,.1f}'


@app.context_processor
def page_helpers():
    def link(**changes):
        """The current page's URL with some query arguments changed (None removes one)."""
        args = request.args.to_dict()
        for key, value in changes.items():
            if value is None:
                args.pop(key, None)
            else:
                args[key] = value
        return url_for(request.endpoint, **(request.view_args or {}), **args)
    return {'link': link, 'timeframes': TIMEFRAMES}


if __name__ == '__main__':
    app.run(host='127.0.0.1', port=5000, debug=True)
