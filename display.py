# -*- coding: utf-8 -*-
"""Turn stored statistic values into what the pages show."""
from config import countries

# Raspberry Pi revision codes: https://www.raspberrypi.com/documentation/computers/raspberry-pi.html
# New-style codes (bit 23 set) carry the board type in bits 4-11 and the memory in bits 20-22.
PI_TYPES = {
    0x00: 'A', 0x01: 'B', 0x02: 'A+', 0x03: 'B+', 0x04: '2B', 0x06: 'CM1', 0x08: '3B', 0x09: 'Zero',
    0x0a: 'CM3', 0x0c: 'Zero W', 0x0d: '3B+', 0x0e: '3A+', 0x10: 'CM3+', 0x11: '4B', 0x12: 'Zero 2 W',
    0x13: '400', 0x14: 'CM4', 0x15: 'CM4S', 0x17: '5', 0x18: 'CM5', 0x19: '500', 0x1a: 'CM5 Lite',
}
PI_MEMORY = {0: '256MB', 1: '512MB', 2: '1GB', 3: '2GB', 4: '4GB', 5: '8GB', 6: '16GB'}
# Old-style codes (before the Pi 2)
PI_OLD = {
    '0002': 'B', '0003': 'B', '0004': 'B', '0005': 'B', '0006': 'B', '0007': 'A', '0008': 'A',
    '0009': 'A', '000d': 'B', '000e': 'B', '000f': 'B', '0010': 'B+', '0011': 'CM1', '0012': 'A+',
    '0013': 'B+', '0014': 'CM1', '0015': 'A+',
}

OS_NAMES = {
    '9.0': 'Debian 9 Stretch', '10.0': 'Debian 10 Buster', '11.0': 'Debian 11 Bullseye',
    '12.0': 'Debian 12 Bookworm', '13.0': 'Debian 13 Trixie', '14.0': 'Debian 14 Forky',
}

# CPU architectures, as platform.machine() names them, with the kernel's
# bits: a 32-bit OS on a 64-bit kernel still reports aarch64
ARCHITECTURES = {
    'aarch64': ('ARM', 64), 'arm64': ('ARM', 64), 'armv8l': ('ARM', 32), 'armv7l': ('ARM', 32),
    'armv6l': ('ARM', 32), 'x86_64': ('x86', 64), 'amd64': ('x86', 64), 'i686': ('x86', 32), 'i386': ('x86', 32),
}

# Module kinds in module_counts field names ('input:DHT22')
MODULE_KINDS = {'input': 'Input', 'output': 'Output', 'function': 'Function', 'action': 'Action', 'widget': 'Widget'}

# Countries the country list doesn't name
EXTRA_COUNTRIES = {'TW': 'Taiwan', 'XK': 'Kosovo'}


def pi_model(code):
    """(model, memory) from a revision code, for example ('Pi 4B', '4GB')."""
    code = (code or '').strip().lower()
    if len(code) == 8 and code.startswith('1000'):  # over-voltage bit set on old boards
        code = code[4:]
    if code in ('', '0000', 'none'):
        return 'Not a Pi', None
    try:
        value = int(code, 16)
    except ValueError:
        return 'Unknown', None
    if value & (1 << 23):
        board_type = (value >> 4) & 0xff
        name = PI_TYPES.get(board_type, f'type 0x{board_type:x}')
        return f'Pi {name}', PI_MEMORY.get((value >> 20) & 7)
    return f'Pi {PI_OLD.get(code[-4:], "(old " + code + ")")}', None


def os_name(value):
    """'12.0' to 'Debian 12 Bookworm', '24.04' to 'Ubuntu 24.04'."""
    value = (value or '').strip()
    if not value or value in ('0', '0.0', 'None'):
        return 'Unknown'
    if value in OS_NAMES:
        return OS_NAMES[value]
    try:
        if float(value) >= 16:
            return f'Ubuntu {value}'
    except ValueError:
        pass
    return f'Other ({value})'


def country_name(code):
    """Country name from its two-letter code."""
    if not code or code == 'None':
        return 'Unknown'
    if code in countries and 'name' in countries[code]:
        return countries[code]['name']
    return EXTRA_COUNTRIES.get(code, code)


def is_number(part):
    """Whether it's a plain whole number of a sensible length. Anyone can send anything as a version."""
    return part.isascii() and part.isdigit() and len(part) < 10


def version_key(version):
    """Sort key for version strings: '8.9.1' before '8.10.0'."""
    key = []
    for part in str(version).split('.'):
        key.append(int(part) if is_number(part) else 0)
    return key


def minor_version(version):
    """'8.16.2' to '8.16'."""
    return '.'.join(str(version).split('.')[:2])


def major_version(version):
    """'8.16.2' to 8. Anything that isn't a version counts as 8 or older."""
    major = str(version).split('.')[0]
    return max(int(major), 8) if is_number(major) else 8


def is_release(version):
    """Whether it's a released version: '8.20.4', not '9.0.0.dev0' or '9.0.0-beta.1'."""
    return all(is_number(part) for part in str(version).split('.'))


def newest_minor_versions(versions, count):
    """The newest `count` major.minor versions among `versions`, oldest first."""
    return sorted({minor_version(v) for v in versions}, key=version_key)[-count:]


def architecture_name(machine, python_bits=None):
    """
    The architecture Mycodo runs on, from the kernel's (machine) and Python's
    bits (Mycodo 8.20 sends both): 'aarch64' and 32 to 'ARM 32-bit, 64-bit kernel'.
    Without the bits, only the kernel's: 'aarch64' to 'ARM 64-bit (aarch64)'.
    """
    machine = (machine or '').strip()
    if not machine:
        return 'Unknown'
    if machine not in ARCHITECTURES:
        return machine
    family, kernel_bits = ARCHITECTURES[machine]
    if python_bits not in (32, 64):
        return f'{family} {kernel_bits}-bit ({machine})'
    if python_bits == kernel_bits:
        return f'{family} {python_bits}-bit'
    return f'{family} {python_bits}-bit, {kernel_bits}-bit kernel'


def python_minor(version):
    """'3.11.2' to 'Python 3.11'."""
    version = (version or '').strip()
    return f"Python {'.'.join(version.split('.')[:2])}" if version else 'Unknown'


def os_release_name(release):
    """'debian 12' to 'Debian 12', 'ubuntu 24.04' to 'Ubuntu 24.04'."""
    release = (release or '').strip()
    return ' '.join(word[:1].upper() + word[1:] for word in release.split()) if release else 'Unknown'


def module_name(key):
    """'input:DHT22' to ('Input', 'DHT22'); custom modules are counted together."""
    kind, _, name = key.partition(':')
    return MODULE_KINDS.get(kind, kind.capitalize()), 'Custom modules' if name == 'custom' else name
