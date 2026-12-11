# -*- coding: utf-8 -*-
import argparse
import calendar
import copy
import json
import logging
import os
import re
import time
import timeit
from collections import OrderedDict
from datetime import datetime

import natsort
from flask import Flask
from flask import abort
from flask import render_template
from flask import request

import influx
import store
from config import COLUMNS
from config import PI_VERSIONS
from config import STATS
from config import countries

tmpl_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)))

app = Flask(__name__, template_folder=tmpl_dir)

gunicorn_logger = logging.getLogger('gunicorn.error')
app.logger.handlers = gunicorn_logger.handlers
app.logger.setLevel(gunicorn_logger.level)

# Names for your own installs, shown instead of their anonymous IDs.
# A JSON object of {"anonymous_id": "name"}, kept out of the repository.
OWN_IDS_FILE = os.environ.get('OWN_IDS_FILE', '/config/own_ids.json')

# The timeframes (days) and sort columns the main page offers
TIMEFRAMES = ('3', '10', '30', '182', '365', '730', '99999')
SORT_TYPES = tuple(column[1] for column in COLUMNS)

# Anonymous IDs are letters and digits; allow - and _ for older formats
ID_PATTERN = re.compile(r'^[A-Za-z0-9_-]{1,64}$')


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


@app.route('/', methods=('GET', 'POST'))
def default_page():
    timer = timeit.default_timer()
    timeframe = '3'
    sort_type = 'Mycodo_revision'
    if request.method == 'POST':
        if request.form.get('sorttype') in SORT_TYPES:
            sort_type = request.form['sorttype']
        if request.form.get('timeframe') in TIMEFRAMES:
            timeframe = request.form['timeframe']

    # Read only what arrived since the last page load (store.py)
    store.update()
    app.logger.debug(f"update: {timeit.default_timer() - timer:.2f} s")

    latest = store.latest(int(time.time()) - int(timeframe) * 86400)
    ids, number_installed_devices = get_ids(latest, sort_type)

    parsed_data = {}
    for each_id in ids:
        row = parsed_data[each_id] = {'host': OWN_IDS.get(each_id, each_id)}
        stats_id = latest[each_id]

        if 'Mycodo_revision' in stats_id:
            # Last report, in the server's time zone
            report_time = datetime.fromtimestamp(stats_id['Mycodo_revision'][1] // store.NS)
            row['time'] = report_time.strftime("%Y-%m-%d %H:%M")

        for stat, stat_type, _ in STATS:
            if stat in stats_id:
                row[stat] = format_value(stats_id[stat][0], stat_type)

        if row.get('RPi_revision') in PI_VERSIONS:
            row['RPi_revision'] = PI_VERSIONS[row['RPi_revision']]

        if 'alembic_version' in row:
            row['alembic_version'] = row['alembic_version'][:4]

    country_convert = {
        "HK": "CN"
    }

    countries_count = copy.deepcopy(countries)

    for each_id in parsed_data:
        if 'country' in parsed_data[each_id]:
            if parsed_data[each_id]['country'] in country_convert:
                country = country_convert[parsed_data[each_id]['country']]
            else:
                country = str(parsed_data[each_id]['country'])

            if country not in countries_count:
                countries_count[str(country)] = {"name": country}

            if "count" in countries_count[country]:
                countries_count[country]["count"] += 1
            else:
                countries_count[country]["count"] = 1

    app.logger.debug(f"page: {timeit.default_timer() - timer:.2f} s")

    return render_template('index.html',
                           columns=COLUMNS,
                           timeframe=timeframe,
                           sort_type=sort_type,
                           ids=ids,
                           countries_count=countries_count,
                           number_installed_devices=number_installed_devices,
                           own_ids=OWN_IDS,
                           parsed_data=parsed_data,
                           past_stats_count=store.weekly(),
                           pi_versions=PI_VERSIONS,
                           stats=STATS)


def format_value(value, stat_type):
    """Format a stored value the way the page shows it."""
    if stat_type == 'int':
        return f'{int(float(value))}'
    if stat_type == 'float':
        return f'{float(value):.1f}'
    if stat_type == 'bool':
        try:
            return f'{bool(int(value))}'
        except (TypeError, ValueError):
            return 'False'
    return f'{value}'


@app.route('/id/<stat_id>', methods=('GET', 'POST'))
def id_stats(stat_id):
    if not ID_PATTERN.match(stat_id):
        abort(404)

    timer = timeit.default_timer()
    stats_data_id = get_stats_data_id(stat_id)
    parsed_data = {}

    def get_values(data_input, data_name, return_type):
        if data_input['name'] == data_name:
            parsed_data[data_name] = []
            for key, value in data_input.items():
                if key == 'values':
                    if return_type == 'int':
                        for each_value in value:
                            parsed_data[data_name].append(f'{int(float(each_value[1]))}')
                    elif return_type == 'float':
                        for each_value in value:
                            parsed_data[data_name].append(f'{float(each_value[1]):.1f}')
                    elif return_type == 'str':
                        for each_value in value:
                            parsed_data[data_name].append(f'{str(each_value[1])}')
                    elif return_type == 'bool':
                        for each_value in value:
                            try:
                                parsed_data[data_name].append(f'{bool(int(each_value[1]))}')
                            except:
                                parsed_data[data_name].append('False')

    for series in stats_data_id['series']:
        if series['name'] == 'RPi_revision':
            parsed_data['time'] = []
            for key, value in series.items():
                if key == 'values':
                    for each_value in value:
                        time_obj = time.strptime(each_value[0][0:19], "%Y-%m-%dT%H:%M:%S")
                        parsed_data['time'].append(time.strftime("%Y-%m-%d %H:%M:%S", time_obj))

        for stat, stat_type, _ in STATS:
            get_values(series, stat, stat_type)

    # Get version history for chart
    list_versions = []
    last_version = None
    for series in stats_data_id['series']:
        if series["name"] == 'Mycodo_revision':
            for each_value in series["values"]:
                if each_value[1] != last_version:
                    last_version = each_value[1]
                    list_versions.append([each_value[0].replace("T", " "), each_value[1].split(".")])

    list_versions.reverse()

    app.logger.info(f"{__name__}: Completion time: {timeit.default_timer() - timer} seconds")

    return render_template('details.html',
                           list_versions=list_versions,
                           stats_data_id=stats_data_id,
                           own_ids=OWN_IDS,
                           parsed_data=parsed_data,
                           pi_versions=PI_VERSIONS,
                           stats=STATS)


def format_datetime(value):
    utc_dt = datetime.strptime(value.split(".")[0], '%Y-%m-%dT%H:%M:%S')
    utc_timestamp = calendar.timegm(utc_dt.timetuple())
    return str(datetime.fromtimestamp(utc_timestamp).strftime('%Y/%m/%d %H:%M'))

app.jinja_env.filters['datetime'] = format_datetime


def get_stats_data_id(stat_id):
    """Return all statistics data for an id (checked against ID_PATTERN by the caller)"""
    return influx.query("""SELECT value
                           FROM /.*/
                           WHERE anonymous_id = '{}'
                           GROUP BY *
                           ORDER BY time DESC
                        """.format(stat_id))


def get_ids(latest, measurement):
    """Return a dictionary of user ids sorted based on measurement"""
    # Create dictionary of ID (value) and category (value)
    dict_ids = {}
    for anonymous_id, stats_id in latest.items():
        if measurement in stats_id:
            value = stats_id[measurement][0]
            try:  # Turn to float if string represents numerical value
                dict_ids[anonymous_id] = float(value)
            except (TypeError, ValueError):
                dict_ids[anonymous_id] = value

    number_installed_devices = sum(1 for anonymous_id in dict_ids if len(anonymous_id) == 10)

    # Sort lowest to highest by values (measurement)
    sorted_dict_ids = OrderedDict()
    if measurement == 'Mycodo_revision':
        # Sorting version strings (e.g. 7.10.3) doesn't work with sorted()
        inversed_list = []
        for each_key, each_value in dict_ids.items():
            inversed_list.append((each_value, each_key))
        sorted_list = natsort.natsorted(inversed_list)
        for each_set in sorted_list:
            sorted_dict_ids[each_set[1]] = each_set[0]
    else:
        s = [(k, dict_ids[k]) for k in sorted(dict_ids, key=dict_ids.get, reverse=False)]
        for key, value in s:
            sorted_dict_ids[key] = value

    # Reverse sorting (highest to lowest values)
    resorted_dict_ids = OrderedDict(reversed(list(sorted_dict_ids.items())))

    return resorted_dict_ids, number_installed_devices


if __name__ == '__main__':
    parser = argparse.ArgumentParser(
        description="Mycodo Viewer Flask HTTP server",
        formatter_class=argparse.RawTextHelpFormatter)

    options = parser.add_argument_group('Options')
    options.add_argument('-d', '--debug', action='store_true',
                         help="Run Flask with debug=True (Default: False)")

    args = parser.parse_args()
    debug = args.debug

    handler = logging.StreamHandler()
    handler.setLevel(logging.DEBUG)
    app.logger.addHandler(handler)

    app.run(host='0.0.0.0', port=5000, debug=debug)
