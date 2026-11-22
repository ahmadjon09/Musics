"""Mini App backend (Starlette) — served under /miniapp in the same process.

A small ASGI application mounted by app.py onto the Gradio app:

    routes:  /, /static/*, /health, /api/*

All /api routes require a Telegram ``initData`` token (Authorization: tma …)
validated in miniapp/auth.py; admin routes also require the user id in
ADMIN_IDS. Static pages are public so the Space can render them for a quick
smoke test, but every useful endpoint is authenticated.

The server is deliberately boring: no build pipeline, no frontend framework —
one index.html + one app.js. The player is a real <audio> element streaming
from /api/tracks/{id}/stream (Telegram file_id proxy or fresh download).
"""

import asyncio
import json
import logging
import os
import re
import secrets
import time
from pathlib import Path

from starlette import status
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.responses import HTMLResponse, JSONResponse, Response, StreamingResponse
from starlette.routing import Route

from .auth import validate_init_data

log = logging.getLogger("musics.miniapp")

STATIC_DIR = Path(__file__).parent / "static"
INDEX_HTML = STATIC_DIR / "index.html"

MIME_MAP = {
    "html": "text/html; charset=utf-8",
    "css": "text/css; charset=utf-8",
    "js": "text/javascript; charset=utf-8",
    "svg": "image/svg+xml",
    "png": "image/png",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "webp": "image/webp",
    "ico": "image/x-icon",
    "woff2": "font/woff2",
}

AUDIO_STATUS = {"mp3": "audio/mpeg", "m4a": "audio/mp4", "mp4": "audio/mp4",
                "ogg": "audio/ogg", "oga": "audio/ogg", "wav": "audio/wav",
                "flac": "audio/flac", "aac": "audio/aac", "opus": "audio/opus"}

MAX_BROADCAST_CHARS = 1800
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "")  # optional extra gate


def _json(data, status_code=200, headers=None):
    return JSONResponse(data, status_code=status_code, headers=headers)


def _parse_range(header, total):
    """Parse a single-range header against `total`; return (start, end) or None."""
    if not header or not header.startswith("bytes="):
        return None
    try:
        part = header[len("bytes="):].split(",")[0].strip()
        if "-" not in part:
            return None
        a, b = part.split("-", 1)
        if a == "":
            # suffix range: last N bytes
            length = int(b)
            if length <= 0:
                return None
            start = max(0, total - length)
            end = total - 1
        else:
            start = int(a)
            end = int(b) if b else total - 1
        end = min(end, total - 1)
        if start < 0 or end < start or start >= total:
            return None
        return start, end
    except (ValueError, TypeError):
        return None


def _ext_from_name(name):
    if not name:
        return ""
    base = name.split("?")[0].rsplit("/", 1)[-1]
    ext = base.rsplit(".", 1)[-1].lower() if "." in base else ""
    return ext if ext in AUDIO_STATUS else ""


