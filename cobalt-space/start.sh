#!/bin/sh
# Hugging Face sets SPACE_HOST (e.g. user-cobalt.hf.space); cobalt needs its public URL.
export API_URL="${API_URL:-https://${SPACE_HOST}/}"

# If the COBALT_API_KEY secret is set, only requests with that key are accepted.
if [ -n "$COBALT_API_KEY" ]; then
    printf '{"%s":{"name":"musics-bot","limit":"unlimited"}}' "$COBALT_API_KEY" > /tmp/keys.json
    export API_KEY_URL="file:///tmp/keys.json"
    export API_AUTH_REQUIRED=1
fi

exec node src/cobalt
