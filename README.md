---
title: Musics
emoji: 🎵
colorFrom: purple
colorTo: pink
sdk: gradio
sdk_version: "6.31.0"
python_version: "3.12.12"
app_file: app.py
pinned: false
---

# Musics

Telegram music bot + Gradio UI, running on **Hugging Face ZeroGPU**.

- 🔎 Fast music search with a clean, paged track list
- 🎙 Song recognition from voice messages, audio and video notes — with a cover-art card
  (album, year, genre), reactions and a message effect
- 📥 **Downloads from links** — TikTok, Instagram, YouTube, X, Facebook, Pinterest, Reddit, VK…
  Videos, photos and whole carousels (sent as albums). Under a video: **🎵 Find the music**
  (recognises the song used in it) and **🎧 Audio** (the sound as MP3). Powered by a self-hosted
  [cobalt](https://github.com/imputnet/cobalt) instance, with yt-dlp as a fallback
- 🌐 **Uzbek, Russian and English** — picked automatically from the user's Telegram language;
  anyone else chooses on /start, and `/lang` (or the 🌐 button in /help) switches any time.
  Texts live in `i18n.py`
- 📋 Track list: plain numbers (1, 2, 3…), tap a duration to copy it
- 🔍 / ⌛ status emoji while searching / downloading (removed when done)
- 💬 **Inline mode** — type `@yourbot song` in any chat and send the track right there
- 🎵 Buttons under every track: **Lyrics** (expandable quote), **Similar**, **Share**
- ⚡ Tracks are downloaded in parallel into RAM, tagged in memory (title, artist, album art)
  and sent straight to Telegram; repeat requests are instant (cached `file_id`)
- 🛡 DRM-protected / preview-only tracks are hidden automatically
- 🟢 ZeroGPU: `@spaces.GPU` audio pre-processing in the Gradio "Identify" tab
  (the bot uses the CPU version by default, set `BOT_USE_GPU=1` to change)

## Space settings

**Settings → Hardware:** `ZeroGPU`

**Settings → Variables and secrets:**

| Secret | Required | Description |
|---|---|---|
| `BOT_TOKEN` | yes | Telegram bot token from [@BotFather](https://t.me/BotFather) |
| `TELEGRAM_API_URL` | yes on HF | Proxy for the Telegram Bot API, e.g. `https://tg-proxy.<name>.workers.dev` |
| `STORAGE_CHAT_ID` | no | Private channel/group ID (bot is admin) used to upload tracks for inline mode. Without it, tracks are uploaded to the user's chat with the bot and deleted immediately — so the user must have pressed Start in the bot once. Recommended. |
| `COBALT_API_URL` | no | Your own cobalt instance for link downloads, e.g. `https://<user>-cobalt.hf.space/`. Without it the bot uses yt-dlp (fewer sites, no carousels). |
| `COBALT_API_KEY` | no | API key of that instance (sent as `Authorization: Api-Key …`) |
| `SOUNDCLOUD_COOKIE` | no | SoundCloud browser Cookie header, including `oauth_token`; stored as a Secret. Without it, SoundCloud works as a guest. |
| `YTDLP_COOKIE_FILE` | no | Path to a private Netscape-format cookies file for yt-dlp, where permitted by the site. Do not commit cookies to the repository. |

### SoundCloud login (optional)

Set `SOUNDCLOUD_COOKIE` as a Space **Secret** (or an environment variable locally)
with a browser Cookie header from a signed-in SoundCloud session, for example
`oauth_token=YOUR_TOKEN; other_cookie=value`. Do not commit it or share it in chat.
Restart the Space after changing it. The account is shared by all bot users, so use a
dedicated account; anyone using the bot may benefit from its access. yt-dlp receives a
short-lived, private cookie file, deleted after each SoundCloud operation. If the secret
is absent, the bot uses guest access; an expired or rejected OAuth token is retried as a
guest. Cookies do not guarantee access to private, region-blocked, preview-only or
DRM-protected tracks and may expire.

### Link downloads (cobalt)

The public `api.cobalt.tools` is protected and not allowed for other projects, so run your
own instance — the [`cobalt-space/`](cobalt-space/) folder is a ready Hugging Face Docker Space
(free CPU is enough; setup steps are in its README). Then set `COBALT_API_URL` and
`COBALT_API_KEY` in this Space. Telegram limits bots to 50 MB uploads, so long videos are sent
in 720p → 480p → 360p, whichever fits. Photo carousels require a working cobalt instance;
yt-dlp alone does not support all image posts. Pinterest image pins also have a yt-dlp fallback.
YouTube extraction requires a current yt-dlp, its EJS components and a supported Node.js runtime
(Node 20 or newer); rebuild the Space after updating dependencies. Some posts may still require
cookies, be private, or be blocked by the source site; a runtime alone cannot bypass those restrictions.

### BotFather settings (for inline mode)

1. `/setinline` → choose the bot → enter a placeholder, e.g. `Search music…`
2. `/setinlinefeedback` → choose the bot → `100%`
   (the picked track then turns into audio automatically; without it, the message shows a
   **▶ Load audio** button that does the same on tap)

The command menu and the bot description are set automatically on start
(the description only if you haven't set one yourself).

### Why `TELEGRAM_API_URL`?

Hugging Face Spaces block outgoing connections to `api.telegram.org`, so the bot
must talk to Telegram through a proxy. The simplest option is a free
[Cloudflare Worker](https://workers.cloudflare.com/) with this code:

```js
export default {
  async fetch(request) {
    const url = new URL(request.url);
    url.hostname = "api.telegram.org";
    return fetch(new Request(url, request));
  },
};
```

Deploy it and put the worker URL (without a trailing slash) into the `TELEGRAM_API_URL` secret.

## Local run

```bash
sudo apt install ffmpeg nodejs  # Node.js 20 or newer
pip install -r requirements.txt spaces gradio==6.31.0
BOT_TOKEN=... python app.py
```

Check out the configuration reference at https://huggingface.co/docs/hub/spaces-config-reference
