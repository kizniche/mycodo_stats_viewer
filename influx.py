# -*- coding: utf-8 -*-
"""Read the statistics database through the InfluxDB 1.x HTTP API."""
import os

import requests

INFLUX_URL = os.environ.get('INFLUX_URL', 'http://influxdb:8086')
INFLUX_DATABASE = os.environ.get('INFLUX_DATABASE', 'mycodo_stats')
INFLUX_USER = os.environ.get('INFLUX_USER', '')
INFLUX_PASSWORD = os.environ.get('INFLUX_PASSWORD', '')
INFLUX_TIMEOUT = int(os.environ.get('INFLUX_TIMEOUT', '600'))


class QueryError(Exception):
    """InfluxDB refused the query or returned an error."""


def query(influxql, epoch=None):
    """
    Run one InfluxQL query and return its result as a dictionary with a
    'series' list, the same shape the influxdb package's ResultSet.raw had.
    Times are RFC3339 strings, or integers if epoch is given ('ns', 's', ...).
    """
    params = {'db': INFLUX_DATABASE, 'q': influxql}
    if epoch:
        params['epoch'] = epoch
    try:
        response = requests.get(
            f'{INFLUX_URL}/query',
            params=params,
            auth=(INFLUX_USER, INFLUX_PASSWORD) if INFLUX_USER else None,
            timeout=INFLUX_TIMEOUT)
    except requests.RequestException as err:
        raise QueryError(f'Could not reach InfluxDB at {INFLUX_URL}: {err.__class__.__name__}') from err
    if response.status_code != 200:
        raise QueryError(f'{response.status_code} {response.text[:200]}')

    result = response.json()['results'][0]
    if 'error' in result:
        raise QueryError(result['error'])
    result.setdefault('series', [])
    return result
