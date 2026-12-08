#!/bin/bash
# Mint a short-lived installation token for the opencode bot GitHub App and
# print it on stdout (no other output on success, so callers can capture it).
# Env: OPENCODE_BOT_APP_ID, OPENCODE_BOT_INSTALLATION_ID, OPENCODE_BOT_PRIVATE_KEY
# (PEM with \n escapes, same convention as GH_APP_PRIVATE_KEY). The key may
# also arrive as a file when OPENCODE_BOT_KEY_FILE is set; the env value wins.
# Exit 3 means no configuration was found anywhere: the caller falls back to
# ambient gh auth. Exit 6 means configuration was found but is broken
# (unparsable IDs or key, missing key file): the caller fails loud instead of
# silently posting under the wrong identity. Exits 4/5 are tool and API
# failures, also loud. The token is never logged or stored.
# ponytail: duplicates the JWT section of github-auth.sh instead of sharing it.
# That script owns the Hermes runtime login; this one only mints a token for a
# single bridge run. Sharing would couple the bot's failure mode to boot auth.
set -eu

# Cron scrubs secrets from the script env, but the profile .env still holds
# them (same reason wiki-source-snapshot.py reads NOTION_API_KEY from the
# file). Fill any unset OPENCODE_BOT_* value from that file before checking.
BOT_ENV_FILE="${OPENCODE_BOT_ENV_FILE:-${HERMES_HOME:-/opt/data}/.env}"
if [ -f "$BOT_ENV_FILE" ] && [ -r "$BOT_ENV_FILE" ]; then
    [ -n "${OPENCODE_BOT_APP_ID:-}" ] || OPENCODE_BOT_APP_ID=$(
        sed -n 's/^OPENCODE_BOT_APP_ID=//p' "$BOT_ENV_FILE" | tail -1)
    [ -n "${OPENCODE_BOT_INSTALLATION_ID:-}" ] || OPENCODE_BOT_INSTALLATION_ID=$(
        sed -n 's/^OPENCODE_BOT_INSTALLATION_ID=//p' "$BOT_ENV_FILE" | tail -1)
    [ -n "${OPENCODE_BOT_PRIVATE_KEY:-}" ] || OPENCODE_BOT_PRIVATE_KEY=$(
        sed -n 's/^OPENCODE_BOT_PRIVATE_KEY=//p' "$BOT_ENV_FILE" | tail -1)
fi

# Anything set by now counts as an attempted configuration, even a lone key
# file path or garbage: broken config exits 6, only a fully empty
# configuration exits 3 (ambient fallback OK).
if [ -z "${OPENCODE_BOT_APP_ID:-}${OPENCODE_BOT_INSTALLATION_ID:-}${OPENCODE_BOT_PRIVATE_KEY:-}${OPENCODE_BOT_KEY_FILE:-}" ]; then
    exit 3
fi
case "${OPENCODE_BOT_APP_ID:-}" in ''|*[!0-9]*) exit 6 ;; esac
case "${OPENCODE_BOT_INSTALLATION_ID:-}" in ''|*[!0-9]*) exit 6 ;; esac
if [ -n "${OPENCODE_BOT_KEY_FILE:-}" ] && [ -z "${OPENCODE_BOT_PRIVATE_KEY:-}" ]; then
    [ -f "$OPENCODE_BOT_KEY_FILE" ] && [ -r "$OPENCODE_BOT_KEY_FILE" ] \
        || exit 6
    OPENCODE_BOT_PRIVATE_KEY=$(cat "$OPENCODE_BOT_KEY_FILE")
fi
[ -n "$OPENCODE_BOT_PRIVATE_KEY" ] || exit 6
printf '%s' "$OPENCODE_BOT_PRIVATE_KEY" | sed 's/\\n/\n/g' \
    | openssl pkey -noout >/dev/null 2>&1 || exit 6

for cmd in openssl curl python3; do command -v "$cmd" >/dev/null || exit 4; done

PRIVATE_KEY=$(printf '%s' "$OPENCODE_BOT_PRIVATE_KEY" | sed 's/\\n/\n/g')
NOW=$(date +%s)
EXP=$((NOW + 600))
b64url() { base64 -w0 | tr '+/' '-_' | tr -d '='; }
HEADER=$(printf '%s' '{"alg":"RS256","typ":"JWT"}' | b64url)
PAYLOAD=$(printf '%s' "{\"iat\":$NOW,\"exp\":$EXP,\"iss\":\"$OPENCODE_BOT_APP_ID\"}" | b64url)
SIGNATURE=$(printf '%s' "$HEADER.$PAYLOAD" \
    | openssl dgst -sha256 -sign <(printf '%s' "$PRIVATE_KEY") -binary 2>/dev/null | b64url) \
    || exit 4
JWT="$HEADER.$PAYLOAD.$SIGNATURE"

RESP=$(curl -s -w "\n%{http_code}" -X POST \
    -H "Authorization: Bearer $JWT" \
    -H "Accept: application/vnd.github+json" \
    "https://api.github.com/app/installations/$OPENCODE_BOT_INSTALLATION_ID/access_tokens")
unset JWT
HTTP_CODE=$(printf '%s' "$RESP" | tail -1)
[ "$HTTP_CODE" = "201" ] || exit 5
TOKEN=$(printf '%s' "$RESP" | sed '$d' \
    | python3 -c "import sys,json; print(json.load(sys.stdin).get('token',''))")
[ -n "$TOKEN" ] || exit 5
printf '%s' "$TOKEN"
unset TOKEN
