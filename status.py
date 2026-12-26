"""Server/bot metrics for the admin panel.

A single module keeps counters (requests, downloads, queue depth, error rates)
and exposes host/process facts (CPU, RAM, uptime, threads) as a dict the
Mini App admin panel can render. Stdlib + psutil only.
"""

import atexit
import logging
import os
import threading
import time

try:
    import psutil
except ImportError:  # pragma: no cover - optional dependency
    psutil = None

log = logging.getLogger("musics.status")

_STARTED_AT = time.time()


# ---------- counters ----------

class _Counters:
    def __init__(self):
        self._lock = threading.Lock()
        self._data = {
            "requests_total": 0,
            "searches_total": 0,
            "tracks_downloaded": 0,
            "media_downloaded": 0,
            "errors_total": 0,
            "errors_last_hour": 0,
        }
        self._recent_errors = []  # (ts, kind)

    def add(self, key, n=1):
        with self._lock:
            self._data[key] = self._data.get(key, 0) + n

    def add_error(self, kind="unknown"):
        with self._lock:
            self._data["errors_total"] += 1
            now = time.time()
            self._recent_errors.append((now, kind))
            self._recent_errors = self._recent_errors[-200:]
            self._data["errors_last_hour"] = sum(
                1 for ts, _ in self._recent_errors if now - ts < 3600)

    def snapshot(self):
        with self._lock:
            return dict(self._data)

    def recent_errors(self, n=10):
        with self._lock:
            return [k for _, k in self._recent_errors[-n:]]

    def errors_per_minute(self, window=300):
        now = time.time()
        with self._lock:
            recent = [ts for ts, _ in self._recent_errors if now - ts < window]
            return round(len(recent) / (window / 60.0), 2)


_counters = _Counters()

add_request = lambda n=1: _counters.add("requests_total", n)
add_search = lambda n=1: _counters.add("searches_total", n)
add_track_download = lambda: _counters.add("tracks_downloaded")
add_media_download = lambda: _counters.add("media_downloaded")
add_error = _counters.add_error
errors_per_minute = _counters.errors_per_minute
recent_errors = _counters.recent_errors


# ---------- active job tracking ----------

class _JobTracker:
    def __init__(self):
        self._lock = threading.Lock()
        self._cur = 0
        self._peak = 0

    def inc(self):
        with self._lock:
            self._cur += 1
            self._peak = max(self._peak, self._cur)

    def dec(self):
        with self._lock:
            self._cur = max(0, self._cur - 1)

    def value(self):
        with self._lock:
            return self._cur, self._peak


_ACTIVE_JOBS = _JobTracker()


def active_jobs():
    cur, peak = _ACTIVE_JOBS.value()
    return {"current": cur, "peak": peak}


def job(fn):
    """Decorator counting active heavy jobs (downloads, searches)."""
    import functools

    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        _ACTIVE_JOBS.inc()
        try:
            return fn(*args, **kwargs)
        finally:
            _ACTIVE_JOBS.dec()

    return wrapper


def active_job_inc():
    _ACTIVE_JOBS.inc()


def active_job_dec():
    _ACTIVE_JOBS.dec()


# ---------- log ring buffer ----------

_LOG_RING = []
_LOG_LOCK = threading.Lock()
_LOG_MAX = 200


class LogCapture(logging.Handler):
    """Keeps recent log lines for the admin panel; no-op for normal deployments."""

    def emit(self, record):
        try:
            msg = record.getMessage()
            if not msg:
                return
            line = f"{time.strftime('%H:%M:%S', time.localtime(record.created))} [{record.levelname}] {msg}"
            with _LOG_LOCK:
                _LOG_RING.append(line)
                if len(_LOG_RING) > _LOG_MAX:
                    del _LOG_RING[: len(_LOG_RING) - _LOG_MAX]
        except Exception:
            pass


def attach_log_capture():
    root = logging.getLogger()
    if any(isinstance(h, LogCapture) for h in root.handlers):
        return
    handler = LogCapture()
    handler.setLevel(logging.INFO)
    root.addHandler(handler)


def recent_logs(n=60):
    with _LOG_LOCK:
        return list(_LOG_RING[-n:])


# ---------- snapshot ----------

def get_status_snapshot():
    """Full dashboard payload: host, process, counters."""
    data = _counters.snapshot()
    cpu = None
    mem_info = None
    threads = None
    try:
        if psutil:
            mem = psutil.virtual_memory()
            mem_info = {
                "total": mem.total,
                "used": mem.used,
                "percent": mem.percent,
            }
            cpu = psutil.cpu_percent(interval=0.05)
            threads = len(psutil.Process().threads())
        else:  # pragma: no cover
            pass
    except Exception:
        mem_info = None
    uptime = time.time() - _STARTED_AT
    if threads is None:
        try:
            threads = threading.active_count()
        except Exception:
            threads = None
    return {
        "uptime_seconds": round(uptime, 1),
        "started_at": _STARTED_AT,
        "cpu_percent": cpu,
        "memory": mem_info,
        "threads": threads,
        "python_pid": os.getpid(),
        "errors_per_minute": _counters.errors_per_minute(),
        **data,
    }


def snapshot_logs(n=60):
    return recent_logs(n)


def close():
    pass


atexit.register(close)
