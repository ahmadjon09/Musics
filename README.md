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

- 🔎 Paged music search across SoundCloud and YouTube (up to 30 results), with YouTube versions
  labelled — and **relevance-ranked with both providers mixed**: the closest match comes first
  no matter where it came from, the same song's SoundCloud copy outranks its YouTube copy,
  exact title/artist matches always stay in the top-3, while unrequested
  remix/slowed/nightcore/live edits are pushed below the originals (`ranking.py`)
- 🎙 Song recognition from voice messages, audio and video notes — with a cover-art card
  (album, year, genre), reactions, a message effect and **effect buttons** under the card
  (🐌 Slow / ⚡ Nightcore / 🔊 Bass applied to your original file in one tap)
- 📥 **Downloads from links** — TikTok, Instagram (posts, Reels, **Stories**), YouTube, X/Twitter,
  Facebook (videos, Reels & photo posts), Pinterest, Reddit, VK, **Bluesky, Tumblr, Imgur,
  Mastodon, Threads and public Telegram posts** (t.me)… plus ~20 more services through the
  self-hosted Cobalt instance (Dailymotion, Vimeo, Twitch clips, Snapchat, Bilibili,
  Newgrounds, Streamable…)
  Videos, photos and whole carousels (sent as albums). Every source has its own bounded
  fallback chain (page-JSON / fxtwitter / gallery-dl / m3u8) with clear error messages.
  Under a video: **🎵 Find the music** (recognises the song used in it), **🎧 Audio**
  (the sound as MP3) and **⭕ Circle** (round video note; also `/circle` as a reply to
  any video — or bare `/circle` to enter waiting mode: the next video you send within
  5 minutes comes back rounded, `/cancel` to stop). A direct media link is fetched
  before anything else, and a playlist link always resolves to a single video.
  Powered by a self-hosted [cobalt](https://github.com/imputnet/cobalt) instance,
  with yt-dlp as a fallback
- 🤖 **Many bots, one server** — admins (`ADMIN_IDS`) open `/admin`, press **Add bot** and
  paste another bot's token: it is validated, given the full main-bot feature set (same
  handlers, profile and commands) and connected via webhook at `/tgw/<bot_id>` with a
  per-bot secret. All extra bots share one webhook receiver and the global thread pools;
  the main bot keeps long-polling. Tokens persist in the DB meta table (never logged)
  and reconnect automatically after rebuilds.
- 🧰 **Cool tools** (reply-to-media commands): `/sticker` — photo/video → 512×512
  WebP sticker; `/gif` — video → looping GIF; `/slow` · `/nightcore` · `/bass` —
  audio effects (slowed+reverb / nightcore / bass boost) on a replied audio/voice/
  video; `/info` — media properties from the header probe; plus `/qr <text>`,
  `/roll` and `/coin` for fun (`audio_effects.py`, `sticker.py`)
- 🌐 **Uzbek, Russian and English** — picked automatically from the user's Telegram language;
  anyone else chooses on /start, and `/lang` (or the 🌐 button in /help) switches any time.
  Texts live in `i18n.py`
- 📖 **/help is an inline menu** — section buttons (Music search, Video/Story download,
  Commands, Help & support) open their help text in place via `callback_query`
- 📋 Track list: plain numbers (1, 2, 3…), tap a duration to copy it
- 🔍 / ⌛ status emoji while searching / downloading (removed when done)
- 💬 **Inline mode** — type `@yourbot song` in any chat and send the track right there
- 🎵 Buttons under every track: **Lyrics** (expandable quote), **Similar**, **Share**
- ⚡ Tracks are downloaded in parallel into RAM, tagged in memory (title, artist, album art)
  and sent straight to Telegram; repeat requests are instant (cached `file_id`)
- 🛡 SoundCloud results use full, unencrypted streams or originals; previews and known DRM-only tracks are skipped
- 🟢 ZeroGPU: `@spaces.GPU` audio pre-processing in the Gradio "Identify" tab
  (the bot uses the CPU version by default, set `BOT_USE_GPU=1` to change)

## Space settings

**Settings → Hardware:** `ZeroGPU`

**Settings → Variables and secrets:**

