# Kuyim — Musics, rebuilt as Rust core + Telegram Serverless

Kuyim replaces the legacy single-file Python bot (`../app.py`, 4 247 lines,
plus `db.py`/`i18n.py`/`youtube_egress.py`/media scrapers and the Mini App)
with two independent deployables:

```
┌──────────────────────────────┐        HTTPS + Bearer         ┌───────────────────────────────┐
│  Kuyim/bot  (Telegram        │  ───────────────────────────▶ │  Kuyim/server  (HF Space)     │
│  Serverless / tgcloud)       │                               │  Gradio SDK app.py + ZeroGPU  │
│                              │  ◀─────────────────────────── │  /api/v1/search|stream|…      │
│  handlers/  endpoints/       │    JSON + audio bytes (≤28MB) │  providers/ + rust_core/      │
│  lib/       schema.js        │                               │  yt-dlp + ffmpeg + ShazamIO   │
│  SQLite DB lives HERE        │                               └───────────────────────────────┘
└──────────────────────────────┘
        ▲ Telegram delivers updates to handlers/*; no webhook/polling/server of our own
```

- **Bot** (`Kuyim/bot/`, project name `KuyimUZbot`): conversation,
  users/history/favorites/file_id cache in Telegram's own SQLite,
  inline mode, Mini App endpoints. Pure JavaScript + `sdk`
  (`api`, `db`, `fetch`, `InputFile`, `tasks`) — no `node_modules`, no
  `fs`, no timers at runtime.
- **Server** (`Kuyim/server/`): the audio engine on a ZeroGPU Space —
  SoundCloud direct API + yt-dlp (with the 2026 PO-token/player-client/
  cookie/proxy attempt chain), ffmpeg decode/transcode, Shazam
  recognition, and a **std-only Rust core** (`rust_core/`) for ranking,
  loudest-window enhancement, WAV encoding, MP3-HLS segment cleaning
  and transcode bitrate planning. Python is a thin Gradio/HTTP/yt-dlp
  bridge; an exact Python mirror of every Rust algorithm ships in
  `providers/core_bridge.py` (+ `ranking.py`) so the Space keeps working
  with no binary present.

**Update (2026-12): the legacy root files have been deleted from the
repository** (`app.py`, `db.py`, media scrapers, `miniapp/`, root
`tests/`, old `deploy.yml`). Their knowledge was ported first: the i18n
strings now live in `bot/scripts/texts-source.json` (regenerate with
`bot/scripts/gen-texts.py`), the X/Instagram extraction tricks in
`server/providers/media_post.py`. The old bot itself is replaced by the
tiny redirector in `redirect-bot/` (§4).

---

## 1. Audit of the legacy project (what we found, what moved where)

| Legacy piece | Verdict |
|---|---|
| `app.py` (4 247 lines: config, SC/YT search, downloads, Shazam, cobalt media, IG/X/FB/Pinterest scrapers, telebot handlers, Mini App bag, Gradio placeholder) | **Split.** Search/download/recognition → `server/providers/`; Telegram UI → `bot/tgcloud/`; media-scraper sprawl dropped (below). |
| `db.py` (SQLite WAL + optional Neon Postgres, kv/search/media/file families) | **Replaced by tgcloud DB** (`bot/tgcloud/schema.js`): users, sessions, history, favorites, track_files (≈`tgfile2:`), recognitions, TTL cache, settings. No FKs (platform throws on `.references()`). Server-side cache is now in-memory only (`cache_mem.py`) — the bot owns persistence. |
| `ranking.py` | Ported twice: Rust `rank` (primary) + Python mirror, identical weights, shared vectors (`server/rust_core/tests/vectors.txt`). |
| `youtube_egress.py` (WARP/usque) | Kept, trimmed into `providers/egress.py`, still opt-in (`WARP_ENABLED=1`). |
| `i18n.py` (uz/ru/en) | Strings generated into `bot/tgcloud/lib/texts-data.js` (86 keys, verified complete); bot-only keys added in `lib/text.js`. |
| `miniapp/` (Starlette Web App + admin panel) | **Not ported as a frontend.** tgcloud serves Mini Apps from a static build; `bot/tgcloud/endpoints/` (`search`, `library`, `stream`) provides the verified-initData backend a frontend can call. The admin panel is now `/admin` chat commands. |
| `cobalt-space/`, gallery-dl FB photos, X/IG/Pinterest media downloaders | Cobalt is gone; X is served by yt-dlp + FxTwitter/photo fallbacks, Instagram/Threads by yt-dlp (+page-JSON fallback) — all inside `media_post.py`. Generic links still work via `/extract-media` (posts) or `/extract-audio` (music). The old carousel bug (everything sent as photo, GIFs failing) is fixed by kind classification. |
| `status.py`, polling threads, `TELEGRAM_API_URL` proxy juggling | Gone with telebot. Serverless has no polling, no webhook to babysit, and `api.getFileContent` resolves files platform-side. |

