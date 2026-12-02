"""Validate user parameters before creating jobs or downloading files."""
import math
import re
from pathlib import PurePosixPath


def timestamp(value, positive=False):
    if not re.fullmatch(r'\d+(?::[0-5]?\d){0,2}(?:\.\d+)?', value):
        raise ValueError('Use seconds, MM:SS or HH:MM:SS (for example 10 or 00:00:10).')
    seconds = 0.0
    for part in value.split(':'):
        seconds = seconds * 60 + float(part)
    if not math.isfinite(seconds) or seconds > 7 * 86400 or (positive and seconds <= 0):
        raise ValueError('Use a valid time up to 7 days; duration must be greater than zero.')
    return str(seconds)


def safe_filename(value):
    if (not value or len(value.encode()) > 180 or value in ('.', '..')
            or '/' in value or '\\' in value or any(ord(c) < 32 for c in value)
            or value.startswith('-')):
        raise ValueError('Use a filename up to 180 bytes, without slashes or control characters.')
    return value


def telegram_text(value, limit):
    """Fit Telegram text limits without splitting a UTF-16 surrogate pair."""
    return value.encode('utf-16-le')[:limit * 2].decode('utf-16-le', errors='ignore')


def archive_member(name, root):
    path = PurePosixPath(name.replace('\\', '/'))
    if path.is_absolute() or '..' in path.parts or ':' in name:
        raise ValueError('This archive contains unsafe paths.')
    target = root.joinpath(*path.parts).resolve()
    if not target.is_relative_to(root.resolve()):
        raise ValueError('This archive contains unsafe paths.')
    return target
