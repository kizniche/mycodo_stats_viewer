# -*- coding: utf-8 -*-
"""Every page renders, with the stored copy and InfluxDB replaced by sample data."""
import json
import time

import pytest

import app as viewer
import store

NOW = int(time.time())
NS = store.NS


def stats(version, last, os_version='12.0', model='c03115', country='US', inputs='3'):
    t = last * NS
    return {'Mycodo_revision': (version, t), 'os_version': (os_version, t), 'RPi_revision': (model, t),
            'country': (country, t), 'num_sensors': (inputs, t), 'num_sensors_active': ('2', t),
            'num_relays': ('1', t), 'num_pids': ('0', t), 'uptime': ('3.5', t), 'ram_use_mb': ('120.4', t)}


def details(last, architecture, docker, os_release, python, modules=None, modules_last=None, python_bits=None):
    """install_details and module_counts (Mycodo 8.20), stored as JSON like store.update_details()."""
    fields = {'architecture': architecture, 'docker': docker, 'os_release': os_release, 'python_version': python}
    if python_bits is not None:  # sent from Mycodo 8.20 on
        fields['python_bits'] = python_bits
    stored = {'install_details': (json.dumps(fields), last * NS)}
    if modules is not None:
        stored['module_counts'] = (json.dumps(modules), (modules_last or last) * NS)
    return stored


LATEST = {
    # Sending the 8.20 statistics, with modules, from a 32-bit OS on a 64-bit kernel
    'aaaaaaaaaa': {8: {**stats('8.19.0', NOW - 3600),
                       **details(NOW - 3600, 'aarch64', 0, 'debian 12', '3.11.2',
                                 {'input:DHT22': 2, 'input:custom': 1, 'output:wired': 3, 'widget:graph': 1},
                                 python_bits=32)}},
    # Sending them from Docker, its modules since deleted (counts only from an older report)
    'bbbbbbbbbb': {8: {**stats('8.17.0', NOW - 5 * 86400, os_version='13.0', model='d04170', country='DE'),
                       **details(NOW - 5 * 86400, 'x86_64', 1, 'debian 13', '3.12.3',
                                 {'input:DHT22': 1}, modules_last=NOW - 6 * 86400, python_bits=64)}},
    # Before 8.20
    'cccccccccc': {8: stats('8.16.2', NOW - 200 * 86400, country='None', inputs='0')},
}


def stats9(version, last, outputs='2', os_version='13.0', model='d04170'):
    """All that Mycodo 9 sends."""
    t = last * NS
    return {'Mycodo_revision': (version, t), 'os_version': (os_version, t), 'RPi_revision': (model, t),
            'num_relays': (outputs, t)}


# One computer for each thing that can become of Mycodo 8 and 9 on it
WITH_9 = {
    'both000000': {8: {**stats('8.20.4', NOW - 7200, country='NL'),
                       **details(NOW - 7200, 'aarch64', 0, 'debian 12', '3.11.2', {'input:DHT22': 2}, python_bits=64)},
                   9: stats9('9.0.0.dev0', NOW - 3600, outputs='0')},
    'moved00000': {8: stats('8.20.4', NOW - 20 * 86400), 9: stats9('9.0.0', NOW - 3600)},
    'new0000000': {9: stats9('9.0.0', NOW - 3600, outputs='7')},
    'back000000': {8: stats('8.19.0', NOW - 3600), 9: stats9('9.0.0.dev0', NOW - 10 * 86400)},
}


def use(monkeypatch, reports):
    """A stored copy with these reports."""
    def latest(since):
        return {install: {major: {stat: stored for stat, stored in sent.items()
                                  if stored[1] > since * NS or stat in ('Mycodo_revision', 'country')}
                          for major, sent in majors.items()} for install, majors in reports.items()}
    monkeypatch.setattr(store, 'latest', latest)


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(store, 'update', lambda: None)
    use(monkeypatch, LATEST)
    monkeypatch.setattr(store, 'first_seen', lambda: {'aaaaaaaaaa': {8: NOW - 400 * 86400}, 'bbbbbbbbbb': {8: NOW - 2 * 86400}})
    monkeypatch.setattr(store, 'weekly', lambda: {store.iso_week(NOW - i * store.WEEK_SECONDS): 300 - i for i in range(60, -1, -1)})
    monkeypatch.setattr(store, 'version_weeks', lambda: [('2026-11-26T00:00:00Z', '8.17', 5), ('2026-12-03T00:00:00Z', '8.19', 2)])

    def query(q, epoch=None):
        return {'series': [
            {'name': 'Mycodo_revision', 'tags': {'anonymous_id': 'aaaaaaaaaa', 'major': ''},
             'values': [[NOW - 86400 * 9, '8.18.0'], [NOW - 86400 * 8, '8.18.0'], [NOW - 3600, '8.19.0']]},
            {'name': 'num_sensors', 'tags': {'anonymous_id': 'aaaaaaaaaa', 'major': ''},
             'values': [[NOW - 86400 * 9, '2'], [NOW - 3600, '3']]},
        ]}
    monkeypatch.setattr(viewer.influx, 'query', query)
    return viewer.app.test_client()