Bottlenecks the rewrite removes:

1. **16 telebot threads** blocked on downloads/uploads, one process =
   one point of failure. Now: Telegram runs handlers; the Space only
   does stateless audio work per request.
2. **Sequential YouTube search legs** (music → web) — already parallel
   in late legacy; kept parallel, plus provider-level deadline instead
   of a fixed 10 s wall (first answer no longer waits out the timer
   when both legs finished).
3. **Whole-file buffering** (49 MB audio + cover in bot RAM, HLS
   segments joined in the bot process). Bytes now flow
   engine → tgcloud `fetch` (28 MB budget, transcoded to fit) →
   `InputFile`; repeat plays are just a `file_id` resend.
4. **Python ranking/enhancement on every search/recognition** — Rust
   binary (or `rustc -O` build at startup) with a tested mirror.

## 2. Platform facts the design is built around

Verified against primary docs (core.telegram.org/bots/serverless,
huggingface.co/docs/hub/spaces-zerogpu, yt-dlp PO Token Guide + EJS
wiki, bgutil README) in December 2026:

- **tgcloud**: V8 isolates; modules under `tgcloud/{schema.js,handlers/,
  lib/,endpoints/,tasks/}`; only `sdk` + own files importable; **no
  `fs`, no npm packages, no WASM, no `setTimeout`** (use `tasks`);
  every DB call awaited; **foreign keys throw**; uploads via
  `InputFile` (50 MB), downloads via `api.getFileContent` (20 MB cap,
  platform resolves `file_id` — no bot token needed); `fetch`
  responses capped at **30 MB**; endpoints get **platform-verified**
  `ctx.initData.user`; CLI `@tgcloud/cli` 0.3.x: `push` deploys code
  only, `migrate` applies schema (`--safe/--yes/--dry-run/--local`),
  `TGCLOUD_TOKEN` env var is the CI credential (form `app<id>:<secret>`).
- **ZeroGPU**: Gradio-SDK only; GPU exists only inside `@spaces.GPU`
  functions and the *visitor* pays quota (free ≈5 min/day).
  Enhancement costs milliseconds on CPU, so the bot path never calls
  the GPU; the decorated function backs the web Identify tab, which
  also keeps the Space legally ZeroGPU. `import spaces` must precede
  torch; torch 2.8+ required (pinned 2.9.1 as in legacy).
- **Rust on a Gradio Space**: no pre-start build hook exists, so the
  core is a **std-only** binary (zero crates ⇒ `rustc -O` builds it in
  seconds with no network). Resolution order in `core_bridge.py`:
  `$KUYIM_CORE_BIN` / `bin/kuyim-core` → one-shot `rustc` build →
  exact Python mirror. TLS/transport stays Python because yt-dlp is a
  Python library (documented in `rust_core/README.md`).

### YouTube from datacenter IPs (the 2026 picture)

1. **JS challenges (nsig/SABR)**: need a JS runtime + `yt-dlp-ejs`
   scripts. `yt-dlp[default]` ships ejs; we enable
   `js_runtimes={"deno": {}, "node": {}}` (deno preferred if present,
   `nodejs-wheel` provides node ≥22 on the Space; apt nodejs is a
   second fallback in `packages.txt`).
