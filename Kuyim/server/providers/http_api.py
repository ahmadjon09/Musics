"""HTTP API consumed by the tgcloud bot (mounted on the Gradio app).

    GET  /api/v1/health                       no auth (liveness + core mode)
    POST /api/v1/search          {query, limit}                Bearer
    POST /api/v1/tracks/register {track}                       Bearer
    POST /api/v1/stream          {sid|track, max_bytes}        Bearer -> audio bytes
    GET  /api/v1/s/{sid}?exp=&sig=                              HMAC-signed URL
    POST /api/v1/recognize       multipart file | {telegram_file_id}  Bearer
    POST /api/v1/lyrics          {artist, title, query}        Bearer
    POST /api/v1/related         {track}                       Bearer
    POST /api/v1/extract-audio   {url, max_bytes}              Bearer -> audio bytes
    POST /api/v1/extract-media   {url, max_items}              Bearer -> manifest
    GET  /api/v1/media/{token}?exp=&sig=                       HMAC-signed bytes
    POST /api/v1/playlist        {url, limit}                  Bearer -> tracks
    POST /api/v1/roundify        multipart file                Bearer -> mp4 bytes

Auth: Bearer KUYIM_API_TOKEN. If the token is not configured the API
answers 503 (except health) — a public Space must not become an open
download proxy. The signed /s/ route exists for Telegram inline mode,
where Telegram's servers fetch audio_url themselves and cannot send a
header: the signature covers (sid, expiry) with the same secret.

Tracks are registered server-side under an opaque sid so stream calls
stay small and bot payloads never carry provider secrets. The bot
stores only public tracks and re-registers after a Space restart
(register rehydrates SoundCloud tracks by id).
"""

import hashlib
import hmac
import logging
import secrets
import time
from urllib.parse import quote

import requests
from starlette.applications import Starlette
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from . import config
from . import core_bridge
from . import search as search_mod
from . import soundcloud as sc_mod
from .audio_dl import ProtectedTrackError, prepare_audio, extract_audio_from_url
from .cache_mem import CACHE
from .lyrics import fetch_lyrics
from .tracks import mark_unavailable, public_track, rehydrate
from . import ytdlp_client
from . import media_post
from .playlist import expand_playlist
from .roundify import round_video_bytes

log = logging.getLogger("kuyim.api")

_SID_TTL = 7 * 24 * 60 * 60
_MIME = {"mp3": "audio/mpeg", "m4a": "audio/mp4", "ogg": "audio/ogg"}
_MEDIA_MIME = {
    **_MIME,
    "mp4": "video/mp4", "mov": "video/quicktime", "webm": "video/webm",
    "m4v": "video/mp4", "mkv": "video/x-matroska",
    "jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png",
    "webp": "image/webp", "gif": "image/gif", "avif": "image/avif",
}


def _error(status, code, message):
    return JSONResponse({"error": code, "message": message}, status_code=status)


def _check_auth(request):
    """Returns an error Response, or None when the caller may proceed."""
    token = config.KUYIM_API_TOKEN
    if not token:
        return _error(503, "not_configured",
                      "KUYIM_API_TOKEN is not set on the Space; API is disabled")
    header = request.headers.get("authorization", "")
    given = header[7:].strip() if header.lower().startswith("bearer ") else ""
    if not given or not hmac.compare_digest(given, token):
        return _error(401, "unauthorized", "missing or invalid bearer token")
    return None


def sign_sid(sid, exp):
    mac = hmac.new(config.KUYIM_API_TOKEN.encode(), f"{sid}:{exp}".encode(), hashlib.sha256)
    return mac.hexdigest()[:32]


def verify_signed(sid, exp, sig):
    if not config.KUYIM_API_TOKEN:
        return False
    try:
        exp = int(exp)
    except (TypeError, ValueError):
        return False
    if exp < int(time.time()):
        return False
    return hmac.compare_digest(sig or "", sign_sid(sid, exp))


def signed_stream_url(base_url, sid, ttl_seconds=6 * 60 * 60):
    exp = int(time.time()) + ttl_seconds
    return f"{base_url.rstrip('/')}/api/v1/s/{sid}?exp={exp}&sig={sign_sid(sid, exp)}"


