"""yt-dlp client with the datacenter-IP workaround chain (2026 state).

What actually breaks YouTube from AWS/HF egress IPs, and what this module
does about each part (researched against the yt-dlp PO Token Guide, the
yt-dlp EJS wiki and the bgutil-ytdlp-pot-provider README):

1. JS challenges (nsig/SABR player JS) need an external JS runtime plus
   the yt-dlp-ejs solver scripts. `yt-dlp[default]` ships ejs; we enable
   deno (preferred, sandboxed) and node>=22 (nodejs-wheel on the Space):
   ``js_runtimes={"deno": {}, "node": {}}`` — yt-dlp uses what exists.
2. GVS/player PO Tokens are content-bound (per video/session), so a
   pasted static token is useless. Tokens come from a PO-token *provider
   plugin* (bgutil-ytdlp-pot-provider, installed via requirements) talking
   to a provider server (default http://127.0.0.1:4416, override with
   POT_PROVIDER_URL). app.py can spawn a local provider when
   BGUTIL_SERVER_CMD is set; an operator-run Docker provider on a VPS
   works too. A provider alone does NOT pass IP bot-checks.
3. The default player clients (visionos/web) can fail LOGIN_REQUIRED
   before the PO-token flow is even reached. The chain therefore starts
   with mweb,tv,web_safari,android_vr (tv/android_vr need no PO token,
   mweb/web_safari trigger the bgutil flow), then falls through to a
   no-PO-token client set, and finally to a no-cookies retry (a signed-in
   account can be put in a SABR-only experiment; anonymous often is not).
4. Datacenter IP bot-checks ("Sign in to confirm you're not a bot") are
   an IP-reputation wall: cookies (throwaway account, Netscape jar via
   YTDLP_COOKIE_FILE secret) and/or a non-datacenter proxy
   (YOUTUBE_PROXY, or the opt-in WARP egress in egress.py) are the only
   levers. Attempts try proxy first, then direct, and classify errors so
   permanent ones (DRM/region) fail fast instead of burning retries.
"""

import hashlib
import logging
import os
import shutil
import tempfile
from contextlib import contextmanager
from http.cookiejar import MozillaCookieJar
from urllib.parse import urlparse

import yt_dlp

from . import config
from .egress import WarpManager

log = logging.getLogger("kuyim.ytdlp")

WARP_MANAGER = WarpManager(enabled=config.WARP_ENABLED,
                           state_dir=os.getenv("WARP_STATE_DIR", "").strip() or None)

_ALT_CLIENTS = ["tv", "android_vr", "web_embedded"]


def start_warp():
    WARP_MANAGER.start()


def is_youtube_url(url):
    parsed = urlparse(url or "")
    host = (parsed.hostname or "").lower()
    domains = ("youtube.com", "youtu.be", "youtube-nocookie.com")
    return parsed.scheme in ("http", "https") and any(host == d or host.endswith("." + d) for d in domains)


def is_soundcloud_url(url):
    parsed = urlparse(url or "")
    host = (parsed.hostname or "").lower()
    return parsed.scheme in ("http", "https") and (host == "soundcloud.com" or host.endswith(".soundcloud.com"))


def youtube_proxy():
    """Explicit proxy secret wins; else the verified loopback WARP proxy."""
    return config.YOUTUBE_PROXY or WARP_MANAGER.proxy_url()


def youtube_egress_scope():
    proxy = youtube_proxy()
    return "proxy-" + hashlib.sha256(proxy.encode()).hexdigest()[:16] if proxy else "direct"


def youtube_cookie_scope():
    if not config.YTDLP_COOKIE_FILE:
        return "guest"
    if any(c in config.YTDLP_COOKIE_FILE for c in "\r\n\t"):
        identity = "inline:" + config.YTDLP_COOKIE_FILE
    else:
        try:
            stat = os.stat(config.YTDLP_COOKIE_FILE)
            identity = f"{config.YTDLP_COOKIE_FILE}:{stat.st_ino}:{stat.st_size}:{stat.st_mtime_ns}"
        except (OSError, ValueError):
            identity = f"{config.YTDLP_COOKIE_FILE}:missing"
    return hashlib.sha256(identity.encode()).hexdigest()[:16]


