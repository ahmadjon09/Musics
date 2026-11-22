# Musics — Codebase Audit & Bottleneck Analysis

**Date:** 2026-11-22 · **Scope:** `app.py` (3,042 lines), `db.py`, `i18n.py`, `youtube_egress.py`, `instagram_media.py`, tests

## Architecture (as found)

Single-process Hugging Face ZeroGPU Space:

- **Config** — `app.py` (env: `BOT_TOKEN`, `TELEGRAM_API_URL`, `COBALT_API_URL`, `YTDLP_COOKIE_FILE`, `SOUNDCLOUD_COOKIE`, `WARP_ENABLED`…)
- **Persistent cache** — `db.py` (SQLite WAL, `/data/musics/cache.db`) — search results, `file_id`s, Shazam results, language, SC `client_id`
- **Search** — SoundCloud direct API (fast path, parallel HLS segments) + YouTube flat search via yt-dlp, merged with a bounded 10 s window (`SEARCH_WAIT_SECONDS`)
- **Downloads** — SoundCloud HLS→MP3/M4A in RAM → yt-dlp (with cobalt as video/photo fallback); Telegram 50 MB limit; truncation guard via ffprobe
- **Recognition** — Shazam on a shared asyncio loop + ZeroGPU optional enhancement
- **Bot** — pyTelegramBotAPI, 16 worker threads (`num_threads=16`), long polling, 16 handlers, inline mode, i18n (uz/ru/en)
- **Gradio** — single placeholder page ("In deployment"); bot kept alive in a daemon thread

## Bottlenecks found

### A. Speed
1. **Sequential YouTube search attempts** — `_search_youtube` tries `music.youtube.com/search` and then the plain `ytsearch` query serially. The worst case is `socket_timeout × retries` on the first before the second is tried. Fix: run both attempts in parallel and take the first that returns enough results.
2. **Search window is bounded, not latency-aware** — `SEARCH_WAIT_SECONDS=10` with a 0.5 s grace after YouTube answers. Search results can be returned 10 s late in the worst case. Fix: return as soon as the provider window is satisfied; keep the grace period.
3. **Pinterest probe is not exception-isolated** — `_media_ytdlp_once` calls `_pinterest_photo()`, which runs a full yt-dlp extraction with `ignore_no_formats_error`. Pinterest's fake 404 (issue #13554, June 2025) propagates out and kills the whole download before the normal path can run. Fix: wrap the probe; fall back to the standard video path (and cobalt) on failure.
4. **Sequential cobalt quality fallback** — `_media_cobalt` tries 720 → 480 → 360 *serially* (a slow 720 MB response can take 60 s+ before the lower quality is attempted). Fix: try the smallest quality that reliably fits first for oversized videos, and keep the loop.
5. **No Mini App / no admin panel** — Telegram Web App is the biggest missing feature; MenuButtonWebApp not set.

### B. X.com (Twitter) extraction
- yt-dlp's guest-token GraphQL path works for video posts, but the bot sends no X-specific format preference and no photo fallback. Photo-only posts raise `No video could be found in this tweet`.
- Cobalt covers X video pickers, but nothing retries with yt-dlp unless cobalt fully fails, and nothing handles photo posts.
- Fix: X-aware format string + a photo fallback (oEmbed thumbnail / yt-dlp thumbnails) so X photos return *something*, plus a clear user-facing error.

### C. Facebook photos
- Cobalt supports Facebook **videos only** ("public accessible videos content only", per cobalt docs). yt-dlp's Facebook extractor also only extracts videos — photo posts return "No video formats found".
- Fix: the documented current approach (gallery-dl, used by production bots e.g. sharewerk) — Facebook *posts* (story.php/permalink.php/photo.php/posts/) go to gallery-dl first (with the story.php→/posts/<id> URL conversion), yt-dlp remains the video fallback.

### D. Pinterest video pins
- Known fake 404s (#13554): the pin JSON endpoint returns 404 even for public pins; cookies or cobalt may then succeed. The bot relies on yt-dlp with the image-pin fallback only, and the image probe can itself raise.
- Fix: keep the cobalt-first path for Pinterest, make the probe resilient, and let the existing explicit image-pin fallback continue for image pins while video pins fall back to the normal path.

### E. Instagram photo music
- The bot cannot find the music in Instagram photo posts: `InstagramMediaIE` is video-first; no music metadata is extracted anywhere (yt-dlp never populates track/artist).
- Fix: read Instagram's own `clips_music_attribution_info` from the embed page (works anonymously) — per post, and per video slide in carousels — then search for that track directly instead of (or before) Shazam. Caption-based track hints are a last-resort fallback.

### F. Concurrency / cluster
- Telegram handlers (16 threads) block on downloads directly (search, download, upload). A spike saturates all threads.
- The track registry (`_tracks`) is process-local — fine for one Space, but nothing supports multi-instance deployments except the shared SQLite cache.
- Fix: bounded media/download pool for the heaviest work, a maintenance flag persisted in SQLite, user tracking for admin stats/broadcast, and documented shared-SQLite multi-instance mode.

### G. Architecture notes (no changes)
- SoundCloud direct API path, parallel HLS segments, truncation guard, cookie scoping, and i18n are sound and are kept.
- SQLite WAL already shared across processes → multi-instance is a config issue, not a code one.

## What is delivered in this change
- Parallelized YouTube search, resilient Pinterest probe, X-aware downloads + photo fallback, Facebook posts via gallery-dl, Instagram music attribution + photo-post music detection.
- A real Telegram Web App (`/miniapp`): search, browse, real audio player (play/pause/seek/next/prev/queue/history), Telegram `initData` auth, admin panel (status dashboard, cache/job stats, maintenance toggle, broadcast) behind `ADMIN_IDS`.
- `MenuButtonWebApp` on the bot; status metrics shared with the admin panel.
