---
title: cobalt
emoji: 📥
colorFrom: gray
colorTo: blue
sdk: docker
app_port: 9000
pinned: false
---

# cobalt for the Musics bot

A private [cobalt](https://github.com/imputnet/cobalt) instance that the Musics Telegram bot
uses to download videos, photos and carousels from links.

## Setup

1. Create a new **Docker** Space (CPU basic is enough) and upload the three files from this
   folder: `README.md`, `Dockerfile`, `start.sh`.
2. Generate a key, e.g. `python -c "import uuid; print(uuid.uuid4())"`.
3. In this cobalt Space: **Settings → Secrets** → `COBALT_API_KEY` = that key.
4. In the bot Space: **Settings → Secrets**
   - `COBALT_API_URL` = `https://<user>-<space-name>.hf.space/`
   - `COBALT_API_KEY` = the same key.

Opening the Space URL should return a JSON with `"cobalt": {...}` — then it's running.

Some sites (Instagram, X, Reddit…) may need cookies for some posts — see
[cobalt docs](https://github.com/imputnet/cobalt/blob/main/docs/run-an-instance.md).