@pytest.mark.parametrize('days,installs', [(1, 1), (7, 2), (30, 2), (365, 3), (0, 3)])
def test_overview_each_timeframe(client, days, installs):
    response = client.get(f'/?days={days}')
    assert response.status_code == 200
    page = response.get_data(as_text=True)
    assert 'Installs reporting' in page
    assert f'<div class="value">{installs}</div>' in page
    assert 'chart-data' in page


def test_overview_bad_timeframe_falls_back(client):
    assert client.get('/?days=abc').status_code == 200
    assert client.get('/?days=12').status_code == 200


def test_overview_shows_decoded_names(client):
    page = client.get('/?days=365').get_data(as_text=True)
    assert 'Debian 13 Trixie' in page
    assert 'Pi 5' in page
    assert 'Germany' in page


def chart_data(page):
    return json.loads(page.split('id="chart-data">')[1].split('</script>')[0])


def test_mycodo_8_page_new_statistics(client):
    page = client.get('/mycodo/8?days=365').get_data(as_text=True)
    assert '2 of 3 installs sent these' in page
    data = chart_data(page)['details']
    assert data['installs'] == 2
    assert dict(data['architectures']) == {'ARM 32-bit, 64-bit kernel': 1, 'x86 64-bit': 1}
    assert dict(data['pythons']) == {'Python 3.11': 1, 'Python 3.12': 1}
    assert dict(data['install_types']) == {'Native': 1, 'Docker': 1}
    # Module types: only install a's current counts; b's are from before it deleted its modules
    table = page.split('id="module-table"')[1].split('</table>')[0]
    assert table.count('<tr data-kind') == 4
    assert '<td>wired</td><td>Output</td><td class="num">1</td><td class="num">50%</td><td class="num">3</td>' in table
    assert 'Custom modules' in table


def test_mycodo_8_page_before_any_new_statistics(client, monkeypatch):
    use(monkeypatch, {'cccccccccc': LATEST['cccccccccc']})
    page = client.get('/mycodo/8?days=0').get_data(as_text=True)
    assert 'No install on Mycodo 8.20 or newer reported' in page
    assert 'module-table' not in page


def test_install_page_new_statistics(client):
    page = client.get('/install/aaaaaaaaaa').get_data(as_text=True)
    for text in ('ARM 32-bit, 64-bit kernel', '3.11.2', 'Debian 12', 'Native', '4 types, 7 in all',
                 '<td>DHT22</td><td>Input</td><td class="num">2</td>'):
        assert text in page, text
    page = client.get('/install/bbbbbbbbbb').get_data(as_text=True)
    assert 'x86 64-bit' in page and 'Docker' in page
    assert 'No modules configured at the last report' in page
    page = client.get('/install/cccccccccc').get_data(as_text=True)
    assert "This install hasn't sent them" in page
    assert 'CPU architecture' not in page


def test_architecture_without_python_bits(monkeypatch):
    # Reports from before Mycodo sent python_bits: only the kernel's architecture
    early = {**stats('8.19.0', NOW - 3600), **details(NOW - 3600, 'aarch64', 0, 'debian 12', '3.11.2', {})}
    use(monkeypatch, {'dddddddddd': {8: early}})
    monkeypatch.setattr(store, 'first_seen', lambda: {})
    assert viewer.install_rows(0)[0]['arch'] == 'ARM 64-bit (aarch64)'


