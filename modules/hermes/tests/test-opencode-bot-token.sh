#!/bin/bash
# Unit tests for opencode-bot-token.sh: incomplete configuration refuses
# silently, an unparsable key refuses, and nothing secret is printed.
# The happy path needs a real App key plus network, so it is verified by hand,
# not here: minting against api.github.com is not a CI job.
set -euo pipefail

RED='\033[0;31m' GREEN='\033[0;32m' NC='\033[0m'
pass=0 fail=0
ok()   { echo -e "  ${GREEN}PASS${NC} $1"; pass=$((pass+1)); }
nope() { echo -e "  ${RED}FAIL${NC} $1 — $2"; fail=$((fail+1)); }

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
TOKEN_SCRIPT="$SCRIPT_DIR/../scripts/opencode-bot-token.sh"

sandbox=$(mktemp -d)
trap 'rm -rf "$sandbox"' EXIT

run_token() {
    env -u OPENCODE_BOT_APP_ID -u OPENCODE_BOT_INSTALLATION_ID \
        -u OPENCODE_BOT_PRIVATE_KEY -u OPENCODE_BOT_KEY_FILE \
        -u OPENCODE_BOT_ENV_FILE \
        "$@" bash "$TOKEN_SCRIPT"
}

out=$(run_token 2>/dev/null || true)
[ -z "$out" ] && ok "empty env prints nothing" || nope "empty env prints nothing" "$out"
if run_token >/dev/null 2>&1; then
    nope "empty env exits non-zero" "exit 0"
else
    ok "empty env exits non-zero"
fi

if run_token OPENCODE_BOT_APP_ID=abc OPENCODE_BOT_INSTALLATION_ID=2000002 \
    OPENCODE_BOT_PRIVATE_KEY=x >/dev/null 2>&1; then
    nope "non-numeric app id refuses" "exit 0"
else
    ok "non-numeric app id refuses"
fi

rc=0; run_token >/dev/null 2>&1 || rc=$?
[ "$rc" -eq 3 ] && ok "empty env exits 3 (ambient fallback)" || nope "empty-env exit code" "$rc"

rc=0; run_token OPENCODE_BOT_APP_ID=1000001 OPENCODE_BOT_INSTALLATION_ID=2000002 \
    OPENCODE_BOT_PRIVATE_KEY="not-a-key" >/dev/null 2>&1 || rc=$?
[ "$rc" -eq 6 ] && ok "present-but-bad key exits 6 (fail loud)" || nope "bad-key exit code" "$rc"

rc=0; run_token OPENCODE_BOT_KEY_FILE="$sandbox/no-such-key.pem" >/dev/null 2>&1 || rc=$?
[ "$rc" -eq 6 ] && ok "missing key file exits 6 (fail loud)" || nope "missing-file exit code" "$rc"

if run_token OPENCODE_BOT_APP_ID=1000001 OPENCODE_BOT_INSTALLATION_ID=2000002 \
    OPENCODE_BOT_PRIVATE_KEY="not-a-key" >/dev/null 2>&1; then
    nope "unparsable key refuses" "exit 0"
else
    ok "unparsable key refuses"
fi

out=$(run_token OPENCODE_BOT_APP_ID=1000001 OPENCODE_BOT_INSTALLATION_ID=2000002 \
    OPENCODE_BOT_PRIVATE_KEY="not-a-key" 2>/dev/null || true)
[ -z "$out" ] && ok "refusal prints no token-shaped stdout" || nope "refusal stdout" "$out"

printf '%s\n' 'OPENCODE_BOT_APP_ID=1000001' 'OPENCODE_BOT_INSTALLATION_ID=2000002' \
    'OPENCODE_BOT_PRIVATE_KEY=not-a-real-key' > "$sandbox/bot.env"
if run_token OPENCODE_BOT_ENV_FILE="$sandbox/bot.env" >/dev/null 2>&1; then
    nope "unparsable file key refuses" "exit 0"
else
    ok "unparsable file key refuses"
fi

echo "Results: $pass passed, $fail failed"
[ "$fail" -eq 0 ]
