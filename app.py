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

    app.logger.debug(f"0: {timeit.default_timer() - timer} sec")

    stats_data = get_stats_data(timeframe)
    parsed_data = {}

    app.logger.debug(f"1: {timeit.default_timer() - timer} sec")

    def get_value(data_input, data_name, return_type):
        if data_input['name'] == data_name:
            for key, value in data_input.items():
                if key == 'values':
                    if return_type == 'int':
                        parsed_data[each_id][data_name] = f'{int(float(value[0][1]))}'
                    elif return_type == 'float':
                        parsed_data[each_id][data_name] = f'{float(value[0][1]):.1f}'
                    elif return_type == 'str':
                        parsed_data[each_id][data_name] = f'{str(value[0][1])}'
                    elif return_type == 'bool':
                        try:
                            parsed_data[each_id][data_name] = f'{bool(int(value[0][1]))}'
                        except:
                            parsed_data[each_id][data_name] = 'False'

    app.logger.debug(f"2: {timeit.default_timer() - timer} sec")

    ids, number_installed_devices = get_ids(stats_data, sort_type, timeframe)

    app.logger.debug(f"3: {timeit.default_timer() - timer} sec")

    for each_id in ids:
        parsed_data[each_id] = {}
        if each_id in OWN_IDS:
            parsed_data[each_id]['host'] = OWN_IDS[each_id]
        else:
            parsed_data[each_id]['host'] = each_id

        for series in stats_data['series']:
            if series['tags']['anonymous_id'] == each_id:
                if series['name'] == 'Mycodo_revision':
                    for key, value in series.items():
                        if key == 'values':
                            # Convert UTC timestamp to local server timezone
                            utc_datetime = datetime.strptime(value[0][0][0:19], "%Y-%m-%dT%H:%M:%S")
                            now_timestamp = time.time()
                            offset = datetime.fromtimestamp(now_timestamp) - datetime.utcfromtimestamp(now_timestamp)
                            parsed_data[each_id]['time'] = datetime.strftime(utc_datetime + offset, "%Y-%m-%d %H:%M:%S")
                            break

                for stat, stat_type, _ in STATS:
                    get_value(series, stat, stat_type)

        if parsed_data[each_id].get('RPi_revision') in PI_VERSIONS:
            parsed_data[each_id]['RPi_revision'] = PI_VERSIONS[parsed_data[each_id]['RPi_revision']]

        if 'alembic_version' in parsed_data[each_id]:
            parsed_data[each_id]['alembic_version'] = parsed_data[each_id]['alembic_version'][:4]

        if 'time' in parsed_data[each_id]:
            parsed_data[each_id]['time'] = parsed_data[each_id]['time'][:-3]

    app.logger.debug(f"4: {timeit.default_timer() - timer} sec")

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

    app.logger.debug(f"5: {timeit.default_timer() - timer} sec")

    # Get data for chart
    past_stats_count = past_stats_data_count()

    app.logger.debug(f"6: {timeit.default_timer() - timer} sec")

    return render_template('index.html',
                           columns=COLUMNS,
                           timeframe=timeframe,
                           sort_type=sort_type,
                           stats_data=stats_data,
                           ids=ids,
                           countries_count=countries_count,
                           number_installed_devices=number_installed_devices,
                           own_ids=OWN_IDS,
                           parsed_data=parsed_data,
                           past_stats_count=past_stats_count,
                           pi_versions=PI_VERSIONS,
                           stats=STATS)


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


def past_stats_data_count():
    """Return data from past_seconds until present from influxdb"""
    try:
        query_str = """SELECT DISTINCT("anonymous_id")
                       FROM (SELECT value, "anonymous_id" FROM num_relays)
                       GROUP BY time(7d)
                    """

        raw_data = influx.query(query_str)

        dict_day_number_users = {}
        for each_set in raw_data['series'][0]['values']:
            if each_set[0] not in dict_day_number_users:
                dict_day_number_users[each_set[0]] = 0
            dict_day_number_users[each_set[0]] += 1

        return dict_day_number_users

    except Exception:
        app.logger.exception("past_stats_data_count()")
        return None


def get_stats_data_id(stat_id):
    """Return all statistics data for an id (checked against ID_PATTERN by the caller)"""
    return influx.query("""SELECT value
                           FROM /.*/
                           WHERE anonymous_id = '{}'
                           GROUP BY *
                           ORDER BY time DESC
                        """.format(stat_id))


def get_stats_data(time_days):
    """Return all statistics data for the past time_days days (one of TIMEFRAMES)"""
    return influx.query("""SELECT last(value)
                           FROM /.*/
                           WHERE time > now() - {time}d
                           GROUP BY *
                           ORDER BY time DESC
                           LIMIT 1
                        """.format(time=int(time_days)))


def get_ids(data, measurement, time_days):
    """Return a dictionary of user ids sorted based on measurement"""
    number_installed_devices = 0

    # Create dictionary of ID (value) and category (value)
    dict_ids = {}
    for each_data in data['series']:
        if each_data['name'] == measurement:
            try:  # Turn to float if string represents numerical value
                dict_ids[each_data['tags']['anonymous_id']] = float(each_data['values'][0][1])
            except:
                dict_ids[each_data['tags']['anonymous_id']] = each_data['values'][0][1]
            if len(each_data['tags']['anonymous_id']) == 10:
                number_installed_devices += 1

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