def test_details_from_before_a_downgrade_are_ignored(monkeypatch):
    downgraded = {**stats('8.19.0', NOW - 3600), **details(NOW - 86400, 'aarch64', 0, 'debian 12', '3.11.2', {})}
    use(monkeypatch, {'dddddddddd': {8: downgraded}})
    monkeypatch.setattr(store, 'first_seen', lambda: {})
    row = viewer.install_rows(0)[0]
    assert row['details'] is False and row['modules'] is None


def test_installs_table(client):
    page = client.get('/installs?days=365').get_data(as_text=True)
    assert page.count('href="/install/') == 3
    assert '<span class="pill">latest</span>' in page


def test_installs_filters_and_search(client):
    page = client.get('/installs?days=365&country=DE').get_data(as_text=True)
    assert 'bbbbbbbbbb' in page and 'aaaaaaaaaa' not in page
    page = client.get('/installs?days=365&q=trixie').get_data(as_text=True)
    assert 'bbbbbbbbbb' in page and 'aaaaaaaaaa' not in page


@pytest.mark.parametrize('sort', ['name', 'last', 'first', 'version', 'os', 'model', 'country', 'uptime', 'inputs', 'ram', 'bogus'])
def test_installs_sorting(client, sort):
    for direction in ('asc', 'desc'):
        assert client.get(f'/installs?days=0&sort={sort}&dir={direction}').status_code == 200


def test_installs_version_sort_is_numeric(client):
    page = client.get('/installs?days=0&sort=version&dir=desc').get_data(as_text=True)
    assert page.index('8.19.0') < page.index('8.17.0') < page.index('8.16.2')


def test_install_page(client):
    response = client.get('/install/aaaaaaaaaa')
    assert response.status_code == 200
    page = response.get_data(as_text=True)
    assert 'Upgraded 8.18.0 → <b>8.19.0</b>' in page
    assert '3 reports' in page


def test_old_link_redirects(client):
    response = client.get('/id/aaaaaaaaaa')
    assert response.status_code == 301
    assert response.headers['Location'].endswith('/install/aaaaaaaaaa')


def test_icon(client):
    page = client.get('/?days=30').get_data(as_text=True)
    assert 'favicon.svg' in page and 'apple-touch-icon.png' in page
    for name in ('favicon.svg', 'favicon.png', 'apple-touch-icon.png'):
        assert client.get('/static/' + name).status_code == 200, name
    response = client.get('/favicon.ico')
    assert response.status_code == 301
    assert response.headers['Location'].endswith('/static/favicon.png')


def test_pages_work_when_influxdb_is_down(client, monkeypatch):
    def unreachable(*args, **kwargs):
        raise viewer.influx.QueryError('Could not reach InfluxDB at http://influxdb:8086: ConnectionError')
    monkeypatch.setattr(store, 'update', unreachable)
    monkeypatch.setattr(viewer.influx, 'query', unreachable)
    for url in ('/?days=30', '/mycodo/8?days=30', '/mycodo/9?days=30', '/installs?days=30', '/install/aaaaaaaaaa'):
        response = client.get(url)
        assert response.status_code == 200, url
        assert 'Could not read new statistics from InfluxDB' in response.get_data(as_text=True)
    assert "Could not read this install's reports" in client.get('/install/aaaaaaaaaa').get_data(as_text=True)


def test_install_not_found(client):
    assert client.get("/install/x'%20or%20'1'='1").status_code == 404
    assert client.get('/install/zzzzzzzzzz').status_code == 404


@pytest.fixture
def with_9(client, monkeypatch):
    use(monkeypatch, {**LATEST, **WITH_9})
    monkeypatch.setattr(store, 'first_seen', lambda: {
        'both000000': {8: NOW - 900 * 86400, 9: NOW - 2 * 86400}, 'moved00000': {8: NOW - 500 * 86400, 9: NOW - 19 * 86400},
        'new0000000': {9: NOW - 86400}, 'back000000': {8: NOW - 90 * 86400, 9: NOW - 12 * 86400}})
    monkeypatch.setattr(store, 'version_weeks', lambda: [
        ('2026-12-24T00:00:00Z', '8.19', 5), ('2026-12-24T00:00:00Z', '7.10', 1), ('2026-12-31T00:00:00Z', '8.20', 4),
        ('2026-12-31T00:00:00Z', '9.0', 3)])
    return client


def rows(monkeypatch=None, days=30, only=None):
    return {row['id']: row for row in viewer.install_rows(days, only)}


