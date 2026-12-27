"""Results kept in memory until the database file changes (the daily update, an upload).

For work many pages repeat: replaying every game for the projections, ranking a whole league, a season's
table. What is kept is shared between requests, so callers must never change it.
"""
import os
import threading
from collections import OrderedDict
from contextlib import contextmanager

import database.db as db

_same_games = {}  # path -> (a file's state after a write that touched no game, the state its results were made in)


def database_version():
    """Changes whenever a database file (the main one or the NBA's) is replaced or written."""
    return _file_version(db.DATABASE_FILE), _file_version(db.NBA_DATABASE_FILE)


def _state(path):
    try:
        stat = os.stat(path)
    except OSError:
        return (path, None, None)
    return (path, stat.st_mtime_ns, stat.st_size)


def _file_version(path):
    state = _state(path)
    after, made_in = _same_games.get(path, (None, None))
    return made_in if state == after else state


@contextmanager
def keeping_results(path):
    """Around a write that changes nothing the kept results are made from (an injury report): they stay, instead
    of every model being worked out again (half a minute for the NBA)."""
    made_in = _file_version(path)
    yield
    _same_games[path] = (_state(path), made_in)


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
