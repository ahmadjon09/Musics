"""Kuyim audio-engine providers.

One module per external system; each exposes a small interface so a new
music source is one new module + one line in search.py:

  soundcloud   direct api-v2 search/stream (fast path)
  youtube      yt-dlp search/stream (parallel music+web legs)
  ytdlp_client shared yt-dlp attempt chain (PO token, cookies, proxy, EJS)
  egress       optional WARP/proxy routing for YouTube
  recognize    ffmpeg decode -> rust enhance -> Shazam -> search fallback
  lyrics       lrclib lookup
  audio_dl     bytes: direct HLS, yt-dlp download, tagging, fit-to-budget
  core_bridge  rust_core binary (ranking/enhance/wav/clean/bitrate) + mirrors
"""