class TrackStore:
    """sid -> full track (in-memory TTL; bot re-registers on expiry)."""

    def register(self, track):
        sid = secrets.token_urlsafe(16)
        CACHE.set(f"sid:{sid}", dict(track), ttl=_SID_TTL)
        return sid

    def get(self, sid):
        return CACHE.get(f"sid:{sid}")

    def public_with_sid(self, track):
        sid = self.register(track)
        out = public_track(track)
        out["sid"] = sid
        # Relative signed URL path; the bot prepends its configured
        # SPACE_URL to form the absolute audio_url Telegram inline fetch
        # needs (it cannot send a Bearer header).
        if config.KUYIM_API_TOKEN:
            exp = int(time.time()) + 6 * 60 * 60
            out["stream_path"] = f"/api/v1/s/{sid}?exp={exp}&sig={sign_sid(sid, exp)}"
        return out


STORE = TrackStore()


class DefaultServices:
    """Real provider bindings (tests inject fakes with the same shape)."""

    def search(self, query, limit):
        return search_mod.search_tracks(query, limit)

    def recognize(self, data, limit=15):
        from .recognize import recognize_media
        return recognize_media(data, limit=limit)

    def prepare(self, track, max_bytes):
        return prepare_audio(track, max_bytes=max_bytes)

    def extract_audio(self, url, max_bytes):
        return extract_audio_from_url(url, max_bytes=max_bytes)

    def lyrics(self, artist, title, query):
        return fetch_lyrics(artist, title, query)

    def related(self, track, limit=20):
        return search_mod.related_tracks(track, limit)

    def rehydrate(self, track):
        return rehydrate(track, sc_mod)

    def extract_media_manifest(self, url, max_items=10):
        return media_post.extract_manifest(url, max_items=max_items)

    def media_bytes(self, token):
        item = media_post.MEDIA_STORE.get(token)
        if item is None:
            raise KeyError(token)
        return media_post.fetch_item_bytes(item)

    def playlist(self, url, limit):
        return expand_playlist(url, limit)

    def roundify(self, data):
        return round_video_bytes(data)


def _audio_response(data, ext, name, track_id=""):
    return Response(
        content=data,
        media_type=_MIME.get(ext, "application/octet-stream"),
        headers={
            "X-Kuyim-File-Name": quote(name, safe=""),
            "X-Kuyim-Ext": ext,
            "X-Kuyim-Track-Id": str(track_id or ""),
            "Content-Disposition": f'attachment; filename="{name}"',
        },
    )


def _resolve_track(payload):
    """track|sid payload -> full track dict or None (rehydrating if public)."""
    track = payload.get("track")
    sid = payload.get("sid")
    if sid:
        found = STORE.get(sid)
        if found is not None:
            return found
    if track:
        if track.get("transcodings") or track.get("source") == "youtube":
            return track
        return DefaultServices().rehydrate(track)
    return None


