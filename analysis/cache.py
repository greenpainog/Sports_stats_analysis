"""Results kept in memory until the database file changes (the daily update, an upload).

For work many pages repeat: replaying every game for the projections, ranking a whole league, a season's
table. What is kept is shared between requests, so callers must never change it.
"""
import os
import threading
from collections import OrderedDict

import database.db as db


def database_version():
    """Changes whenever a database file (the main one or the NBA's) is replaced or written."""
    return _file_version(db.DATABASE_FILE), _file_version(db.NBA_DATABASE_FILE)


def _file_version(path):
    try:
        stat = os.stat(path)
    except OSError:
        return (path, None, None)
    return (path, stat.st_mtime_ns, stat.st_size)


class Cache:
    """The `size` most recently used results. Two requests that need the same missing result make it once:
    the second waits for the first."""

    def __init__(self, size):
        self.size = size
        self._lock = threading.Lock()
        self._version = None
        self._items = OrderedDict()
        self._making = {}  # key -> the lock held while its result is made

    def get(self, key, make):
        version = database_version()
        with self._lock:
            if version != self._version:  # another database: nothing kept is true any more
                self._items.clear()
                self._making.clear()
                self._version = version
            if key in self._items:
                self._items.move_to_end(key)
                return self._items[key]
            making = self._making.setdefault(key, threading.RLock())
        with making:
            with self._lock:
                if key in self._items and self._version == version:
                    self._items.move_to_end(key)
                    return self._items[key]
            value = make()  # if this fails, nothing is kept and the next request tries again
            with self._lock:
                if self._version == version:
                    self._items[key] = value
                    self._making.pop(key, None)
                    while len(self._items) > self.size:
                        self._items.popitem(last=False)
            return value

    def clear(self):
        with self._lock:
            self._items.clear()
            self._making.clear()
            self._version = None