def test_what_became_of_each_computer(with_9):
    found = rows()
    assert {install: (row['runs'], row['change']) for install, row in found.items()} == {
        'aaaaaaaaaa': ([8], None), 'bbbbbbbbbb': ([8], None), 'both000000': ([8, 9], 'both'),
        'moved00000': ([9], 'moved'), 'new0000000': ([9], 'new'), 'back000000': ([8], 'back')}
    # Known also when the last report of the other one is from before the timeframe
    assert rows(days=1)['moved00000']['change'] == 'moved' and rows(days=1)['back000000']['change'] == 'back'


def test_a_computer_with_both_is_one_row_with_what_each_sends(with_9):
    row = rows()['both000000']
    assert row['versions'] == {9: '9.0.0.dev0', 8: '8.20.4'} and list(row['versions']) == [9, 8]
    # From 9, also when it's 0, and from 8 what 9 doesn't send
    assert row['outputs'] == 0 and row['os'] == 'Debian 13 Trixie'
    assert row['country'] == 'NL' and row['inputs'] == 3 and row['details'] and row['modules'] == {'input:DHT22': 2}
    assert row['first'] == NOW - 900 * 86400 and row['last'] == NOW - 3600
    # On the pages of one version, only what that one sent
    assert rows(only=8)['both000000']['outputs'] == 1 and rows(only=8)['both000000']['os'] == 'Debian 12 Bookworm'
    assert rows(only=9)['both000000']['inputs'] is None and not rows(only=9)['both000000']['details']
    assert rows(only=9)['both000000']['first'] == NOW - 2 * 86400


def test_overview_tells_what_became_of_8(with_9):
    page = with_9.get('/?days=30').get_data(as_text=True)
    for key, name, _, count in (('moved', 'Moved from 8 to 9', '', 1), ('both', 'Run both', '', 1),
                                ('new', 'Started with 9', '', 1), ('back', 'Went back to 8', '', 1)):
        link = page.split(f'runs={key}">')[1].split('</a>')[0]
        assert name in link and f'<b>{count}</b>' in link
    assert 'Latest: 8.20.4 and 9.0.0.' in page
    data = chart_data(page)
    assert data['installs'] == 6
    # The computer with both counts in both versions
    assert dict(data['versions']) == {'8.19.0': 2, '8.17.0': 1, '8.20.4': 1, '9.0.0.dev0': 1, '9.0.0': 2}
    assert data['major_weeks'] == {'weeks': ['2026-12-24', '2026-12-31'], 'series': [['Mycodo 8', [6, 4]], ['Mycodo 9', [0, 3]]]}


def test_overview_before_anyone_has_9(client):
    page = client.get('/?days=30').get_data(as_text=True)
    assert 'No install of Mycodo 9 reported' in page and 'runs=moved' not in page


def test_a_development_version_is_never_the_latest_release(with_9, monkeypatch):
    use(monkeypatch, {'both000000': WITH_9['both000000']})
    page = with_9.get('/?days=30').get_data(as_text=True)
    assert 'Latest: 8.20.4.' in page
    page = with_9.get('/mycodo/9?days=30').get_data(as_text=True)
    assert 'None is released yet' in page and 'Latest release: none yet' in page
    assert '<span class="pill">latest</span>' in with_9.get('/installs').get_data(as_text=True)


def test_the_page_of_mycodo_9(with_9):
    page = with_9.get('/mycodo/9?days=30').get_data(as_text=True)
    data = chart_data(page)
    assert data['installs'] == 4 and [f['name'] for f in data['features']] == ['Outputs']
    assert data['version_weeks'] == {'weeks': ['2026-12-31'], 'series': [['9.0', [3]]]}
    # None, and 7 beside two with 2
    assert dict(data['outputs']) == {'None': 1, '1': 0, '2 to 4': 2, '5 to 9': 1, '10 or more': 0}
    assert 'Module types in use' not in page and 'Features in use' not in page
    page = with_9.get('/mycodo/8?days=30').get_data(as_text=True)
    assert 'Features in use' in page and len(chart_data(page)['features']) == 8 and 'Module types in use' in page
    # Not for a version there isn't
    assert with_9.get('/mycodo/7').status_code == 404


def test_the_page_of_mycodo_9_before_anyone_has_it(client):
    page = client.get('/mycodo/9?days=30').get_data(as_text=True)
    assert 'No install of Mycodo 9 reported' in page


