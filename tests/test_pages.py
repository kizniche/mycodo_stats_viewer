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
    'aaaaaaaaaa': {**stats('8.19.0', NOW - 3600),
                   **details(NOW - 3600, 'aarch64', 0, 'debian 12', '3.11.2',
                             {'input:DHT22': 2, 'input:custom': 1, 'output:wired': 3, 'widget:graph': 1},
                             python_bits=32)},
    # Sending them from Docker, its modules since deleted (counts only from an older report)
    'bbbbbbbbbb': {**stats('8.17.0', NOW - 5 * 86400, os_version='13.0', model='d04170', country='DE'),
                   **details(NOW - 5 * 86400, 'x86_64', 1, 'debian 13', '3.12.3',
                             {'input:DHT22': 1}, modules_last=NOW - 6 * 86400, python_bits=64)},
    # Before 8.20
    'cccccccccc': stats('8.16.2', NOW - 200 * 86400, country='None', inputs='0'),
}


@pytest.fixture
def client(monkeypatch):
    def latest(since):
        return {k: v for k, v in LATEST.items() if v['Mycodo_revision'][1] > since * NS}
    monkeypatch.setattr(store, 'update', lambda: None)
    monkeypatch.setattr(store, 'latest', latest)
    monkeypatch.setattr(store, 'first_seen', lambda: {'aaaaaaaaaa': NOW - 400 * 86400, 'bbbbbbbbbb': NOW - 2 * 86400})
    monkeypatch.setattr(store, 'weekly', lambda: {store.iso_week(NOW - i * store.WEEK_SECONDS): 300 - i for i in range(60, -1, -1)})
    monkeypatch.setattr(store, 'version_weeks', lambda: [('2026-11-26T00:00:00Z', '8.17', 5), ('2026-12-03T00:00:00Z', '8.19', 2)])

    def query(q, epoch=None):
        return {'series': [
            {'name': 'Mycodo_revision', 'tags': {'anonymous_id': 'aaaaaaaaaa'},
             'values': [[NOW - 86400 * 9, '8.18.0'], [NOW - 86400 * 8, '8.18.0'], [NOW - 3600, '8.19.0']]},
            {'name': 'num_sensors', 'tags': {'anonymous_id': 'aaaaaaaaaa'},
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


def test_overview_new_statistics(client):
    page = client.get('/?days=365').get_data(as_text=True)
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


def test_overview_before_any_new_statistics(client, monkeypatch):
    monkeypatch.setattr(store, 'latest', lambda since: {'cccccccccc': LATEST['cccccccccc']})
    page = client.get('/?days=0').get_data(as_text=True)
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
    monkeypatch.setattr(store, 'latest', lambda since: {'dddddddddd': early})
    monkeypatch.setattr(store, 'first_seen', lambda: {})
    assert viewer.install_rows(0)[0]['arch'] == 'ARM 64-bit (aarch64)'


def test_details_from_before_a_downgrade_are_ignored(monkeypatch):
    downgraded = {**stats('8.19.0', NOW - 3600), **details(NOW - 86400, 'aarch64', 0, 'debian 12', '3.11.2', {})}
    monkeypatch.setattr(store, 'latest', lambda since: {'dddddddddd': downgraded})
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
    for url in ('/?days=30', '/installs?days=30', '/install/aaaaaaaaaa'):
        response = client.get(url)
        assert response.status_code == 200, url
        assert 'Could not read new statistics from InfluxDB' in response.get_data(as_text=True)
    assert "Could not read this install's reports" in client.get('/install/aaaaaaaaaa').get_data(as_text=True)


def test_install_not_found(client):
    assert client.get("/install/x'%20or%20'1'='1").status_code == 404
    assert client.get('/install/zzzzzzzzzz').status_code == 404
