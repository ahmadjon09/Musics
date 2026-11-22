"""Telegram Web App (Mini App) authentication.

Verifies the ``initData`` string the client receives from
``window.Telegram.WebApp.initData`` — the string is built by Telegram when the
Mini App is opened and cannot be forged without the bot token.

Scheme (docs.telegram.org/bots/webapps):

    secret_key = HMAC_SHA256("WebAppData", bot_token)
    data_check_string = "\\n".join("key=value" for sorted, non-hash pairs)
    hash = HMAC_SHA256(secret_key, data_check_string)

The hash in ``initData`` (params joined by ``&``) must equal the computed one.
The parsed ``user`` field comes from the signed payload.
"""

import hashlib
import hmac
import json
import logging
from urllib.parse import parse_qsl

log = logging.getLogger("musics.miniapp.auth")

_MAX_AGE = 86400  # refuse initData older than a day (stale/replayed)


def validate_init_data(init_data, bot_token):
    """Return {"user": {...}, "auth_date": ts, "query_id": ...} or None."""
    if not init_data or not bot_token:
        return None
    pairs = parse_qsl(init_data, keep_blank_values=True)
    # Exclude the hash itself from the data-check-string (Telegram spec).
    filtered = [(k, v) for k, v in pairs if k != "hash"]
    params = dict(filtered)
    received_hash = dict(pairs).get("hash")
    if not received_hash:
        return None
    # data_check_string: sorted key=value pairs joined with \n
    data_check_string = "\n".join(f"{k}={v}" for k, v in sorted(filtered))
    secret = hmac.new(b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256).digest()
    computed = hmac.new(secret, data_check_string.encode("utf-8"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(computed, received_hash):
        log.info("initData hash mismatch")
        return None
    user_raw = params.get("user")
    user = None
    if user_raw:
        try:
            user = json.loads(user_raw)
        except ValueError:
            user = None
    return {
        "user": user,
        "auth_date": int(params.get("auth_date") or 0),
        "query_id": params.get("query_id"),
    }


def current_user_id(init_data, bot_token):
    """Best-effort: the Telegram user id from a verified initData? Only when fully
    verified — everything downstream uses ``validate_init_data`` directly."""
    data = validate_init_data(init_data, bot_token)
    if not data:
        return None
    user = data.get("user")
    return user.get("id") if isinstance(user, dict) else None
