---
title: Kuyim Audio Engine
emoji: 🎵
colorFrom: blue
colorTo: indigo
sdk: gradio
app_file: app.py
license: mit
---

# Kuyim audio engine

Headless audio engine for @KuyimUZbot (Telegram Serverless): music
search (SoundCloud + YouTube), Shazam recognition, and byte streaming
behind bearer auth at `/api/v1/…`. The Gradio page is a status/demo
surface (search + identify tabs; the identify tab is the Space's
ZeroGPU-decorated function).

Full documentation — architecture, secrets, YouTube bot-check/PO-token
setup, deploy order — lives in the `Kuyim/README.md` of the source
repository. This directory is the complete Space root: `app.py`,
`requirements.txt`, `packages.txt`, `providers/`, `rust_core/`, `bin/`.
