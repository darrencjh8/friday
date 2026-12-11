#!/bin/bash
# Unit tests for opencode-gh: it must run the real gh binary, never a PATH
# shadow (friday-os bin/opencode/gh execs back into opencode-gh, so a bare
# `gh` lookup recurses forever), and it must pass the minted token through.
set -euo pipefail

RED='\033[0;31m' GREEN='\033[0;32m' NC='\033[0m'
pass=0 fail=0
ok()   { echo -e "  ${GREEN}PASS${NC} $1"; pass=$((pass+1)); }
nope() { echo -e "  ${RED}FAIL${NC} $1 — $2"; fail=$((fail+1)); }

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
GH_SCRIPT="$SCRIPT_DIR/../scripts/opencode-gh"

sandbox=$(mktemp -d)
trap 'rm -rf "$sandbox"' EXIT
mkdir -p "$sandbox/shadow" "$sandbox/real"

cat > "$sandbox/shadow/gh" <<'EOF'
#!/bin/bash
echo "SHADOWED gh called: $*"
exit 99
EOF
cat > "$sandbox/real/gh" <<'EOF'
#!/bin/bash
echo "real-gh args:$* token:${GH_TOKEN:-none}"
EOF
cat > "$sandbox/mint-ok.sh" <<'EOF'
#!/bin/bash
printf 'test-token-123'
EOF
cat > "$sandbox/mint-fail.sh" <<'EOF'
#!/bin/bash
exit 3
EOF
chmod +x "$sandbox/shadow/gh" "$sandbox/real/gh" "$sandbox/mint-ok.sh" "$sandbox/mint-fail.sh"

run_gh() {
    env -u GH_TOKEN -u GITHUB_TOKEN \
        PATH="$sandbox/shadow:$PATH" \
        OPENCODE_REAL_GH="$sandbox/real/gh" \
        OPENCODE_BOT_TOKEN_SCRIPT="$sandbox/mint-ok.sh" \
        bash "$GH_SCRIPT" "$@"
}

out=$(run_gh pr view 610 2>&1) && rc=0 || rc=$?
[ "$rc" -eq 0 ] && ok "shadowed PATH still runs (exit 0)" || nope "shadowed PATH still runs (exit 0)" "$out"
case "$out" in
    *"real-gh args:pr view 610 token:test-token-123"*) ok "real gh gets args + minted token" ;;
    *) nope "real gh gets args + minted token" "$out" ;;
esac
case "$out" in
    *SHADOWED*) nope "PATH shadow gh is never called" "$out" ;;
    *) ok "PATH shadow gh is never called" ;;
esac

out=$(env PATH="$sandbox/shadow:$PATH" OPENCODE_REAL_GH="$sandbox/no-such/gh" \
    OPENCODE_BOT_TOKEN_SCRIPT="$sandbox/mint-ok.sh" bash "$GH_SCRIPT" --version 2>&1) && rc=0 || rc=$?
[ "$rc" -ne 0 ] && ok "missing real gh fails loud" || nope "missing real gh fails loud" "$out"
case "$out" in
    *SHADOWED*) nope "missing real gh does not fall back to shadow" "$out" ;;
    *) ok "missing real gh does not fall back to shadow" ;;
esac

out=$(env PATH="$sandbox/shadow:$PATH" OPENCODE_REAL_GH="$sandbox/real/gh" \
    OPENCODE_BOT_TOKEN_SCRIPT="$sandbox/mint-fail.sh" bash "$GH_SCRIPT" --version 2>&1) && rc=0 || rc=$?
[ "$rc" -ne 0 ] && ok "mint failure stops before gh" || nope "mint failure stops before gh" "$out"
case "$out" in
    *real-gh*) nope "mint failure never calls real gh" "$out" ;;
    *) ok "mint failure never calls real gh" ;;
esac

echo "Results: $pass passed, $fail failed"
[ "$fail" -eq 0 ]