class _QuietLogger:
    """yt-dlp may include proxy URLs in diagnostics — never emit them."""

    def debug(self, message):
        pass

    def warning(self, message):
        pass

    def error(self, message):
        pass


_QUIET = _QuietLogger()


def classify_error(error):
    """-> 'drm' | 'region' | 'unavailable' | 'botcheck' | 'pot' | 'transient'."""
    if getattr(error, "key", None) in ("err_drm", "err_region"):
        return "drm" if error.key == "err_drm" else "region"
    text = str(error).lower()
    if "drm" in text and ("protect" in text or "encrypt" in text):
        return "drm"
    if any(p in text for p in (
            "geo restrict", "geo-restrict", "georestrict", "not available in your country",
            "not available in this country", "not available in your region",
            "not available in your location", "blocked in your country",
            "not available from your location")):
        return "region"
    if "sign in to confirm" in text or "not a bot" in text or "login_required" in text.replace(" ", "_"):
        return "botcheck"
    if "po token" in text or "pot" in text and "provider" in text:
        return "pot"
    if "403" in text or "forbidden" in text:
        return "pot"  # GVS 403 usually = missing/wrong PO token or SABR-only formats
    if any(p in text for p in ("sabr", "only a preview", "this track is not available",
                                "this video is unavailable", "video unavailable")):
        return "unavailable"
    return "transient"


class _Attempt:
    __slots__ = ("label", "proxy", "cookies", "clients")

    def __init__(self, label, proxy, cookies, clients):
        self.label = label
        self.proxy = proxy          # None = omit option, "" = force direct
        self.cookies = cookies
        self.clients = clients


def _attempts(url):
    if not is_youtube_url(url):
        return [_Attempt("direct", None, True, [])]
    primary = list(config.YT_PLAYER_CLIENTS) or ["mweb", "tv", "web_safari", "android_vr"]
    proxy = youtube_proxy()
    attempts = []
    if proxy:
        attempts.append(_Attempt("proxy+cookies", proxy, True, primary))
        attempts.append(_Attempt("direct+cookies", "", True, primary))
    else:
        attempts.append(_Attempt("direct+cookies", None, True, primary))
    attempts.append(_Attempt("direct+no-po-clients", "" if proxy else None, True, list(_ALT_CLIENTS)))
    # A signed-in account can sit in a SABR-only experiment; retry anonymous.
    attempts.append(_Attempt("direct+nocookies", "" if proxy else None, False, primary))
    return attempts


def _extractor_args(attempt, url):
    args = {}
    if is_youtube_url(url) and attempt.clients:
        args["youtube"] = {"player_client": list(attempt.clients)}
        if config.POT_PROVIDER_URL:
            args["youtubepot-bgutilhttp"] = {"base_url": [config.POT_PROVIDER_URL]}
    return args


