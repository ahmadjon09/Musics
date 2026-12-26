"""Mini App package — Telegram Web App + admin panel.

Import ``build_miniapp_app(services)`` from here and mount it on the app's
HTTP server. ``services`` is a duck-typed object built by app.py exposing:

    bot_token: str
    bot_username: str
    is_admin(user_id) -> bool
    maintenance() -> bool
    set_maintenance(on: bool) -> None
    search(query, limit) -> list[dict]
    get_track(tid) -> dict | None
    history(limit) -> list[dict]
    stream_track(tid) -> {"data": bytes, "ext": str, "name": str}
    status_snapshot() -> dict
    cache_stats() -> dict
    user_count() -> int
    broadcast(text) -> {"sent": int, "failed": int}
    cache_clear(scope) -> {"deleted": int}
    recent_logs(n) -> list[str]
"""

from .server import build_miniapp_app
from .auth import validate_init_data

__all__ = ["build_miniapp_app", "validate_init_data"]


def parse_admin_ids(raw):
    """Parse ADMIN_IDS (comma/space separated list of Telegram user ids)."""
    out = set()
    for part in (raw or "").replace(";", " ").replace(",", " ").split():
        part = part.strip()
        if part.isdigit():
            out.add(int(part))
    return out
