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

- 🔍 SoundCloud search and MP3 download (`yt-dlp`)
- 🎧 Song identification from audio, voice messages and video notes (`shazamio`)
- ⚡ GPU audio pre-processing for identification (`@spaces.GPU`)
- 📦 JSON cache for searches, identifications and Telegram `file_id`s

## Space settings

**Settings → Hardware:** `ZeroGPU`

**Settings → Variables and secrets:**

| Secret | Required | Description |
|---|---|---|
| `BOT_TOKEN` | yes | Telegram bot token from [@BotFather](https://t.me/BotFather) |
| `TELEGRAM_API_URL` | yes on HF | Proxy for the Telegram Bot API, e.g. `https://tg-proxy.<name>.workers.dev` |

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
sudo apt install ffmpeg
pip install -r requirements.txt spaces gradio==6.31.0
BOT_TOKEN=... python app.py
```

Check out the configuration reference at https://huggingface.co/docs/hub/spaces-config-reference