@contextmanager
def _cookie_options(url, options, use_cookies, sc_cookies):
    """Yield options with a private cookie jar copy (never mutate the secret).

    sc_cookies: dict name->value for SoundCloud OAuth (see soundcloud.py);
    the general YTDLP_COOKIE_FILE jar is used everywhere else.
    """
    if not use_cookies:
        yield options
        return
    if is_soundcloud_url(url) and sc_cookies:
        base = "/dev/shm" if os.access("/dev/shm", os.W_OK) else None
        with tempfile.TemporaryDirectory(prefix="sc-cookies-", dir=base) as d:
            path = os.path.join(d, "cookies.txt")
            jar = MozillaCookieJar(path)
            from http.cookiejar import Cookie
            for name, value in sc_cookies.items():
                jar.set_cookie(Cookie(
                    version=0, name=name, value=value, port=None, port_specified=False,
                    domain=".soundcloud.com", domain_specified=True, domain_initial_dot=True,
                    path="/", path_specified=True, secure=True, expires=None, discard=True,
                    comment=None, comment_url=None, rest={}, rfc2109=False))
            jar.save(ignore_discard=True, ignore_expires=True)
            os.chmod(path, 0o600)
            yield {**options, "cookiefile": path}
        return
    if not config.YTDLP_COOKIE_FILE:
        yield options
        return
    base = "/dev/shm" if os.access("/dev/shm", os.W_OK) else None
    with tempfile.TemporaryDirectory(prefix="ytdlp-cookies-", dir=base) as d:
        path = os.path.join(d, "cookies.txt")
        try:
            src = config.YTDLP_COOKIE_FILE
            if any(c in src for c in "\r\n\t"):
                with open(path, "w", encoding="utf-8") as f:
                    if not src.startswith(("# Netscape HTTP Cookie File", "# HTTP Cookie File")):
                        f.write("# Netscape HTTP Cookie File\n")
                    f.write(src)
                    if not src.endswith(("\r", "\n")):
                        f.write("\n")
            else:
                shutil.copyfile(src, path)
            os.chmod(path, 0o600)
        except (OSError, ValueError):
            # Never include the configured value in logs/tracebacks.
            log.warning("YTDLP_COOKIE_FILE unavailable; continuing without cookies")
            yield options
        else:
            yield {**options, "cookiefile": path}


def build_options(url, base_options, attempt, sc_cookies=None):
    """Merge one attempt (proxy/clients/PO/EJS) into yt-dlp options."""
    opts = dict(base_options)
    opts.setdefault("js_runtimes", {"deno": {}, "node": {}})
    remote = os.getenv("YTDLP_REMOTE_COMPONENTS", "").strip()
    if remote:
        opts["remote_components"] = [c.strip() for c in remote.split(",") if c.strip()]
    extractor_args = _extractor_args(attempt, url)
    if extractor_args:
        merged = dict(opts.get("extractor_args") or {})
        for key, value in extractor_args.items():
            merged[key] = {**value, **(merged.get(key) or {})} if key in merged else value
            merged[key].setdefault("player_client" if key == "youtube" else "base_url",
                                   value.get("player_client") or value.get("base_url"))
            # attempt values win for the keys this client manages
            merged[key].update(value)
        opts["extractor_args"] = merged
    if attempt.proxy is not None:
        opts["proxy"] = attempt.proxy
    if attempt.proxy:
        opts["logger"] = _QUIET
    return opts


def run_with_attempts(url, fn, *, sc_cookies=None):
    """Run fn(options)->T across the YouTube attempt chain.

    Permanent failures (DRM/region) stop immediately; bot-check/PO/403 and
    transient failures fall through to the next attempt (next client set,
    next route, cookies off). Re-raises the last error when exhausted.
    """
    attempts = _attempts(url)
    last_error = None
    for attempt in attempts:
        if last_error is not None:
            log.info("yt-dlp attempt %s (%s)", attempt.label, classify_error(last_error))
        try:
            return fn(attempt)
        except Exception as error:
            last_error = error
            reason = classify_error(error)
            if reason in ("drm", "region"):
                raise
            if isinstance(error, KeyboardInterrupt):
                raise
    raise last_error


@contextmanager
def open_ydl(url, base_options, attempt, sc_cookies=None):
    """Context manager yielding a YoutubeDL for one attempt."""
    opts = build_options(url, base_options, attempt, sc_cookies)
    with _cookie_options(url, opts, attempt.cookies, sc_cookies or {}) as cookie_opts:
        with yt_dlp.YoutubeDL(cookie_opts) as ydl:
            yield ydl


def js_runtime_status():
    return {
        "deno": bool(shutil.which("deno")),
        "node": bool(shutil.which("node")),
        "yt_dlp": yt_dlp.version.__version__,
    }
