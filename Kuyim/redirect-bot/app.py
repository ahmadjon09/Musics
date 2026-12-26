"""Tiny redirect bot: the OLD bot no longer works — anyone who writes
to it gets a "we moved" message with a button to the new bot
(@KuyimUZbot).

Deploy by replacing the OLD Space's files with this folder's contents
(same Space that used to run the legacy bot), so the old bot token now
serves only this redirector. Set the Space secret BOT_TOKEN to the OLD
bot's token; NEW_BOT_USERNAME defaults to KuyimUZbot.

Locally it also runs headless:  BOT_TOKEN=... python app.py
(on a Gradio Space it shows a small status page and polls in a thread.)
"""

import os
import threading
import time

import requests

BOT_TOKEN = (
    os.environ.get("BOT_TOKEN")
    or os.environ.get("OLD_BOT_TOKEN")
    or os.environ.get("TELEGRAM_BOT_TOKEN")
    or ""
)
NEW_BOT_USERNAME = (os.environ.get("NEW_BOT_USERNAME") or "KuyimUZbot").lstrip("@")
API = f"https://api.telegram.org/bot{BOT_TOKEN}"

TEXTS = {
    "uz": "👋 Biz ko‘chdik!\n\nBu bot endi ishlamaydi. Barcha musiqalar, tanish va yuklab olishlar yangi botda:\n\n👉 @%s",
    "ru": "👋 Мы переехали!\n\nЭтот бот больше не работает. Вся музыка, распознавание и загрузки — в новом боте:\n\n👉 @%s",
    "en": "👋 We moved!\n\nThis bot no longer works. All music, recognition and downloads live in the new bot:\n\n👉 @%s",
}


def pick_lang(message):
    code = str((message.get("from") or {}).get("language_code") or "en")
    code = code.split("-")[0].lower()
    return code if code in TEXTS else "en"


def moved_reply(message):
    lang = pick_lang(message)
    return {
        "chat_id": message["chat"]["id"],
        "text": TEXTS[lang] % NEW_BOT_USERNAME,
        "reply_markup": {
            "inline_keyboard": [[{
                "text": f"👉 @{NEW_BOT_USERNAME}",
                "url": f"https://t.me/{NEW_BOT_USERNAME}",
            }]],
        },
    }


def _post(method, payload=None, timeout=30):
    resp = requests.post(f"{API}/{method}", json=payload or {}, timeout=timeout)
    resp.raise_for_status()
    return resp.json()


def poll_forever():
    if not BOT_TOKEN:
        print("ERROR: no bot token found in env (looked for BOT_TOKEN, "
              "OLD_BOT_TOKEN, TELEGRAM_BOT_TOKEN). Set the OLD bot's token "
              "as this Space's BOT_TOKEN secret — the redirector stays "
              "idle and the old bot appears dead until then.", flush=True)
        return
    print(f"redirect poll starting for @{NEW_BOT_USERNAME}", flush=True)
    try:
        _post("deleteWebhook", {"drop_pending_updates": True})
    except Exception as e:  # webhook may not be set; polling still works
        print(f"deleteWebhook skipped: {e}", flush=True)
    offset = None
    while True:
        try:
            resp = requests.get(
                f"{API}/getUpdates",
                params={"offset": offset, "timeout": 25,
                        "allowed_updates": ["message", "edited_message"]},
                timeout=40)
            data = resp.json()
        except Exception as e:
            print(f"getUpdates failed: {e}", flush=True)
            time.sleep(5)
            continue
        for update in data.get("result") or []:
            offset = update["update_id"] + 1
            message = update.get("message") or update.get("edited_message")
            if not message or (message.get("from") or {}).get("is_bot"):
                continue
            try:
                _post("sendMessage", moved_reply(message))
            except Exception as e:
                print(f"reply failed: {e}", flush=True)


threading.Thread(target=poll_forever, daemon=True, name="redirect-poll").start()

try:  # Gradio Space status page (the polling thread above does the work)
    import gradio as gr

    demo = gr.Blocks(title="Redirect bot")
    with demo:
        gr.Markdown(f"# 👋 Redirect bot\n\nOld bot → **@{NEW_BOT_USERNAME}**\n\n"
                    "Anyone writing to the old bot gets a 'we moved' message. "
                    "Set `BOT_TOKEN` (old bot token) in the Space secrets.")
        gr.Markdown(
            "Status: polling" if BOT_TOKEN else
            "Status: BOT_TOKEN secret is NOT set on this Space (checked "
            "BOT_TOKEN / OLD_BOT_TOKEN / TELEGRAM_BOT_TOKEN)")
    demo.launch()
except ImportError:  # headless local run
    for _ in iter(int, 1):
        time.sleep(3600)