| Variable / secret | Required | Description |
|---|---|---|
| `BOT_TOKEN` | yes | Telegram bot token from [@BotFather](https://t.me/BotFather) |
| `TELEGRAM_API_URL` | yes on HF | Proxy for the Telegram Bot API, e.g. `https://tg-proxy.<name>.workers.dev` |
| `STORAGE_CHAT_ID` | no | Private channel/group ID (bot is admin) used to upload tracks for inline mode. Without it, tracks are uploaded to the user's chat with the bot and deleted immediately — so the user must have pressed Start in the bot once. Recommended. |
| `COBALT_API_URL` | no | Your own cobalt instance for link downloads, e.g. `https://<user>-cobalt.hf.space/`. Without it the bot uses yt-dlp (fewer sites, no carousels). |
| `COBALT_API_KEY` | no | API key of that instance (sent as `Authorization: Api-Key …`) |
| `SOUNDCLOUD_COOKIE` | no | SoundCloud browser Cookie header, including `oauth_token`; stored as a Secret. Without it, SoundCloud works as a guest. |
| `YTDLP_COOKIE_FILE` | no | Either a path outside the repo to a private Netscape-format cookie jar, or the jar's full contents pasted directly into this Secret. Used by yt-dlp for YouTube/Instagram when needed. Never commit cookies. |
| `YTDLP_POT_PROVIDER_URL` | no | Optional bgutil PO-token provider for YouTube (e.g. `http://<host>:4416`), the HTTP server half of `bgutil-ytdlp-pot-provider`. When set, yt-dlp requests GVS PO tokens with mweb-first player clients — helps against datacenter-IP bot checks. Needs a running provider (the plugin alone mints nothing). Unset = current behaviour. |
| `YTDLP_POT_SCRIPT_HOME` | no | Optional local checkout/build of the bgutil provider server for script-mode PO tokens (alternative to the URL above). |
| `MEDIA_PROBE_BIN` | no | Path of the Rust `media-probe` binary (see below). Auto-downloaded to `/data/bin/media-probe` on first run when unset; the pure-Python header parser is the fallback. |
| `YOUTUBE_SEARCH_ENABLED` | no | Set to `0` to disable YouTube results in music search (enabled by default). |
| `WARP_ENABLED` | no | Experimental, opt-in WARP over TCP/443 for YouTube. Set `1` **only if you accept Cloudflare's WARP terms**; see below. |
| `WARP_STATE_DIR` | no | Private directory outside the repository for the generated WARP identity and pinned client. Defaults to `~/.cache/musics-warp`. |
| `YOUTUBE_PROXY` | no | Trusted HTTP(S) or SOCKS5 proxy used only for YouTube yt-dlp requests; takes precedence over `WARP_ENABLED`. Store credential-bearing URLs as Secrets. |
| `DB_FILE` | no | Path of the SQLite cache database — the **only** storage backend (Neon/Postgres was removed). Defaults to `/data/musics/cache.db` when `/data` exists, i.e. inside the mounted **HF Bucket** `hf://buckets/ahmadjon09/musik-bot`, otherwise `cache.db` next to `app.py`. A legacy `CACHE_FILE=*.json` value is mapped to a sibling `.db` file and migrated once. |
| `YOUTUBE_MUSIC_SEARCH` | no | `1` (default): YouTube results are searched on `music.youtube.com` first (songs only) and ranked so official music releases (Topic/VEVO channels, "official audio/video", lyrics) come first; plain web search is the fallback. Set `0` to search the web directly. |
| `TG_READ_TIMEOUT` | no | Read timeout in seconds for Telegram Bot API calls (default `25`). pyTelegramBotAPI retries transient errors (`RETRY_ON_ERROR`) 3 times; file uploads use `UPLOAD_TIMEOUT=180` s so a 50 MB file is never cut off mid-transfer. |
| `ADMIN_IDS` | no | Comma/space separated Telegram user IDs (e.g. `123456789,987654321`) allowed to use the **Admin Panel** in the Mini App: status, logs, broadcast, cache clear, maintenance toggle. Unset = no admin. Keep this private. |
| `WEBAPP_URL` | no | Public HTTPS URL of the Mini App (e.g. `https://<you>.hf.space/miniapp/`). Set together with `ADMIN_IDS` for the full experience; the bot menu button opens the Mini App automatically when this is set. |
| `WEBHOOK_PUBLIC_URL` | no | Public base URL for extra-bot webhooks (`https://<you>.hf.space`). Optional: on HF Spaces it is derived from `SPACE_ID` automatically. Required only for the `/admin` "Add bot" flow to register webhooks. |
| `GALLERY_DL_COOKIE_FILE` | no | Optional path to a private Netscape cookie jar used by gallery-dl (Facebook photo posts and the Bluesky/Tumblr/Reddit/Imgur/Mastodon fallback; same format/secret rules as `YTDLP_COOKIE_FILE`). Falls back to `YTDLP_COOKIE_FILE` when unset. Not required for public posts. |

### SoundCloud login (optional)

Set `SOUNDCLOUD_COOKIE` as a Space **Secret** (or an environment variable locally)
with a browser Cookie header from a signed-in SoundCloud session, for example
`oauth_token=YOUR_TOKEN; other_cookie=value`. Do not commit it or share it in chat.
Restart the Space after changing it. The account is shared by all bot users, so use a
dedicated account; anyone using the bot may benefit from its access. yt-dlp receives a
short-lived, private cookie file, deleted after each operation. If the secret is absent,
the bot uses guest access; an expired or rejected OAuth token is retried as a guest.
When signed-in search returns too few playable tracks, guest search is also tried, and
those guest results are played without the account's cookies. SoundCloud's OAuth cookie
is never passed to YouTube.

### Music availability and regions

SoundCloud search looks through up to three pages for full, unencrypted streams and
available originals, including Opus. It does not send previews as complete songs.
YouTube search runs in parallel; its results are labelled **YouTube** and may be a
different upload or version, so the user chooses which to play. Regular search shows
up to 30 results; inline search shows up to 20. Search still works if
one provider fails, although an individual YouTube result is checked only when selected.
YouTube search consumes yt-dlp's flat search metadata directly, without resolving every
result into another video extraction, and stops once enough playable results are found.
Both providers are awaited within the same bounded search window: neither a fast
SoundCloud reply nor a fast YouTube reply may hide the other provider's results —
the mixed list is only cut short when one provider exceeds the whole window.
If yt-dlp cannot fetch a YouTube result, the configured cobalt instance is also tried.
Unavailable-result markers expire after one hour instead of hiding tracks permanently;
format-selection and network errors remain retryable rather than being marked protected.
Changing the configured cookie also creates a new availability cache scope. Search results
are cached for up to 30 minutes, so they may take a little longer to refresh. YouTube audio
keeps the legacy downloader and falls back to a combined audio/video format when no
audio-only format is offered; the resulting audio is still converted/tagged as before.

A service decides availability using the server's actual outgoing IP and sometimes the
account's region or subscription. A US server or a cookie does not guarantee US access
or unlock every song. Real DRM-protected streams cannot be decrypted by yt-dlp or by
this bot; a separate available upload is needed. YouTube may also require a valid cookie,
block datacenter IPs, or restrict some videos. Whether `YTDLP_COOKIE_FILE` contains a
path or the pasted Netscape jar itself, yt-dlp receives a temporary private copy for each
operation, so it does not overwrite the configured secret. A missing Netscape header is
added automatically, and cookie setup errors do not include the secret in tracebacks.
Neither a proxy nor WARP is a DRM bypass.

### Experimental YouTube egress: Cloudflare WARP over TCP

YouTube may block the Space's datacenter IP. As an **optional experiment**, set
`WARP_ENABLED=1` in the bot Space's Variables and restart it. Do this only after
reviewing and accepting [Cloudflare's WARP terms](https://www.cloudflare.com/application/terms/):
the bot registers a free WARP device on your behalf. Check that the current terms permit
your intended use, including any shared or multi-user bot use; this project does not
establish that permission. You do not need to supply a YouTube, Cloudflare, or third-party
API key, and no separate Worker or VPS is required.

The bot downloads the pinned [usque 4.2.1](https://github.com/Diniboy1123/usque/releases/tag/v4.2.1)
release and checks its hard-coded SHA-256 before running it. Usque is an **unofficial**
open-source WARP client. Its userspace SOCKS5 mode requires neither root nor `/dev/net/tun`.
The bot uses `socks --http2` (MASQUE over TCP 443), not the UDP-only WireGuard or L4 modes;
HF documents outbound ports 80, 443 and 8080, but reachability must still be tested in the
actual Space. The SOCKS listener is bound to `127.0.0.1` and is used only for YouTube yt-dlp
searches and downloads. Telegram, SoundCloud, cobalt and other services are not rerouted.
The device registration creates private credentials automatically under `WARP_STATE_DIR`;
keep that directory private and **never commit or share it**. Space storage may be ephemeral,
so a fresh container may need to register again. The release checksum protects against
accidental changes, but it is not an independent signature of the third-party client.

Startup is asynchronous. The local proxy is used only after a request through it to
Cloudflare reports `warp=on` or `warp=plus`. If registration, the process, or that probe
fails, the bot continues without WARP and periodically tries again. If a YouTube extraction
or download fails through WARP, it is retried directly in a fresh temporary directory;
a configured cobalt instance is still a separate fallback. yt-dlp is configured to use the
same proxy for extraction and transfer and to prefer its native HLS downloader, since YouTube
media URLs can be IP-bound. Some formats require external downloaders that may not support
SOCKS, and an identical exit IP is not guaranteed. The WARP health check proves connectivity
to Cloudflare, **not** that YouTube accepts the
exit IP, and WARP does not guarantee a US exit or unrestricted access.

**How to validate on HF:**

1. After restarting, check Space logs for `Optional WARP proxy is connected`; if they show
   `WARP unavailable`, the bot is using its normal path instead. Do not post the identity file.
2. Search for several songs and actually download a few public YouTube tracks, including a
   longer one. Compare success and elapsed time with `WARP_ENABLED=0`; search results alone
   do not prove download works. Check logs for `YouTube proxy attempt unavailable` to see
   whether the direct fallback was needed. This must be measured on your own Space; WARP,
   YouTube access and speed are not guaranteed.
3. To disable it, set `WARP_ENABLED=0` and restart. To use a different **trusted** proxy,
   set `YOUTUBE_PROXY` instead, for example `socks5h://127.0.0.1:1080` when an actual SOCKS
   service is already running inside the Space. Never use a random public proxy with cookies.

A Cloudflare Worker URL by itself is not a standard HTTP CONNECT/SOCKS proxy for yt-dlp.
A Worker plus a WebSocket-to-SOCKS adapter is possible, but Cloudflare egress can still be
blocked or vary between connections, breaking IP-bound media URLs. For a more controlled
fallback, an existing cobalt instance can instead run on a separate trusted machine with a
working YouTube connection; protect that service from abuse and set `COBALT_API_URL`.
Running cobalt in another HF Space does not necessarily change its network reputation.

### Faster, more reliable YouTube downloads on HF

- **Age-gated videos** (`Sign in to confirm your age`, as in the logs for some videos):
  supply YouTube cookies via `YTDLP_COOKIE_FILE` (private Netscape jar). The configured
  cobalt instance is tried as an audio fallback when yt-dlp extraction fails.
- **Same-egress downloads:** for YouTube links the bot asks cobalt for `alwaysProxy: true`,
  so the media is tunneled from the same IP that fetched the signed stream URL (YouTube
  media URLs are IP-bound). With `YOUTUBE_PROXY`/`WARP_ENABLED`, yt-dlp uses the proxy for
  both extraction and transfer and prefers its native HLS downloader (`hls_prefer_native`).
- **PO tokens (optional):** if YouTube starts answering with bot checks (`Sign in to
  confirm you're not a bot`, 403s on format URLs), run a bgutil provider server
  (`brainicism/bgutil-ytdlp-pot-provider`, port 4416) and set `YTDLP_POT_PROVIDER_URL`
  (or `YTDLP_POT_SCRIPT_HOME` for script mode). The bot then asks yt-dlp for GVS PO
  tokens with `player_client=mweb,tv,web_safari` — the client order that actually
  triggers the token flow. A PO token mints proof-of-origin, it does not unblock a
  flagged IP by itself: keep the WARP/proxy egress and cookies as the other layers.
- **Speed knobs already enabled:** media downloads use `concurrent_fragment_downloads: 8`
  and `http_chunk_size: 4 MB`; YouTube **audio** tracks additionally use
  `concurrent_fragment_downloads: 8`, `http_chunk_size: 4 MB`, `fragment_retries: 10`,
  `retries: 3` and the native HLS downloader; SoundCloud direct streams download all HLS
  segments in parallel (24 workers, each segment retried 3×) into RAM; temporary files
  live in `/dev/shm`. Large Telegram uploads get `UPLOAD_TIMEOUT=180` s instead of the
  30 s default, so a ~50 MB track is no longer cut off mid-upload.
- **Truncation guard:** after every download the real media duration/size (ffprobe) is
  compared with the source metadata; a cut-off transfer raises `truncated: …` and is
  retried once in a fresh temp dir (`download_audio_ytdlp`), then falls back to cobalt.
  Permanent errors (DRM, region lock, age gate, >50 MB) are never retried. A truncated
  file is never sent to the user as a "complete" track.
- **Telegram API via Cloudflare:** `TELEGRAM_API_URL` (Worker snippet above) is required
  on HF; API calls are retried automatically and answered within `TG_READ_TIMEOUT`.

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
Cobalt requests pin `localProcessing: disabled` + `allowH265: false` (server-side tunnels,
no HEVC Telegram refuses), retry once on transport/5xx failures, and YouTube audio asks
for `youtubeBetterAudio`. If an instance still answers `local-processing`, the merge/
remux is finished locally with one ffmpeg pass (`_media_cobalt_local`).

Link handling order (`_download_media_inner`): **the link itself first** — a direct
`.mp4/.jpg/.gif/.mp3/.m3u8` URL is fetched straight away (kind sniffed from the actual
bytes, so a GIF is sent as an animation even under an `.mp4` name); then cobalt; then
yt-dlp with its per-source fallbacks. **One link = one post:** YouTube playlist URLs
collapse to a single video (the `?v=` one, or the playlist's first) — a playlist link
never downloads the whole list. Under every sent video there is a **⭕ Circle** button
(and `/circle` as a reply to any video) that converts it to a round Telegram video note
(square crop, ≤512 px, ≤60 s, sound kept — clients start circles muted, tap for sound; `circle_video.py`).

Media kinds/dimensions/durations come from header parsing only (`media_probe.py`):
the same std-only Rust binary lives in `rust_core/` (built by the
`build-media-probe` workflow and published as a rolling GitHub release asset; the bot
downloads it once to `/data/bin/` on first run, Python fallback otherwise). No full
decode or ffprobe spawn is needed for the common cases.

### Mini App & Admin Panel

A mobile-first Mini App is mounted at `/miniapp/` (served by the same Gradio Space, no separate
hosting). It is the bot's rich interface and its admin dashboard.

- **Music player** — search (SoundCloud + YouTube), tap to play, play / pause / next / prev,
  a seek bar with elapsed/total time, artwork + metadata, and a history view. Playback streams
  from the authenticated backend (single-range aware, so seeks work).
- **Library / history** — recently used tracks, cached `file_id`s and straight playback.
- **Admin panel** — restricted to the configured `ADMIN_IDS` (Telegram user IDs, comma/space
  separated, e.g. `123456789,987654321`). Shows live server status (uptime, CPU, memory, threads,
  active jobs, queue), searches/downloads/errors over time, cache stats and a rolling log tail,
  plus operational controls: broadcast to all chats, clear the search cache (or the whole cache,
  with confirmation) and toggle **maintenance mode**.
- **Maintenance mode** — when enabled, the bot replies with a hold message to every user who is
  not an admin; admins keep full access (including the toggle that disables it).
- **Authentication** — every `/api/*` route requires Telegram `initData` (the signature Telegram
  gives the Mini App), verified server-side with the bot token. Static pages and `/health` are
  public. Admin routes also re-check the user ID against `ADMIN_IDS`. `ADMIN_IDS` is never
  exposed to clients; a non-admin user's requests return `403`.
- **Menu button** — when `WEBAPP_URL` is set, the bot's default menu button opens the Mini App
  (the URL must be registered with BotFather to be honoured, see below).

**Registration (BotFather):**
1. `/newapp` (or *Bot → Bot Settings → Menu Button → Web App*) — register the Mini App with the
   public URL, e.g. `https://<you>.hf.space/miniapp/`.
2. Set `WEBAPP_URL` to that URL and `ADMIN_IDS` to the comma/space-separated user IDs of the
   admins. Restart. The menu button now launches the Mini App automatically.

The bot never serves `ADMIN_IDS`, the bot token, or track auth tokens to any client.

**Mini App button** — after a successful track/media download, the bot sends a small message
with a Web App button that opens the Mini App player (private chats only — Telegram rejects
Web App buttons in groups). Users who are in `ADMIN_IDS` get the Admin Panel button instead,
which opens the Mini App directly on the Dashboard tab.

**Modern Telegram UX** (Telegram Bot API):
- **Streaming drafts** (Bot API 10.1) — the recognition flow streams animated **rich message
  drafts** for progress in private chats: the identify phase and the search phase alike
  (the draft is refreshed while the background search is awaited). Drafts are ephemeral ~30 s
  previews; the final content goes through a normal classic message. Rich messages themselves
  are deliberately not used for results/lists — they render structured blocks and collapse the
  newline-joined track list into one run-on paragraph, which is worse than the classic
  plain-text format.
- **Rich `/help` message** (Bot API 10.3) — in private chats, `/help` is sent as a rich
  message with buttons inside the message body (try inline search, share the bot, language,
  and the Mini App / Admin Panel button), instead of a reply keyboard. In groups/channels, or
  if Telegram rejects the rich send, the bot falls back to the classic keyboard-message help.
- **Parallel search** — when the bot recognizes a song (audio/voice/video), the track search
  starts in the background the moment Shazam succeeds, so the cover card and the search run
  in parallel; the results are delivered once both are ready.
- **Edit-in-place** — the 🔍/⌛ loading message is edited into the final classic content
  (results page, lyrics, audio, downloaded media) instead of being deleted and replaced with
  a new message. The track list itself is classic HTML (raw line breaks preserved, bold,
  italic, code), identical to the pre-rework format.

### Source-specific media downloads (Pinterest, X, Facebook, Instagram Stories, Threads, Telegram, gallery-dl networks)

Each source has a **bounded fallback chain** (`SOURCE_TIMEOUTS` + `_run_source` in `app.py`,
per-source `timeout`s in the modules) that only runs when yt-dlp itself produced no files, and
every failure maps to a clear i18n error message instead of a generic one:

- **Pinterest** — `pinterest_media.py` reads the pin page JSON (`__PWS_DATA__`) for a direct
  MP4 (highest resolution ≤1080p) or an m3u8 manifest — this survives Pinterest's fake-404
  API issue that breaks yt-dlp video pins. Then the image-pin thumbnail probe (now
  exception-isolated), then cobalt/yt-dlp as usual.
- **X / Twitter** — yt-dlp runs with an X-tuned format string plus `format_sort`
  (resolution → real bitrate → direct HTTP before HLS), so the best bitrate within 720p wins.
  If extraction finds no formats, `x_media_variants()` asks the public fxtwitter API for the
  tweet's MP4 variants **sorted by bitrate** and downloads the best one — including GIF
  tweets (`media.gif`; X stores GIFs as silent MP4s, sent back as Telegram animations).
  Multi-photo posts use fxtwitter's `media.photos` (ordered, full-size `name=orig`) —
  the reliable carousel path when cobalt/yt-dlp can't extract the post.
  Photo-only posts fall back to the status-page/oEmbed thumbnails. `x.com` and
  `twitter.com` (incl. `www`/`mobile`) are both recognised. Carousel GIFs are classified
  by sniffing the downloaded bytes, never by filename.
- **Facebook** — public videos/reels: yt-dlp → `facebook_video_url()` (page HTML
  `playable_url`/`browser_native_hd_url`, original + `mbasic` page) → cobalt. Photo/album
  posts go through gallery-dl (`story.php`/`permalink.php` are normalised to `/posts/<id>`);
  a video URL returned by gallery-dl is now sent as a video instead of being dropped.
- **Instagram Stories** — `/stories/<user>/<id>` links are handled by yt-dlp's
  `InstagramStoryIE` with the `YTDLP_COOKIE_FILE` session. If the story needs a login (or no
  cookies are configured) the user gets a dedicated **"Stories need a logged-in session"**
  message instead of a generic failure; an anonymous page-JSON probe (`story_media_url`)
  is tried first for the rare public story.
- **Instagram posts/Reels** — unchanged: custom `InstagramMediaIE` keeps original photo slides
  (up to 30 items) and the post's music (`clips_music_attribution_info`) is surfaced under the
  media.
- **Bluesky / Tumblr / Reddit / Imgur / Mastodon** — `gallery_media.py` detects single-post
  links on these networks (never whole profiles/subreddits) and runs gallery-dl
  (`--dump-json`) for the direct media URLs; bytes then flow through the same bounded
  pipeline as every other fallback. Cobalt/yt-dlp still try Bluesky/Reddit video first
  where they work — gallery-dl covers what they miss (photo posts, Reddit galleries,
  Tumblr photos, Mastodon attachments, Imgur albums).
- **Threads** (`threads.net`/`threads.com` `/@user/post/…` and `/t/…`) — no upstream
  extractor exists (Cobalt has no Threads service; the yt-dlp Threads PR was closed
  unmerged; gallery-dl has none), so `threads_media.py` reads the public page's embedded
  media JSON in document order (carousel photos/videos), excluding avatar images.
  Private/login-gated posts yield no media and end in the generic download error.
- **Public Telegram posts** (`t.me/<channel>/<id>`, `t.me/s/…`) — `telegram_media.py`
  reads the server-rendered preview page (`t.me/s/…`): only the requested message's
  photos/videos are collected (replies below it are separate messages), with an
  `og:image` fallback for photo-only posts. Private channels have no preview page.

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

### Persistent cache — SQLite on the HF Bucket (survives restarts)

All cached values — search results (per-provider **and** the merged, ranked list),
Telegram `file_id`s, media metadata, Shazam results, user language, the SoundCloud
`client_id` — live in **one SQLite database** (`db.py`, single file, auto-created
schema). Neon/PostgreSQL support has been removed; there is no `DB_URL` anymore.

On Hugging Face the database lives on the **HF Bucket**
`hf://buckets/ahmadjon09/musik-bot`, mounted into the Space at `/data`
(Space Settings → Storage Buckets → mount `ahmadjon09/musik-bot` at `/data`,
then factory-rebuild/restart the Space). The bot detects `/data` and uses
`/data/musics/cache.db` automatically (override with `DB_FILE`; a legacy
`CACHE_FILE=*.json` is mapped to a sibling `.db` and migrated once). On the
bucket mount the store uses the classic rollback journal instead of WAL
(object-storage FUSE mounts handle WAL's shared-memory files poorly); locally
WAL is used. Without a mount the bot logs a warning and uses an ephemeral
`cache.db` next to `app.py` — bind the bucket (or set `DB_FILE`) to keep data
across rebuilds. The bucket is paid storage; the mount is a Space setting,
not code — no token is needed in the app for the mounted path.

TTL semantics: a read with `ttl=None` never expires (file IDs, language),
otherwise an entry is valid while `0 <= now - created_at < ttl`. Writes are
batched into one transaction, unserializable values are skipped instead of
poisoning the batch, and a background thread purges entries older than
30 days so the database cannot grow forever. **Repeat searches never re-hit
the providers**: a merged result cache (`searchm:`) answers from one DB row,
and cached `file_id`s skip both the download and the upload.

## Tests

```bash
pip install -r requirements.txt starlette httpx   # app.py import needs the full set
python -m unittest discover -s tests              # offline — no Telegram/network needed
```

- Most tests are offline: they AST-extract the functions under test or mock the network, so
  no `BOT_TOKEN` is required.
- `tests/test_cache.py` covers the SQLite store (now the only backend);
  the old Neon/PostgreSQL tests were removed together with that backend.
- `tests/test_media_probe.py` / `tests/test_circle_video.py` cover the header
  parsers (also implemented in `rust_core/`, unit-tested by CI) and the circle
  conversion filter/command; `tests/test_link_fixes.py` pins direct-first
  fetching, playlist-to-single-video normalisation, POT env-gating and X GIF
  variants. `tests/test_bot_ux.py` pins single-message delivery (no extra
  promo text after a successful send).

### Reliability: retries, timeouts, answered callbacks

Every Telegram API call runs with a bounded read timeout (`TG_READ_TIMEOUT`,
default 25 s) and pyTelegramBotAPI's built-in retry loop (`RETRY_ON_ERROR`,
3 attempts) for transient `ReadTimeout`/`ConnectionError`/5xx — the errors that
used to flood the logs. Every `callback_query` is answered **immediately** via
`answerCallbackQuery` (with retry), so a slow download no longer leaves the
user's client on "query too old"; the heavy work (inline audio upload, track
download) runs on a worker pool instead of blocking the handler. All handlers
are wrapped in a guard that logs the error and still answers the callback.
File uploads use `UPLOAD_TIMEOUT=180` s (the old 30 s default aborted large
files mid-transfer, which looked like "only a loading emoji, no file").
`run_bot` clears any stale webhook before polling (fixes the `409 Conflict:
terminated by other getUpdates request` when two instances run) and backs off
on `502 Bad Gateway` storms without traceback spam. Song recognition runs on a
single long-lived asyncio loop (no more `BaseEventLoop.__del__` noise) with one
retry around Shazam.

### Music-only search and inline limits

Music search excludes tracks shorter than 50 s on both providers. YouTube
search now queries **YouTube Music** (`music.youtube.com`) first, so results are
songs by construction, and additionally drops videos over 10 min, titles over
140 characters and non-music content (tutorials, lectures, podcasts, vlogs,
interviews, shorts, pranks, reactions, news, documentaries, gameplay, unboxing,
reviews, audiobooks, full movies, episodes — Uzbek/Russian/English keywords).
Results are ranked by a music score so `- Topic`/VEVO channels and
"official audio/video/lyrics" titles come first. **Inline mode** (`@bot song`
in any chat) applies a strict extra cap: only downloadable tracks up to
**12 minutes** (`INLINE_MAX_SECONDS`) are offered, keeping inline uploads well
under Telegram's 50 MB bot limit. Direct link downloads are not restricted by
the search filters. The keyword filter is a heuristic, not perfect content recognition;
some legitimate music may be excluded. Emoji and promotional round-bracket notes such as
`(Official Video)` are removed from search queries, track/artist names, lyrics and media
filenames instead of causing a song to be rejected. Musical descriptors such as `slowed`,
`reverb`, `sped up`, `remix` and `live` are kept as plain text without brackets. Em dashes
(`—`) become ordinary hyphens (`-`). The bot's own interface icons are unchanged. Direct
social/video link downloads are unaffected. YouTube search cache keys were bumped
(`ytsearch6:`); existing Telegram upload caches are preserved.

### YouTube and Instagram link-download requirements

Install the full `requirements.txt` after updating: YouTube needs both yt-dlp's
`default` extra (the EJS challenge solver) and a supported JavaScript runtime.
`nodejs-wheel` supplies a current Node.js even when the host's apt `nodejs` is old;
the environment's Python scripts directory must be on PATH (as on Spaces or an
activated virtualenv). `curl-cffi` enables browser impersonation used by Instagram.
FFmpeg is still required for merging YouTube video and audio streams.

The Instagram fallback extends yt-dlp to keep original photo slides as well as
videos, including mixed carousels (up to 30 items), rather than downloading video
thumbnails. Public posts may still require valid Instagram cookies when Instagram
rate-limits the hosting IP. Supply a private Netscape jar via `YTDLP_COOKIE_FILE`
as either a file path or its full pasted contents (Instagram cookies for Instagram,
YouTube cookies for YouTube); never commit it.
YouTube bot checks/IP blocks may likewise require cookies and a working
`YOUTUBE_PROXY`. Dependencies alone cannot bypass provider-side restrictions.
