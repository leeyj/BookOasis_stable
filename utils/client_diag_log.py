# -*- coding: utf-8 -*-
"""Viewer diagnostic log (3.2.3): layout snapshots that viewers send to logs/client_diag.log.

Off by default. An admin turns it on for 1h / 24h / 7d from Settings > General or the MCP tool
set_client_diag. The DB setting CLIENT_DIAG_UNTIL holds the expiry (epoch seconds); empty, garbage
or a past value means off, so no scheduler is needed to turn it off.

While off, /api/client-log writes nothing (any logged-in user used to be able to fill the main log).
The file is separate from media_server.log so a reporter can send it without paths or IPs from
the main log. Total size ≤ 10 MB (5 MB + 1 backup). Snapshots carry no book text, title or book id.
"""
import os
import time
import threading
import logging
from logging.handlers import RotatingFileHandler

SETTING_KEY = 'CLIENT_DIAG_UNTIL'
ALLOWED_HOURS = (1, 24, 168)
MAX_MESSAGE_CHARS = 4000
MAX_TAG_CHARS = 100
MAX_LINES_PER_MINUTE = 240  # per user; the client creates at most 120/min per tab
MAX_BYTES = 5 * 1024 * 1024
BACKUP_COUNT = 1
LOG_FILE_REL = 'logs/client_diag.log'

_BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_LOG_FILE = os.path.join(_BASE_DIR, 'logs', 'client_diag.log')

_CACHE_TTL_SEC = 5.0
_cache = {'until': 0, 'at': -1e9}
_cache_lock = threading.Lock()

_logger = None
_logger_lock = threading.Lock()

_rate = {}  # user -> [window_start, count, dropped]
_rate_lock = threading.Lock()


def _parse_until(raw):
    try:
        return max(0, int(float(str(raw).strip())))
    except (TypeError, ValueError, OverflowError):
        return 0


def _read_until(force=False):
    now = time.monotonic()
    with _cache_lock:
        if not force and now - _cache['at'] < _CACHE_TTL_SEC:
            return _cache['until']
    from services.settings_service import SettingsService
    until = _parse_until(SettingsService.get(SETTING_KEY, ''))
    with _cache_lock:
        _cache['until'] = until
        _cache['at'] = now
    return until


def is_enabled():
    return _read_until() > time.time()


def state(force=False):
    until = _read_until(force=force)
    remaining = max(0, int(until - time.time()))
    return {
        'enabled': remaining > 0,
        'until': until if remaining > 0 else 0,
        'remaining_sec': remaining,
        'file': LOG_FILE_REL,
    }


def enable(hours):
    try:
        hours = int(hours)
    except (TypeError, ValueError):
        raise ValueError('hours must be one of 1, 24, 168')
    if hours not in ALLOWED_HOURS:
        raise ValueError('hours must be one of 1, 24, 168')
    from services.settings_service import SettingsService
    SettingsService.set(SETTING_KEY, str(int(time.time()) + hours * 3600))
    return state(force=True)


def disable():
    from services.settings_service import SettingsService
    SettingsService.set(SETTING_KEY, '')
    return state(force=True)


def _get_logger():
    global _logger
    if _logger is not None:
        return _logger
    with _logger_lock:
        if _logger is None:
            os.makedirs(os.path.dirname(_LOG_FILE), exist_ok=True)
            logger = logging.getLogger('bookoasis.client_diag')
            logger.setLevel(logging.INFO)
            logger.propagate = False  # keep it out of media_server.log
            handler = RotatingFileHandler(_LOG_FILE, maxBytes=MAX_BYTES, backupCount=BACKUP_COUNT, encoding='utf-8')
            handler.setFormatter(logging.Formatter('%(message)s'))
            logger.addHandler(handler)
            _logger = logger
    return _logger


def _one_line(value, limit):
    text = str(value if value is not None else '').replace('\r', ' ').replace('\n', ' ')
    if len(text) > limit:
        text = text[:limit] + '…(truncated)'
    return text


def _take_rate(user_key):
    """Returns (allowed, dropped_before). dropped_before = lines dropped in the previous window."""
    now = time.monotonic()
    with _rate_lock:
        entry = _rate.get(user_key)
        if entry is None or now - entry[0] >= 60:
            dropped = entry[2] if entry else 0
            entry = [now, 0, 0]
            _rate[user_key] = entry
        else:
            dropped = 0
        if entry[1] >= MAX_LINES_PER_MINUTE:
            entry[2] += 1
            return False, dropped
        entry[1] += 1
        return True, dropped


def format_line(user_id, tag, message):
    return '{} user={} tag={} {}'.format(
        time.strftime('%Y-%m-%d %H:%M:%S'),
        _one_line(user_id, 40),
        _one_line(tag, MAX_TAG_CHARS).replace(' ', '_') or 'client',
        _one_line(message, MAX_MESSAGE_CHARS),
    )


def write(user_id, tag, message):
    """Writes one line if the switch is on and the user is under the rate limit. Returns True if written."""
    if not is_enabled():
        return False
    allowed, dropped = _take_rate(str(user_id))
    try:
        logger = _get_logger()
        if dropped:
            logger.info(format_line(user_id, 'server-rate-limit', f'dropped={dropped}'))
        if not allowed:
            return False
        logger.info(format_line(user_id, tag, message))
        return True
    except Exception:
        return False  # the diagnostic log must never break a request


def reset():
    """Test helper: clears the setting cache and the rate limiter, and closes the file handler."""
    global _logger
    with _cache_lock:
        _cache['until'] = 0
        _cache['at'] = -1e9
    with _rate_lock:
        _rate.clear()
    with _logger_lock:
        if _logger is not None:
            for h in list(_logger.handlers):
                _logger.removeHandler(h)
                h.close()
        _logger = None
