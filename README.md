# Musics → Kuyim

The legacy single-file bot that used to live at the repository root has
been **removed**. Everything now lives in [`Kuyim/`](Kuyim/README.md):

| Folder | What it is |
|---|---|
| [`Kuyim/bot/`](Kuyim/bot) | Telegram bot **@KuyimUZbot** on Telegram Serverless (tgcloud) — handlers, Mini App endpoints, SQLite schema |
| [`Kuyim/server/`](Kuyim/server) | Audio engine on a Hugging Face Space (Gradio + ZeroGPU): search, recognition, streaming, media posts, playlist, round-video — Rust core + Python providers |
| [`Kuyim/redirect-bot/`](Kuyim/redirect-bot) | Tiny redirector for the retired old bot: anyone writing to it gets a “we moved” message pointing to @KuyimUZbot |

Deployment is automated:

- `.github/workflows/deploy-tgcloud.yml` — bot → Telegram Serverless
  (on changes under `Kuyim/bot/`)
- `.github/workflows/deploy-server-hf.yml` — audio engine → HF Space
  (on changes under `Kuyim/server/`; manual dispatch also deploys the
  redirect bot to the old Space)
- `.github/workflows/build-rust-core.yml` — Rust core tests + static
  binary artifact
- `.github/workflows/server-ci.yml` — server test suite

Full architecture, secrets setup (HF Space secrets, `TG_CLOUD`,
`HF_TOKEN`, `SPACE_URL`, `ADMIN_IDS`), and extension guides:
[`Kuyim/README.md`](Kuyim/README.md).