2. **PO Tokens**: content-bound per video/session — a pasted static
   token is useless. We install `bgutil-ytdlp-pot-provider` (plugin,
   maintained by a yt-dlp maintainer) and point it at a provider
   *server* (`POT_PROVIDER_URL`, default `http://127.0.0.1:4416`).
   Clients `web/mweb/web_music/tv_simply/web_creator` need a GVS token;
   `tv/android_vr/web_embedded` don't.
3. **Player clients**: the default set can die with `LOGIN_REQUIRED`
   before PO flow starts. Our chain starts
   `mweb,tv,web_safari,android_vr` (env `YT_PLAYER_CLIENTS`), then a
   no-PO set (`tv,android_vr,web_embedded`), then a **no-cookies**
   retry (a signed-in account can be SABR-only while anonymous is
   not). Errors are classified (drm/region fail fast; botcheck/403/
   transient fall through to the next attempt/route).
4. **IP bot-checks are not cured by PO tokens.** From AWS/HF ranges
   you additionally need throwaway-account **cookies**
   (`YTDLP_COOKIE_FILE` secret — export from a fresh private window
   per the yt-dlp wiki, close it, never reopen with that jar) and/or
   a **non-datacenter proxy** (`YOUTUBE_PROXY`, or opt-in WARP
   egress). Expect to rotate cookies when they expire; the bot's
   `/ping` and Space logs show which leg is failing.
5. **Provider server placement**: bgutil's server is unauthenticated —
   bind it loopback. Inside the Space set `BGUTIL_SERVER_CMD` (full
   command, e.g. `node /data/bgutil/server/build/main.js` after
   cloning+building the provider repo; `app.py` spawns it) or point
   `POT_PROVIDER_URL` at a provider on a host the Space can reach
   privately. Keep plugin and server versions matched.

## 3. Deploy the audio engine (HF Space)

1. Create a **Gradio SDK** Space with **ZeroGPU** hardware
   (free accounts in good standing may host 2 ZeroGPU Spaces; PRO
   raises limits). Space repo root = contents of `Kuyim/server/`:
   ```bash
   git subtree split --prefix=Kuyim/server -b kuyim-space
   git push <your-space-remote> kuyim-space:main
   ```
   (or sync the folder any other way; `app.py` must sit at the root).
   The `deploy-server-hf.yml` workflow (§5) does exactly this subtree
   push on every `Kuyim/server/**` change once `HF_TOKEN` +
   `HF_SPACE_ID` are configured — prefer it over manual pushes.
2. Space **Secrets** (Settings → Variables and secrets):
   | Secret | Required | Notes |
   |---|---|---|
   | `KUYIM_API_TOKEN` | **yes** | `openssl rand -hex 32`. Without it `/api/v1/*` answers 503. Give the same value to GitHub Actions (below). |
   | `YTDLP_COOKIE_FILE` | recommended | Netscape jar *path* or inline text, throwaway account. |
   | `SOUNDCLOUD_COOKIE` | optional | Raw `Cookie:` header; enables OAuth search lane. |
   | `YOUTUBE_PROXY` | optional | Residential proxy URL for YouTube only. |
   | `POT_PROVIDER_URL` | optional | bgutil base URL (default loopback 4416). |
   | `BGUTIL_SERVER_CMD` | optional | Command to spawn a local bgutil server. |
   | `WARP_ENABLED=1` | optional | Opt-in Cloudflare WARP egress (accepts its terms). |
   | — | — | **No bot token on this Space.** The new bot runs only on tgcloud and uploads media bytes itself; the single bot token in the system is the OLD bot's, held only by the redirect Space (§4.1). |
   Non-secret tuning: `YT_PLAYER_CLIENTS`, `YOUTUBE_MUSIC_SEARCH=0`,
   `SEARCH_WAIT_SECONDS`, `YTDLP_REMOTE_COMPONENTS=ejs:github`,
   `KUYIM_CORE_BIN`.
