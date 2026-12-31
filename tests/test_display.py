# -*- coding: utf-8 -*-
import pytest

from display import architecture_name, country_name, minor_version, module_name, newest_minor_versions, os_name, \
    is_release, major_version, os_release_name, pi_model, python_minor, version_key


@pytest.mark.parametrize('code,expected', [
    ('a02082', ('Pi 3B', '1GB')),
    ('a020d3', ('Pi 3B+', '1GB')),
    ('c03115', ('Pi 4B', '4GB')),
    ('d04170', ('Pi 5', '8GB')),
    ('c04170', ('Pi 5', '4GB')),
    ('c03140', ('Pi CM4', '4GB')),
    ('902120', ('Pi Zero 2 W', '512MB')),
    ('9000c1', ('Pi Zero W', '512MB')),
    ('d04190', ('Pi 500', '8GB')),
    ('000e', ('Pi B', None)),
    ('1000000e', ('Pi B', None)),       # old board with the over-voltage bit
    ('0000', ('Not a Pi', None)),
    ('', ('Not a Pi', None)),
    (None, ('Not a Pi', None)),
    ('zzzz', ('Unknown', None)),
    ('a041b0', ('Pi type 0x1b', '1GB')),  # a board type this list doesn't know yet
])
def test_pi_model(code, expected):
    assert pi_model(code) == expected


@pytest.mark.parametrize('value,expected', [
    ('12.0', 'Debian 12 Bookworm'), ('13.0', 'Debian 13 Trixie'), ('10.0', 'Debian 10 Buster'),
    ('24.04', 'Ubuntu 24.04'), ('26.04', 'Ubuntu 26.04'), ('', 'Unknown'), (None, 'Unknown'),
    ('0.0', 'Unknown'), ('7.5', 'Other (7.5)'),
])
def test_os_name(value, expected):
    assert os_name(value) == expected


def test_country_name():
    assert country_name('US') == 'United States'
    assert country_name('TW') == 'Taiwan'
    assert country_name('None') == 'Unknown'
    assert country_name('') == 'Unknown'
    assert country_name('QQ') == 'QQ'


def test_versions():
    assert sorted(['8.10.0', '8.9.1', '8.16.2', '7.10.0'], key=version_key) == ['7.10.0', '8.9.1', '8.10.0', '8.16.2']
    assert minor_version('8.16.2') == '8.16'
    # The newest by release order, not by how many installs run them
    assert newest_minor_versions(['8.17.0', '8.19.0', '8.16.2', '8.18.0', '8.9.1'], 3) == ['8.17', '8.18', '8.19']


def test_new_statistics_names():
    # With Python's bits: the OS's, and the kernel's where it differs
    assert architecture_name('aarch64', 64) == 'ARM 64-bit'
    assert architecture_name('aarch64', 32) == 'ARM 32-bit, 64-bit kernel'
    assert architecture_name('armv7l', 32) == 'ARM 32-bit'
    assert architecture_name('armv6l', 32) == 'ARM 32-bit'
    assert architecture_name('x86_64', 64) == 'x86 64-bit'
    assert architecture_name('riscv64', 64) == 'riscv64'
    # Without them, only the kernel's
    assert architecture_name('aarch64') == 'ARM 64-bit (aarch64)'
    assert architecture_name('armv7l') == 'ARM 32-bit (armv7l)'
    assert architecture_name('x86_64', None) == 'x86 64-bit (x86_64)'
    assert architecture_name('riscv64') == 'riscv64'
    assert architecture_name('') == 'Unknown'
    assert architecture_name(None, 32) == 'Unknown'
    assert python_minor('3.11.2') == 'Python 3.11'
    assert python_minor(None) == 'Unknown'
    assert os_release_name('debian 12') == 'Debian 12'
    assert os_release_name('ubuntu 24.04') == 'Ubuntu 24.04'
    assert os_release_name('') == 'Unknown'
    assert module_name('input:DHT22') == ('Input', 'DHT22')
    assert module_name('function:custom') == ('Function', 'Custom modules')


def test_major_versions_and_releases():
    assert [major_version(v) for v in ('8.20.4', '9.0.0.dev0', '7.10.0', '10.1.0', 'None')] == [8, 9, 8, 10, 8]
    assert [is_release(v) for v in ('8.20.4', '9.0.0', '9.0.0.dev0', '9.0.0-beta.1', 'None')] == [True, True, False, False, False]