@pytest.mark.parametrize('runs,found', [
    ('8', {'aaaaaaaaaa', 'bbbbbbbbbb', 'both000000', 'back000000'}), ('9', {'both000000', 'moved00000', 'new0000000'}),
    ('both', {'both000000'}), ('moved', {'moved00000'}), ('new', {'new0000000'}), ('back', {'back000000'}), ('bogus', set())])
def test_installs_filter_on_8_and_9(with_9, runs, found):
    page = with_9.get(f'/installs?days=30&runs={runs}').get_data(as_text=True)
    assert {install for install in {**LATEST, **WITH_9} if f'/install/{install}"' in page} == found


def test_installs_with_both_are_found_by_either_version(with_9):
    for version in ('8.20.4', '9.0.0.dev0'):
        assert '/install/both000000"' in with_9.get(f'/installs?days=30&version={version}').get_data(as_text=True)
    assert '9.0.0.dev0 + 8.20.4' in with_9.get('/installs?days=30&runs=both').get_data(as_text=True)


def test_an_install_with_both_isnt_upgraded_and_downgraded_each_day(with_9, monkeypatch):
    def query(q, epoch=None):
        def series(major, version, hours):
            return {'name': 'Mycodo_revision', 'tags': {'anonymous_id': 'both000000', 'major': major},
                    'values': [[NOW - 86400 * day - 3600 * hours, version] for day in (3, 2, 1)]}
        return {'series': [series('', '8.20.4', 2), series('9', '9.0.0.dev0', 1)]}
    monkeypatch.setattr(viewer.influx, 'query', query)
    page = with_9.get('/install/both000000').get_data(as_text=True)
    assert 'Upgraded' not in page and '2 versions since' in page and '6 reports' in page
    assert 'First report on <b>8.20.4</b>' in page and 'First report of Mycodo 9: <b>9.0.0.dev0</b>' in page
    assert '9.0.0.dev0 and 8.20.4' in page


def test_one_day_shows_all_of_a_computer_with_both(with_9, monkeypatch):
    # Each reports once a day, so the other one's last report is often a little over a day old
    for behind, ahead in ((8, 9), (9, 8)):
        both = {behind: None, ahead: None}
        for major, ago in ((behind, 25 * 3600), (ahead, 3600)):
            both[major] = stats('8.20.4', NOW - ago, country='NL') if major == 8 else stats9('9.0.0', NOW - ago, outputs='5')
        use(monkeypatch, {'both000000': both, 'cccccccccc': LATEST['cccccccccc']})
        row = rows(days=1)['both000000']
        assert (row['change'], row['outputs'], row['inputs'], row['country']) == ('both', 5, 3, 'NL')
        assert set(rows(days=1)) == set(rows(days=1, only=8)) == set(rows(days=1, only=9)) == {'both000000'}


def test_a_number_without_end_breaks_no_page(with_9, monkeypatch):
    use(monkeypatch, {'odd0000000': {8: stats('8.20.4', NOW - 60, inputs='inf')}, 'odd9000000': {9: stats9('9.0.0', NOW - 60, outputs='1e999')}})
    for url in ('/', '/mycodo/8', '/mycodo/9', '/installs'):
        assert with_9.get(url).status_code == 200


def test_a_computer_that_moved_keeps_its_country(with_9):
    assert rows()['moved00000']['country_name'] == 'United States' and rows()['new0000000']['country'] == 'None'
    assert rows(only=9)['moved00000']['country'] == 'None'


def test_the_latest_releases_are_in_order(with_9, monkeypatch):
    use(monkeypatch, {'b': WITH_9['new0000000'], 'a': LATEST['aaaaaaaaaa']})
    assert 'Latest: 8.19.0 and 9.0.0.' in with_9.get('/?days=30').get_data(as_text=True)


@pytest.mark.parametrize('version', ['²', '²².1', '9' * 5000, '9.' + '1' * 5000, '', '9..', '٩.1'])
def test_a_version_nobody_can_read_breaks_no_page(with_9, monkeypatch, version):
    use(monkeypatch, {**LATEST, 'odd0000000': {8: stats(version, NOW - 60)}, 'odd9000000': {99: stats9(version, NOW - 60)}})
    monkeypatch.setattr(store, 'version_weeks', lambda: [('2026-12-31T00:00:00Z', version[:9], 1)])
    for url in ('/', '/mycodo/8', '/mycodo/9', '/installs?sort=version'):
        assert with_9.get(url).status_code == 200