3. Optional but recommended: run the **build-rust-core** workflow
   (repo Actions), download the `kuyim-core-linux-x86_64-musl`
   artifact, commit it as `Kuyim/server/bin/kuyim-core`, re-push the
   Space. Until then the Space builds with system `rustc` if present,
   else uses the Python mirror (check `/api/v1/health` → `"core"`).
4. Verify: open the Space (status tab), then
   `curl https://<space>.hf.space/api/v1/health`.

API (all Bearer except health; errors are `{error, message}`):

| Endpoint | Body | Returns |
|---|---|---|
| `POST /api/v1/search` | `{query, limit<=50}` | `{tracks:[public+sid+stream_path]}` |
| `POST /api/v1/tracks/register` | `{track}` | `{sid, track}` (rehydrates SC) |
| `POST /api/v1/tracks/by-id` | `{source, id}` | `{track}` (deep links) |
| `POST /api/v1/stream` | `{sid\|track, max_bytes}` | audio bytes + `X-Kuyim-*` headers |
| `GET /api/v1/s/{sid}?exp=&sig=` | — | audio bytes (HMAC-signed; Telegram inline fetch) |
| `POST /api/v1/recognize` | multipart `file=@…` | `{recognized, query, tracks}` |
| `POST /api/v1/lyrics` | `{artist, title, query}` | `{found:[text,artist,title]\|null}` |
| `POST /api/v1/related` | `{track, limit}` | `{tracks}` |
| `POST /api/v1/extract-audio` | `{url, max_bytes}` | audio bytes from any yt-dlp URL |
| `POST /api/v1/extract-media` | `{url, max_items<=10}` | post manifest: `{title, items:[{kind, ext, stream_path,…}]}` (photo/animation/video/audio, carousel-aware) |
| `GET /api/v1/media/{token}?exp=&sig=` | — | item bytes (≤29 MB; oversized video transcoded) |
| `POST /api/v1/playlist` | `{url, limit<=50}` | `{title, tracks}` from a YouTube playlist / SoundCloud set |
| `POST /api/v1/roundify` | multipart `file=@video` | square ≤512px, ≤60s MP4 for Telegram `video_note` |

Public tracks never contain provider secrets (no transcodings/auth);
full tracks stay server-side under `sid` (7-day in-memory registry —
bot re-registers after a restart).

## 4. Deploy the bot (tgcloud)

One-time:

1. In **@BotFather**: open (or create) the bot → **Serverless → ON** →
   **CLI Access → Access token** (`app<id>:<secret>` — *not* the Bot
   API token). Enable inline mode (`/setinline`; `/setinlinefeedback`
   to 100% if you want `chosen_inline_result` recorded).
2. Set the bot command menu to `start, help, search, lyrics, favorites,
   history, stats, ping` (BotFather `/setcommands`).
3. Clone this repo; `cd Kuyim/bot`; `npm ci`. Create `.env` locally
   (gitignored) with `SPACE_URL`, `KUYIM_API_TOKEN`, `ADMIN_IDS`, then
   `npm run gen-config` — or set the three as environment variables.
4. First link + deploy (schema and code are separate steps):
   ```bash
   npx tgcloud login            # interactive; stores token in .tgcloud/ (gitignored)
   npx tgcloud push tgcloud/schema.js
   npx tgcloud migrate          # creates the tables (answers the prompts)
   npx tgcloud push             # handlers/lib/endpoints/tasks + schedule
   npx tgcloud webhook          # platform-managed webhook should match
   ```

Day-to-day: edit → `npm run check && npm test` → `npx tgcloud push` →
(if `schema.js` changed) `npx tgcloud migrate`. Try a handler without
deploying: `npx tgcloud run handlers/message '{chat:{id:1,type:"private"},text:"hello"}'`
— note `run` executes for real (real queue/API effects); cleanup
task via `npx tgcloud run tasks/cleanup '{}'`.

`Kuyim/bot/` is the scaffolded project root (`npm create @tgcloud/bot
KuyimUZbot` layout): modules live under `tgcloud/` exactly as the CLI
0.3 expects, `package.json`/`tgcloud.jsonc`/`docs/`/`AGENTS.md` at the
root. There is intentionally **no `node_modules` in the deployed
bundle** — the CLI package is a devDependency used only locally/CI.