class MiniApp:
    def __init__(self, services):
        self.services = services

    # ---------- auth helpers ----------

    def _auth(self, request):
        auth = (request.headers.get("Authorization") or "").strip()
        m = re.match(r"^tma\s+(.+)$", auth, re.I | re.S)
        if not m:
            return None
        data = validate_init_data(m.group(1).strip(), self.services.bot_token)
        if not data:
            return None
        user = data.get("user")
        if not isinstance(user, dict) or not user.get("id"):
            return None
        return data

    def _require_user(self, request):
        data = self._auth(request)
        if data is None:
            return None, _json({"error": "unauthorized", "detail": "missing or invalid initData"},
                               status_code=401)
        return data, None

    def _require_admin(self, request):
        data = self._auth(request)
        if data is None:
            return None, _json({"error": "unauthorized", "detail": "missing or invalid initData"},
                               status_code=401)
        user_id = (data.get("user") or {}).get("id")
        if not user_id or not self.services.is_admin(user_id):
            return None, _json({"error": "forbidden", "detail": "admin only"},
                               status_code=403)
        return data, None

    # ---------- routes ----------

    async def health(self, request):
        return _json({"ok": True, "service": "miniapp", "ts": time.time()})

    async def index(self, request):
        try:
            html = INDEX_HTML.read_text(encoding="utf-8")
        except Exception:
            html = "<html><body><h1>Mini App unavailable</h1></body></html>"
        return HTMLResponse(html, headers={"Cache-Control": "no-cache"})

    async def static(self, request):
        path_param = request.path_params.get("path", "")
        # Path traversal guard: only plain relative paths under static/
        if not path_param or ".." in path_param.split("/"):
            return _json({"error": "not found"}, status_code=404)
        file_path = (STATIC_DIR / path_param).resolve()
        try:
            file_path.relative_to(STATIC_DIR.resolve())
        except ValueError:
            return _json({"error": "not found"}, status_code=404)
        if not file_path.is_file():
            return _json({"error": "not found"}, status_code=404)
        ext = file_path.suffix.lstrip(".").lower()
        media_type = MIME_MAP.get(ext, "application/octet-stream")
        body = await asyncio.to_thread(file_path.read_bytes)
        cache = "no-cache" if ext == "html" else "public, max-age=300"
        return Response(body, media_type=media_type,
                        headers={"Cache-Control": cache})

    async def bootstrap(self, request):
        data, err = self._require_user(request)
        if err:
            return err
        user = data.get("user") or {}
        user_id = user.get("id")
        admin = bool(user_id and self.services.is_admin(user_id))
        return _json({
            "bot_username": self.services.bot_username,
            "user": user,
            "admin": admin,
            "maintenance": self.services.maintenance(),
            "history": self.services.history(8),
            "search_count": self.services.status_snapshot().get("searches_total"),
        })

    async def search(self, request):
        data, err = self._require_user(request)
        if err:
            return err
        q = (request.query_params.get("q") or "").strip()
        try:
            limit = min(30, max(1, int(request.query_params.get("limit", "20"))))
        except ValueError:
            limit = 20
        if len(q) < 2:
            return _json({"error": "short query", "tracks": []}, status_code=400)
        tracks = await asyncio.to_thread(self.services.search, q, limit)
        return _json({"query": q, "tracks": tracks})

    async def track_detail(self, request):
        data, err = self._require_user(request)
        if err:
            return err
        tid = request.path_params["tid"]
        track = await asyncio.to_thread(self.services.get_track, tid)
        if not track:
            return _json({"error": "not found"}, status_code=404)
        return _json({"track": track})

    async def track_stream(self, request):
        data, err = self._require_user(request)
        if err:
            return err
        tid = request.path_params["tid"]
        try:
            payload = await asyncio.to_thread(self.services.stream_track, tid)
        except Exception as e:
            log.info("stream_track(%s) failed: %s", tid, e)
            return _json({"error": "track unavailable"}, status_code=404)
        if not payload:
            return _json({"error": "track unavailable"}, status_code=404)
        data_bytes, ext, name = payload["data"], payload["ext"], payload.get("name") or "track"
        total = len(data_bytes)
        if total == 0:
            return _json({"error": "track unavailable"}, status_code=404)
        media_type = AUDIO_STATUS.get(ext, "application/octet-stream")
        range_header = request.headers.get("Range", "")
        parsed = _parse_range(range_header, total)
        headers = {
            "Accept-Ranges": "bytes",
            "Content-Type": media_type,
            "Content-Disposition": f'inline; filename="{name}"',
            "Cache-Control": "private, max-age=60",
        }
        if parsed:
            start, end = parsed
            length = end - start + 1
            headers["Content-Range"] = f"bytes {start}-{end}/{total}"
            headers["Content-Length"] = str(length)

            async def range_stream():
                yield data_bytes[start:end + 1]

            return StreamingResponse(range_stream(), status_code=206, headers=headers)
        headers["Content-Length"] = str(total)

        async def full_stream():
            yield data_bytes

        return StreamingResponse(full_stream(), status_code=200, headers=headers)

    async def history(self, request):
        data, err = self._require_user(request)
        if err:
            return err
        try:
            limit = min(50, max(1, int(request.query_params.get("limit", "20"))))
        except ValueError:
            limit = 20
        return _json({"tracks": self.services.history(limit)})

    # ---------- admin routes ----------

    async def admin_status(self, request):
        data, err = self._require_admin(request)
        if err:
            return err
        snap = await asyncio.to_thread(self.services.status_snapshot)
        cache = self.services.cache_stats()
        return _json({
            "status": snap,
            "cache": cache,
            "maintenance": self.services.maintenance(),
            "users": self.services.user_count(),
            "bot_username": self.services.bot_username,
        })

    async def admin_logs(self, request):
        data, err = self._require_admin(request)
        if err:
            return err
        try:
            n = min(200, max(1, int(request.query_params.get("n", "80"))))
        except ValueError:
            n = 80
        return _json({"logs": self.services.recent_logs(n)})

    async def admin_maintenance(self, request):
        data, err = self._require_admin(request)
        if err:
            return err
        try:
            body = await request.json()
            enabled = bool(body.get("enabled"))
        except Exception:
            enabled = None
        if enabled is None:
            return _json({"error": "bad body"}, status_code=400)
        self.services.set_maintenance(enabled)
        return _json({"maintenance": self.services.maintenance()})

    async def admin_broadcast(self, request):
        data, err = self._require_admin(request)
        if err:
            return err
        try:
            body = await request.json()
            text = (body.get("text") or "").strip()
        except Exception:
            return _json({"error": "bad body"}, status_code=400)
        if not text:
            return _json({"error": "empty text"}, status_code=400)
        if len(text) > MAX_BROADCAST_CHARS:
            return _json({"error": "text too long"}, status_code=400)
        result = await asyncio.to_thread(self.services.broadcast, text)
        return _json({"result": result})

    async def admin_cache_clear(self, request):
        data, err = self._require_admin(request)
        if err:
            return err
        try:
            body = await request.json()
            scope = (body.get("scope") or "search").strip().lower()
            confirm = body.get("confirm")
        except Exception:
            scope = "search"
            confirm = None
        if scope == "all" and confirm != "all":
            return _json({"error": "confirm=all required for full clear"}, status_code=400)
        if scope not in ("search", "all"):
            return _json({"error": "invalid scope"}, status_code=400)
        result = await asyncio.to_thread(self.services.cache_clear, scope)
        return _json({"scope": scope, "result": result})

    def build(self):
        routes = [
            Route("/health", self.health, methods=["GET"]),
            Route("/", self.index, methods=["GET"]),
            Route("/static/{path:path}", self.static, methods=["GET"]),
            Route("/api/bootstrap", self.bootstrap, methods=["GET", "POST"]),
            Route("/api/search", self.search, methods=["GET"]),
            Route("/api/history", self.history, methods=["GET"]),
            Route("/api/tracks/{tid:path}/stream", self.track_stream, methods=["GET"]),
            Route("/api/tracks/{tid:path}", self.track_detail, methods=["GET"]),
            Route("/api/admin/status", self.admin_status, methods=["GET"]),
            Route("/api/admin/logs", self.admin_logs, methods=["GET"]),
            Route("/api/admin/maintenance", self.admin_maintenance, methods=["POST"]),
            Route("/api/admin/broadcast", self.admin_broadcast, methods=["POST"]),
            Route("/api/admin/cache/clear", self.admin_cache_clear, methods=["POST"]),
        ]
        app = Starlette(routes=routes, middleware=[
            Middleware(_SecurityHeaders),
        ])
        return app


class _SecurityHeaders:
    """Baseline security headers without breaking Telegram iframe embedding."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            async def send_wrapper(message):
                if message["type"] == "http.response.start":
                    headers = list(message.get("headers", []))

                    def has_header(name):
                        return any(h[0] == name.lower().encode() for h in headers)

                    if not has_header("x-content-type-options"):
                        headers.append((b"x-content-type-options", b"nosniff"))
                    if not has_header("referrer-policy"):
                        headers.append((b"referrer-policy", b"same-origin"))
                    message["headers"] = headers
                await send(message)

            await self.app(scope, receive, send_wrapper)
        else:
            await self.app(scope, receive, send)


def build_miniapp_app(services):
    """Build the Mini App ASGI app. `services` is a duck-typed service bag."""
    return MiniApp(services).build()
