---
title: Kuyim Redirect Bot
emoji: 👋
colorFrom: blue
colorTo: indigo
sdk: gradio
app_file: app.py
license: mit
---

# Redirect bot (old bot → @KuyimUZbot)

The legacy bot is retired. Deploy the contents of this folder into the
**old bot's Space** (replacing its files) and set the Space secret
`BOT_TOKEN` to the old bot's token. From then on, anyone who writes to
the old bot receives a "we moved" message (uz/ru/en by their Telegram
language) with a button to **@KuyimUZbot** — the old bot serves nothing
else. Optional secret `NEW_BOT_USERNAME` overrides the target username
(default `KuyimUZbot`).

The repo workflow `.github/workflows/deploy-server-hf.yml` can also
deploy this folder to the old Space (workflow_dispatch → target
`redirect`, needs `HF_OLD_SPACE_ID` variable).