### 4.1 Retire the old bot (redirector)

`Kuyim/redirect-bot/` is a ~120-line polling bot. Deploy its contents
into the **old bot's Space**, replacing the legacy files, and set that
Space's secret `BOT_TOKEN` to the old bot's token. After that the old
bot answers every message with “👋 Biz ko‘chdik / Мы переехали / We
moved” (by the sender's language) and a button to @KuyimUZbot — it no
longer searches, downloads or logs anything. Or use the
`deploy-server-hf.yml` workflow with target `redirect`
(needs `HF_OLD_SPACE_ID`).

## 5. CI/CD (GitHub Actions)

- **`.github/workflows/deploy-tgcloud.yml`** — on push to `main`
  touching `Kuyim/bot/**`: syntax-check + bot tests, generate
  `lib/config.js` from secrets, `tgcloud fetch` → report pending
  schema (`migrate --local --dry-run`) → push `schema.js` →
  `migrate --safe` (dispatch input can switch to `dry-run`/`yes`) →
  full `tgcloud push`. The CLI token comes from the **`TG_CLOUD`**
  repository secret, mapped to `TGCLOUD_TOKEN` in env only — never
  echoed, never `--debug`, never written to disk.
  Required repo settings: secrets `TG_CLOUD`, `KUYIM_API_TOKEN`;
  variables `SPACE_URL`, `ADMIN_IDS`.
- **`.github/workflows/build-rust-core.yml`** — `cargo test` + static
  musl binary artifact on `rust_core/` changes.
- **`.github/workflows/server-ci.yml`** — server pytest suite (light
  deps, no torch/Gradio) on `Kuyim/server/**` changes.
- **`.github/workflows/deploy-server-hf.yml`** — on push to `main`
  touching `Kuyim/server/**`, subtree-splits `Kuyim/server/` and
  force-pushes it to the engine Space; manual dispatch target
  `redirect` deploys `Kuyim/redirect-bot/` to the old bot's Space.
  Required: secret `HF_TOKEN` (write token), variables
  `HF_SPACE_ID` (e.g. `ahmadjon09/kuyim`), `HF_OLD_SPACE_ID`.
- The legacy `.github/workflows/deploy.yml` was deleted together with
  the legacy files it deployed.

Data note: the tgcloud database starts empty — legacy SQLite/Postgres
caches (including Telegram `file_id`s) are **not** migrated. Users'
favorites/history start fresh; first play of each track re-uploads
once and then reuses `file_id` from `trackFiles`.

## 6. Bot behavior (vs legacy)

| Legacy | Kuyim bot |
|---|---|
| `/start` (lang detect + welcome) | same, language persisted in `users.language` |
| text = search, `/search`, numbered results + pagination | same; sessions in DB (survive across isolates/restarts) |
| tap number → download → send audio, lyrics/similar/share buttons | same (`dl:/pg:/lyr:/sim:` callbacks); first play streams bytes, later plays resend cached `file_id` |
| audio/voice/video → Shazam → search candidates | same flow via engine; `recognitions` cache by `file_unique_id` |
| link → cobalt/yt-dlp media download | music links → `/extract-audio`; X/Threads/Instagram/TikTok/etc. → `/extract-media` manifest rebuilt as a media album (photos→photo, GIFs→animation, videos→video, mixed carousels preserved) |
| inline mode with storage-chat uploads | inline `audio_url` = signed engine URL; `chosen_inline_result` records plays/history |
| `/lang`, `/help` sections, `/lyrics` | same (+ `/favorites`, `/history`, `/stats`, `/ping`, `/playlist`, `/round`, admin `/admin` + `/setspace` + `/setupbot`) |
| Mini App + admin panel web UI | Mini App *endpoints* (`search/library/stream`); admin panel in chat (stats refresh, maintenance toggle, cache clear, prune, bot-profile setup, engine URL). A static frontend can be added later under the tgcloud static config without touching handlers |
| (new) video → round video | reply `/round` to any video (or send a video with caption `/round`): engine crops/scales/trims it to a Telegram `video_note` and the bot sends it back |
| (new) YouTube playlist | `/playlist <link>` expands the playlist into the normal results list with a “Download all” button (sends up to 25 audios); a bare playlist link gets a one-line hint instead of a wrong single-track download |
| languages | **5**: uz · ru · en · **tr · tg** (`detectLang` maps `tg`/`tr` language codes; picker and profile texts cover all five) |
| group chats | noise gate: only commands, media, links, replies to the bot and @mentions are handled — plain chatter is ignored silently |
| bot profile | self-configuring: on the first admin message (and on `/setupbot`) the bot sets its name, per-language descriptions and localized command lists via the Bot API (`lib/botsetup.js`, versioned in settings) |
| old bot | replaced by `redirect-bot/` (§4): the old token now only answers “we moved” + a button to @KuyimUZbot |

Commands: `/start /help /lang /search /playlist /round /lyrics
/favorites /history /stats /ping /admin /setupbot /setspace`.
Maintenance mode (`settings.maintenance`, admin toggle) blocks
non-admins except `/start`+`/help`.

Admin fixes worth knowing: `ensureUser` now merges with the stored row
— `isAdmin = config ADMIN_IDS OR already-admin-in-DB`. Previously a
missing `ADMIN_IDS` in config overwrote DB admins to `false` on every
message, which broke every admin command. Set the `ADMIN_IDS` variable
(and/or keep the Space/bot env in sync) and use the panel buttons;
`/setupbot` re-applies names/descriptions/commands after text changes
(bump `BOT_PROFILE_VERSION` in `lib/profile-data.js` when they change).

## 7. Extending

**New music source (server)** — add `providers/<source>.py` exposing
`search(query, limit) -> [full tracks]` (dict shape in
`providers/tracks.py`) and, if it can stream directly,
`download_audio(track, max_bytes)`; then add one leg in
`providers/search.py` (parallel futures + deadline already handle it)
and map its entries with a `track_from_*` mapper like
`youtube_track_from_entry`. Ranking/registration/HTTP layers need no
changes — the bot only ever sees public tracks.

**New bot command** — add a `case` in `handlers/message.js` (parse via
`parseCommand`), buttons via `lib/keyboards.js` + a `parseCallback`
format + a `case` in `handlers/callback_query.js`. Bot-only strings go
in `EXTRA_TEXTS` (`lib/text.js`, all five languages); the 86 shared
keys regenerate from `bot/scripts/texts-source.json` with
`python3 Kuyim/bot/scripts/gen-texts.py`. Bot-profile strings live
with the command descriptions in `lib/text.js` (`cmd_*` keys) applied
by `lib/botsetup.js`. DB access
only through `lib/store.js`; engine access only through
`lib/server.js`. A new table = `schema.js` export → push schema →
migrate.

**New background job** — `tgcloud/tasks/<name>.js` + enqueue from any
module (`tasks.enqueue`, seconds, ≤24 h, ≤10/run) or a cron schedule
in `tgcloud.jsonc` (UTC). No timers exist in the runtime.

## 8. Local development & tests

```bash
# server (light deps; no torch/gradio/shazamio needed)
cd Kuyim/server && pip install pytest requests "yt-dlp[default,curl-cffi]" \
  starlette httpx python-multipart pillow mutagen
python -m pytest tests/ -q            # 51 tests: vectors, api, tracks, options, media/roundify/playlist

# rust core (shared vectors must pass here AND in Python)
cd rust_core && cargo test

# bot
cd Kuyim/bot && npm ci && npm run check && npm test   # 19 tests: i18n (5 langs), keyboards, bot profile data

# end-to-end smoke (no Telegram needed for the engine)
curl -H "Authorization: Bearer $KUYIM_API_TOKEN" \
  -d '{"query":"Artist Song"}' https://<space>.hf.space/api/v1/search
```

## 9. Honest limitations

- **No ffmpeg in tgcloud** (V8 isolate: no fs/WASM/child processes), so
  video→audio extraction and recognition decoding happen on the
  engine. The bot's side is classification, the 20 MB `getFile` cap,
  and rendering — see `lib/flow.js`.
- **X/Threads/Instagram extraction is best-effort.** Public X posts work
  via yt-dlp or the FxTwitter API; Instagram/Threads often require
  login cookies (`YTDLP_COOKIE_FILE` with an Instagram session) — the
  bot then shows the “needs login” style error instead of a broken
  file. GIFs attached to X tweets sometimes arrive as plain MP4
  “videos” (the source site itself converts them); the FxTwitter layer
  labels true GIFs as animations.
- **30 MB fetch cap** (tgcloud) vs 50 MB Telegram upload: tracks over
  budget are transcoded down the bitrate ladder (≤28 MB target)
  instead of failing; bitrate planning lives in the Rust core.
- **Recognition input ≤20 MB** (Telegram `getFile` cap) regardless of
  engine capability.
- **PO tokens don't fix datacenter IPs.** Cookies/proxy (or WARP) are
  still required from HF egress; expect periodic cookie rotation.
- **ZeroGPU quota is the visitor's.** The web Identify tab spends it;
  bot traffic deliberately doesn't use the GPU at all.
- **Signed inline URLs expire in 6 h** (results are cached 300 s, and
  the bot re-registers on demand), and the server track registry is
  in-memory — a Space restart invalidates `sid`s until the bot
  re-registers (it carries full public tracks in its DB, so this is
  automatic).

## 10. Troubleshooting ("bot is silent / search fails / commands missing")

The bot (tgcloud), the engine (HF Space) and the redirector (old Space)
are **three separate deployments with three separate configs**. Most
"outages" are exactly one missing value in exactly one of them:

| Symptom | Check |
|---|---|
| Search / recognize / links fail in the new bot, but the Space page itself loads | `KUYIM_API_TOKEN` must exist **twice, with the same value**: the HF Space secret (engine) **and** the GitHub Actions secret (CI bakes it into the deployed bot bundle). If only one is set you get 401s everywhere. Changing it requires a **redeploy** of the bot (re-run `deploy-tgcloud` workflow) — the already-deployed bundle does not change by itself. `/ping` in chat shows "token MISSING" when the Space side is unset; the deploy workflow now fails fast when the GitHub side is unset. |
| Everything answers "not configured" | `SPACE_URL` GitHub variable missing or wrong. Must be exactly `https://<user>-<space>.hf.space` (no `/api` suffix). `/admin` panel shows the effective engine URL + token + reachability. |
| `/admin` says "Admins only", bot commands/descriptions never appeared | `ADMIN_IDS` variable empty/wrong (your numeric Telegram id, e.g. from @userinfobot). Fallback: with **no** admins configured anywhere, the first `/setupbot` (or `/admin`) sent in a **private** chat claims admin and auto-applies the bot profile (names, localized descriptions + commands). Telegram may cache command lists per chat — reopen the chat after setup. |
| Old bot stopped answering entirely | The old bot's Space must run `redirect-bot/` (workflow dispatch `deploy-server-hf` → target `redirect`) with secret `BOT_TOKEN` = the **old** bot token. `HF_SPACE_ID` (engine) and `HF_OLD_SPACE_ID` (redirector) must be **different** Spaces — the workflow now refuses to deploy when they are equal. The redirector's Space page shows "BOT_TOKEN secret is NOT set" when idle. |
| Music links work but X/Threads video links fail | Token/URL are fine then; the usual cause is a login-required post (Instagram/Threads cookies via `YTDLP_COOKIE_FILE`), a deleted/private post, or region blocking. Check the Space logs for the provider error... |
| Search works, one specific track fails | Protected/DRM/region-locked version — pick another result (the bot already hides known-protected ones). |

Quick in-chat self-checks: `/ping` (engine reachable + token state),
`/admin` (engine URL, token set?, profile version, user/cache counts),
`/setupbot` (re-apply names/descriptions/commands).
