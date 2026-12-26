"""Thread-safe in-memory TTL cache for the Space process.

The legacy bot persisted this cache in SQLite/Postgres because the *bot*
lived in the same process. In Kuyim the bot (tgcloud) owns persistent
state; the server cache is a hot-path accelerator only (search results,
unavailable markers, SoundCloud client_id, track registry by sid), so a
Space restart losing it is acceptable and by design.
"""

import threading
import time


class TTLCache:
    def __init__(self, max_entries=8192):
        self._data = {}  # key -> (value, expires_at | None)
        self._lock = threading.Lock()
        self._max = max_entries

    def get(self, key, ttl=None):
        now = time.monotonic()
        with self._lock:
            item = self._data.get(key)
            if item is None:
                return None
            value, expires = item
            if expires is not None and expires <= now:
                del self._data[key]
                return None
            return value

    def set(self, key, value, ttl=None):
        expires = None if ttl is None else time.monotonic() + ttl
        with self._lock:
            if len(self._data) >= self._max and key not in self._data:
                # Evict oldest-inserted entries (dict preserves order).
                for old in list(self._data)[:256]:
                    del self._data[old]
            self._data[key] = (value, expires)

    def delete(self, key):
        with self._lock:
            self._data.pop(key, None)

    def count(self):
        with self._lock:
            return len(self._data)


CACHE = TTLCache()
