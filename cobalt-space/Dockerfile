# Self-hosted cobalt (https://github.com/imputnet/cobalt) as a Hugging Face Docker Space.
# The Musics bot uses it to download videos/photos from links (COBALT_API_URL secret).
FROM ghcr.io/imputnet/cobalt:11

ENV API_PORT=9000
COPY --chown=node:node start.sh /app/start.sh

CMD ["sh", "/app/start.sh"]