def make_app(services=None):
    svc = services or DefaultServices()

    async def health(request):
        runtimes = ytdlp_client.js_runtime_status()
        return JSONResponse({
            "ok": True,
            "core": core_bridge.core_mode(),
            "yt_dlp": runtimes["yt_dlp"],
            "js_runtimes": {"deno": runtimes["deno"], "node": runtimes["node"]},
            "pot_provider": bool(config.POT_PROVIDER_URL),
            "warp_enabled": config.WARP_ENABLED,
            "api_token_configured": bool(config.KUYIM_API_TOKEN),
            "cache_entries": CACHE.count(),
        })

    async def search(request):
        denied = _check_auth(request)
        if denied:
            return denied
        try:
            payload = await request.json()
            query = str(payload.get("query") or "").strip()
            limit = int(payload.get("limit") or config.SEARCH_LIMIT)
        except Exception:
            return _error(400, "bad_request", "expected JSON {query, limit}")
        if not query:
            return _error(400, "bad_request", "query is required")
        limit = max(1, min(50, limit))
        try:
            tracks = svc.search(query, limit)
        except Exception as e:
            log.warning("search failed (%s)", type(e).__name__)
            return _error(502, "search_failed", "Music search unavailable")
        return JSONResponse({"tracks": [STORE.public_with_sid(t) for t in tracks]})

    async def register(request):
        denied = _check_auth(request)
        if denied:
            return denied
        try:
            payload = await request.json()
            track = payload.get("track") or {}
        except Exception:
            return _error(400, "bad_request", "expected JSON {track}")
        if not track.get("id") and not track.get("url"):
            return _error(400, "bad_request", "track.id or track.url is required")
        full = track if (track.get("transcodings") or track.get("source") == "youtube") \
            else svc.rehydrate(track)
        sid = STORE.register(full)
        out = public_track(full)
        out["sid"] = sid
        return JSONResponse({"sid": sid, "track": out})

    async def _stream_track(full_track, max_bytes):
        try:
            data, ext, name = svc.prepare(full_track, max_bytes)
        except ProtectedTrackError as e:
            mark_unavailable(full_track)
            return _error(409, "unavailable", str(e) or "track unavailable")
        except Exception as e:
            log.warning("stream prepare failed (%s)", type(e).__name__)
            return _error(502, "stream_failed", "Could not fetch this track")
        return _audio_response(data, ext, name, full_track.get("id"))

    async def stream(request):
        denied = _check_auth(request)
        if denied:
            return denied
        try:
            payload = await request.json()
        except Exception:
            return _error(400, "bad_request", "expected JSON {sid|track, max_bytes}")
        full = _resolve_track(payload)
        if full is None:
            return _error(404, "unknown_track", "track not found; register it first")
        max_bytes = int(payload.get("max_bytes") or config.BOT_MAX_BYTES)
        max_bytes = max(5 * 1024 * 1024, min(config.MAX_UPLOAD_BYTES, max_bytes))
        return await _stream_track(full, max_bytes)

    async def signed_stream(request):
        sid = request.path_params["sid"]
        if not verify_signed(sid, request.query_params.get("exp"), request.query_params.get("sig")):
            # Bearer-authenticated clients may use the same path.
            denied = _check_auth(request)
            if denied:
                return denied
        full = STORE.get(sid)
        if full is None:
            return _error(404, "unknown_track", "track registration expired")
        return await _stream_track(full, config.BOT_MAX_BYTES)

    async def _telegram_file_bytes(file_id):
        base = config.TELEGRAM_API_URL
        if not base or not config.BOT_TOKEN:
            return None
        meta = requests.get(f"{base}/bot{config.BOT_TOKEN}/getFile",
                            params={"file_id": file_id}, timeout=20)
        meta.raise_for_status()
        file_path = meta.json()["result"]["file_path"]
        r = requests.get(f"{base}/file/bot{config.BOT_TOKEN}/{file_path}", timeout=60)
        r.raise_for_status()
        return r.content

    async def recognize(request):
        denied = _check_auth(request)
        if denied:
            return denied
        data = None
        content_type = request.headers.get("content-type", "")
        try:
            if "multipart/form-data" in content_type:
                form = await request.form()
                upload = form.get("file")
                if upload is not None:
                    data = await upload.read()
            else:
                payload = await request.json()
                file_id = payload.get("telegram_file_id")
                if file_id:
                    data = _telegram_file_bytes(file_id)
            limit = 15
        except Exception as e:
            log.warning("recognize input failed (%s)", type(e).__name__)
            return _error(400, "bad_request", "send multipart file=@… or {telegram_file_id}")
        if not data:
            return _error(400, "bad_request", "no file bytes received")
        try:
            result = svc.recognize(data, limit=limit)
        except ValueError as e:
            return _error(422, "too_short", str(e))
        except Exception as e:
            log.warning("recognize failed (%s)", type(e).__name__)
            return _error(502, "recognize_failed", "Recognition failed")
        return JSONResponse({
            "recognized": result.get("recognized"),
            "query": result.get("query"),
            "tracks": [STORE.public_with_sid(t) for t in result.get("tracks") or []],
        })

    async def lyrics(request):
        denied = _check_auth(request)
        if denied:
            return denied
        try:
            payload = await request.json()
        except Exception:
            return _error(400, "bad_request", "expected JSON {artist, title, query}")
        try:
            found = svc.lyrics(str(payload.get("artist") or ""), str(payload.get("title") or ""),
                               str(payload.get("query") or ""))
        except Exception as e:
            log.warning("lyrics failed (%s)", type(e).__name__)
            return _error(502, "lyrics_failed", "Lyrics lookup failed")
        return JSONResponse({"found": list(found) if found else None})

    async def related(request):
        denied = _check_auth(request)
        if denied:
            return denied
        try:
            payload = await request.json()
            track = payload.get("track") or {}
            limit = int(payload.get("limit") or 20)
        except Exception:
            return _error(400, "bad_request", "expected JSON {track, limit}")
        full = track if (track.get("transcodings") or track.get("source") == "youtube") \
            else svc.rehydrate(track)
        try:
            tracks = svc.related(full, limit=max(1, min(50, limit)))
        except Exception as e:
            log.warning("related failed (%s)", type(e).__name__)
            return _error(502, "related_failed", "Could not load similar tracks")
        return JSONResponse({"tracks": [STORE.public_with_sid(t) for t in tracks]})

    async def track_by_id(request):
        denied = _check_auth(request)
        if denied:
            return denied
        try:
            payload = await request.json()
            source = str(payload.get("source") or "")
            track_id = str(payload.get("id") or "")
        except Exception:
            return _error(400, "bad_request", "expected JSON {source, id}")
        try:
            full = svc.track_by_id(source, track_id)
        except Exception as e:
            log.warning("track_by_id failed (%s)", type(e).__name__)
            return _error(502, "lookup_failed", "Track lookup failed")
        if not full:
            return _error(404, "unknown_track", "track not found")
        return JSONResponse({"track": STORE.public_with_sid(full)})

    async def extract_audio(request):
        denied = _check_auth(request)
        if denied:
            return denied
        try:
            payload = await request.json()
            url = str(payload.get("url") or "").strip()
            max_bytes = int(payload.get("max_bytes") or config.BOT_MAX_BYTES)
        except Exception:
            return _error(400, "bad_request", "expected JSON {url, max_bytes}")
        if not url.startswith(("http://", "https://")):
            return _error(400, "bad_request", "url is required")
        max_bytes = max(5 * 1024 * 1024, min(config.MAX_UPLOAD_BYTES, max_bytes))
        try:
            data, ext = svc.extract_audio(url, max_bytes)
        except ProtectedTrackError as e:
            return _error(409, "unavailable", str(e) or "media unavailable")
        except Exception as e:
            log.warning("extract-audio failed (%s)", type(e).__name__)
            return _error(502, "extract_failed", "Could not extract audio from this link")
        return _audio_response(data, ext, f"audio.{ext}", "")

    async def extract_media(request):
        denied = _check_auth(request)
        if denied:
            return denied
        try:
            payload = await request.json()
            url = str(payload.get("url") or "").strip()
            max_items = int(payload.get("max_items") or 10)
        except Exception:
            return _error(400, "bad_request", "expected JSON {url, max_items}")
        if not url.startswith(("http://", "https://")):
            return _error(400, "bad_request", "url is required")
        max_items = max(1, min(10, max_items))
        try:
            manifest = svc.extract_media_manifest(url, max_items=max_items)
        except ValueError as e:
            return _error(422, "no_media", str(e) or "no media found at this link")
        except Exception as e:
            log.warning("extract-media failed (%s)", type(e).__name__)
            return _error(502, "media_failed", "Could not read this link")
        exp = int(time.time()) + 3600
        items = []
        for item in manifest.get("items") or []:
            token = media_post.MEDIA_STORE.register(item)
            public = {
                "kind": item.get("kind"),
                "ext": item.get("ext"),
                "name": item.get("name"),
                "width": item.get("width"),
                "height": item.get("height"),
                "duration": item.get("duration"),
                "filesize": item.get("filesize"),
            }
            if config.KUYIM_API_TOKEN:
                public["stream_path"] = (
                    f"/api/v1/media/{token}?exp={exp}&sig={sign_sid(token, exp)}")
            items.append(public)
        return JSONResponse({"title": manifest.get("title") or "", "items": items})

    async def media_stream(request):
        token = request.path_params["token"]
        if not verify_signed(token, request.query_params.get("exp"),
                              request.query_params.get("sig")):
            denied = _check_auth(request)
            if denied:
                return denied
        try:
            data, ext, name = svc.media_bytes(token)
        except KeyError:
            return _error(404, "media_expired", "media registration expired")
        except Exception as e:
            log.warning("media bytes failed (%s)", type(e).__name__)
            return _error(502, "media_failed", "Could not fetch this media")
        return Response(
            content=data,
            media_type=_MEDIA_MIME.get(ext, "application/octet-stream"),
            headers={
                "X-Kuyim-File-Name": quote(name or f"media.{ext}", safe=""),
                "X-Kuyim-Ext": ext,
                "Content-Disposition": f'inline; filename="{name or "media." + ext}"',
            },
        )

    async def playlist(request):
        denied = _check_auth(request)
        if denied:
            return denied
        try:
            payload = await request.json()
            url = str(payload.get("url") or "").strip()
            limit = int(payload.get("limit") or 30)
        except Exception:
            return _error(400, "bad_request", "expected JSON {url, limit}")
        if not url.startswith(("http://", "https://")):
            return _error(400, "bad_request", "url is required")
        limit = max(1, min(50, limit))
        try:
            title, tracks = svc.playlist(url, limit)
        except ValueError as e:
            return _error(422, "no_tracks", str(e) or "no playable tracks found")
        except Exception as e:
            log.warning("playlist failed (%s)", type(e).__name__)
            return _error(502, "playlist_failed", "Could not read this playlist")
        return JSONResponse({
            "title": title,
            "tracks": [STORE.public_with_sid(t) for t in tracks],
        })

    async def roundify(request):
        denied = _check_auth(request)
        if denied:
            return denied
        data = None
        try:
            form = await request.form()
            upload = form.get("file")
            if upload is not None:
                data = await upload.read()
        except Exception as e:
            log.warning("roundify input failed (%s)", type(e).__name__)
            return _error(400, "bad_request", "send multipart file=@video")
        if not data:
            return _error(400, "bad_request", "no file bytes received")
        try:
            out, info = svc.roundify(data)
        except ValueError as e:
            return _error(422, "not_video", str(e) or "not a video file")
        except Exception as e:
            log.warning("roundify failed (%s)", type(e).__name__)
            return _error(502, "roundify_failed", "Could not convert this video")
        return Response(
            content=out,
            media_type="video/mp4",
            headers={
                "X-Kuyim-Duration": str(info.get("duration") or 0),
                "X-Kuyim-Width": str(info.get("width") or 0),
                "X-Kuyim-Height": str(info.get("height") or 0),
                "Content-Disposition": 'inline; filename="round.mp4"',
            },
        )


    # Mounted by app.py under "/api" on the Gradio app, so the public
    # paths are /api/v1/... (see module docstring).
    routes = [
        Route("/v1/health", health, methods=["GET"]),
        Route("/v1/search", search, methods=["POST"]),
        Route("/v1/tracks/register", register, methods=["POST"]),
        Route("/v1/stream", stream, methods=["POST"]),
        Route("/v1/s/{sid}", signed_stream, methods=["GET"]),
        Route("/v1/recognize", recognize, methods=["POST"]),
        Route("/v1/lyrics", lyrics, methods=["POST"]),
        Route("/v1/related", related, methods=["POST"]),
        Route("/v1/tracks/by-id", track_by_id, methods=["POST"]),
        Route("/v1/extract-audio", extract_audio, methods=["POST"]),
        Route("/v1/extract-media", extract_media, methods=["POST"]),
        Route("/v1/media/{token}", media_stream, methods=["GET"]),
        Route("/v1/playlist", playlist, methods=["POST"]),
        Route("/v1/roundify", roundify, methods=["POST"]),
    ]
    return Starlette(routes=routes)


# Mounted by app.py onto the Gradio ASGI app (same pattern as the legacy
# miniapp mount: demo.app.mount("/api", make_app()) after launch).
def build_app(services=None):
    return make_app(services)
