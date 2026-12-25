# -*- coding: utf-8 -*-
"""Log one [PAGE-FAIL] line when a comic page cannot be served.

Page requests are GETs, so [API-FAIL] skips them, and a fast 400 is not in request_debug.log either.
A wrong books.total_pages makes the viewer ask for pages past the end; the stored and real counts
side by side show that at a glance. The viewer retries every page, so each book logs once per interval.
"""
import threading
import time

LOG_INTERVAL_SEC = 600
_MAX_TRACKED = 1000
_last_logged = {}
_lock = threading.Lock()


def reset():
    with _lock:
        _last_logged.clear()


def _should_log(key):
    now = time.monotonic()
    with _lock:
        last = _last_logged.get(key)
        if last is not None and now - last < LOG_INTERVAL_SEC:
            return False
        if len(_last_logged) >= _MAX_TRACKED:
            _last_logged.clear()
        _last_logged[key] = now
        return True


def _known_page_count(file_path):
    """Real page count if an earlier page already listed the file. Never opens the file."""
    import os
    from api.cache import disk_cache_manager, namelist_cache
    if file_path.lower().endswith('.imgdir'):
        keys = [f"imgdir:{os.path.dirname(file_path)}"]
    else:
        keys = [disk_cache_manager.get_local_path(file_path), file_path]
    for key in keys:
        names = namelist_cache.get(key)
        if names is not None:
            return len(names)
    return None


def log_page_failure(db_type, book_id, page_idx, file_path):
    """Never raises: the caller still has to answer the request."""
    try:
        if not _should_log((db_type, str(book_id))):
            return
        from repositories.book_repository import BookRepository
        row = BookRepository.get_book_pages_and_path(db_type, book_id) or {}
        stored = row.get('total_pages')
        actual = _known_page_count(file_path)
        if actual is None:
            reason = 'unknown'
        else:
            reason = 'past_end' if page_idx >= actual else 'read_failed'
        print(f"[PAGE-FAIL] db={db_type} book={book_id} page_idx={page_idx} "
              f"stored_pages={'?' if stored is None else stored} "
              f"actual_pages={'?' if actual is None else actual} reason={reason}")
    except Exception as e:
        print(f"[PAGE-FAIL] logging failed for db={db_type} book={book_id}: {e}")
