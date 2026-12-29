#!/bin/bash
# Portfolio sync — deterministic REST call, zero LLM tokens.
# curl → pp-sync-all → done. Cron runs this via no_agent: true.
set -euo pipefail

log()  { echo "[portfolio-sync] $(date -Iseconds) $*" >&2; }

ENDPOINT="http://portfolio-tracker:8081/tools/pp-sync-all"

log "triggering sync via $ENDPOINT"

RESP=$(curl -s -w "\n%{http_code}" -X POST "$ENDPOINT" \
    -H "Content-Type: application/json" \
    -d '{}' \
    --max-time 300 2>&1)

HTTP_CODE=$(echo "$RESP" | tail -1)
BODY=$(echo "$RESP" | sed '$d')

log "HTTP $HTTP_CODE"

if [ "$HTTP_CODE" != "200" ]; then
    log "ERROR: sync failed — HTTP $HTTP_CODE"
    echo "$BODY" >&2
    exit 1
fi

# Log a compact summary.
# The program is read by a QUOTED heredoc, so bash performs no expansion and no
# quote removal on it, and it reaches python3 byte-identical. Passing the same
# text through `python3 -c "..."` mangles every quote inside it: double-quoted
# dict keys arrive as bare identifiers and raise SyntaxError, which the
# `2>/dev/null || true` below swallows, so the script would exit 0 having
# printed nothing at all. Keep the quoting out of bash's reach.
read -r -d '' PARSE_PROG <<'PARSE_EOF' || true
import datetime, json, os, sys


def prices_overdue(errors, updated):
    """Record since when each price is missing; True when one is missing for 3 days, or none was updated."""
    path = os.environ['PRICE_MISSES_FILE']
    try:
        with open(path) as f:
            before = json.load(f)
    except (OSError, json.JSONDecodeError):
        before = {}
    today = datetime.date.today()
    since = {name: before.get(name, today.isoformat()) for name in {str(e).split(':')[0] for e in errors}}
    try:
        with open(path, 'w') as f:
            json.dump(since, f)
    except OSError:
        return True  # cannot count the days, so report every miss
    return bool(since) and (not updated or any(
        (today - datetime.date.fromisoformat(day)).days >= 3 for day in since.values()))


try:
    data = json.load(sys.stdin)
    # The sync can abort before it assembles a payload (an Actual Budget outage
    # throws out of fetchBudget). Report that reason first: without it the log
    # showed only placeholders and the aborting cause was lost entirely.
    if data.get('error'):
        print(f'  error: {data["error"]}')
    targets = data.get('sync_targets', [])
    for t in targets:
        name = t.get('name', '?')
        status = t.get('status', '?')
        delta = t.get('delta', 0)
        print(f'  {name}: {status} (delta={delta})')
        if t.get('error'):
            print(f'    {t["error"]}')
        if t.get('pending_accounts'):
            print(f'    pending loan confirmation: {", ".join(t["pending_accounts"])} (excluded until answered in Dots)')
    # Every remote leg, not just pull/push: the IBKR flex legs fail silently
    # the same way and on their own token expiry. `or '?'` and `or ''` cover an
    # explicit null as well as a missing key, so a null never prints `None`.
    for leg in ('pull', 'push', 'flex_pull', 'flex_import', 'taxonomy_export',
                'portfolio_status', 'deposit_matches', 'price_update'):
        r = data.get(leg)
        if leg == 'flex_import' and isinstance(r, dict):
            # Same allowance as cashMatches in the tracker's cash-checks.js.
            for c in r.get('cash_checks') or []:
                gap = c['recorded'] - c['broker']
                verdict = 'matches IBKR' if abs(gap) < 0.051 else f'IBKR has {c["broker"]:.2f} (gap {gap:+.2f})'
                print(f'  {c["currency"]} cash on {c["date"]}: {c["recorded"]:.2f}, {verdict}')
        if leg == 'deposit_matches':
            # A list, one entry per flex deposit handed to the expense tracker;
            # empty on a run with no deposit, which is not worth a line.
            entries = [d for d in (r if isinstance(r, list) else []) if isinstance(d, dict)]
            failed = [d for d in entries if d.get('error')]
            if failed:
                parts = []
                for d in failed:
                    amount = (d.get('amount_cents') or 0) / 100
                    parts.append(f"{d.get('currency', '?')} {amount:.2f} on {d.get('date', '?')}: {d['error']}")
                print(f'  {leg}: error ({"; ".join(parts)})')
            elif entries:
                n = sum(1 for d in entries if d.get('matched') == 1)
                print(f'  {leg}: ok ({n} of {len(entries)} rebooked)')
            continue
        if leg == 'portfolio_status' and isinstance(r, dict) and r.get('error'):
            # tools.js stores a failed status fetch as {error: msg} and no other
            # leg or consumer reads it, so surface it here too or the run is clean.
            print(f'  {leg}: error ({r["error"]})')
            continue
        if not isinstance(r, dict):
            # Absent, or an explicit null: render the placeholder. For
            # taxonomy_export this means the deployment does not export taxonomies.
            print(f'  {leg}: ? ()')
            continue
        status = r.get('status') or r.get('success')
        detail = r.get('detail') or r.get('error') or ''
        # A flex leg this deployment never configured is not a failure. The MCP
        # surface skips it via the `skipped` flag set by pullFlexXml; match that
        # here, and also accept the bare error string so both surfaces agree.
        if r.get('skipped') or detail == 'Not configured':
            # A skip with a real reason (IBKR 1003, statement not available)
            # is not a failure either, but it gets one line so the leg still
            # shows in the daily summary. It does not match FAILED below.
            if detail and detail != 'Not configured':
                print(f'  {leg}: skipped ({detail})')
            continue
        # taxonomy_export reports "skipped" per configuration gap, which is
        # configuration absence rather than a failed write, so it must not warn
        # on every run. Its "partial" shape carries the real problem in errors[].
        if leg == 'taxonomy_export' and status == 'skipped':
            continue
        if leg == 'taxonomy_export':
            # The sheet changes only when the owner approves the card in Dots, after this run.
            waiting, before = r.get('awaiting') or [], r.get('previous')
            if waiting:
                print(f'  {leg}: waiting ({", ".join(waiting)} not written until approved in Dots)')
            if before:
                why = f' - {"; ".join(before["errors"])}' if before.get('errors') else ''
                print(f'  {leg}: the update of {before["at"][:10]} was {before["outcome"]}{why}')
            if waiting and not r.get('errors'):
                continue
        if leg.startswith('flex') and status is True:
            status = 'ok'
        elif leg.startswith('flex') and status is False:
            status = 'error'
        # PpClient.importIbkr always sets status:"ok" and reports per-item
        # failures in a separate errors[] list, so a dropped import looks like a
        # success here unless the list itself is surfaced.
        item_errors = r.get('errors') or []
        overdue = True
        if leg == 'price_update':
            overdue = prices_overdue(item_errors, r.get('updated_securities'))
        if leg in ('flex_import', 'taxonomy_export', 'price_update') and item_errors:
            # flex_import: PpClient always sets status:"ok" and reports per-item
            # failures in errors[]. taxonomy_export: status "partial" carries the
            # per-cell failures there. price_update: status "partial" carries the
            # per-security failures there. All render as an error, not a success.
            n = len(item_errors)
            if leg == 'taxonomy_export':
                noun, plural, verb = 'cell', 'cells', 'to write'
            elif leg == 'price_update':
                noun, plural, verb = 'security', 'securities', 'to update'
            else:
                noun, plural, verb = 'item', 'items', 'to import'
            print(f'  {leg}: {"error" if overdue else "warning"} ({n} {noun if n == 1 else plural} failed {verb} - '
                  f'{"; ".join(str(e) for e in item_errors)})')
            continue
        # The silent-drop route: PpClient skips items at four sites that never
        # touch errors[] (PpClient.java), so {0 imported, N skipped, errors: []}
        # rendered byte-identical to a healthy run. Only flag a total drop, since
        # skipping some items alongside a real import is normal.
        if leg == 'flex_import' and not item_errors:
            # Parenthesised, not backslash-continued: the heredoc is quoted so the
            # backslash would reach Python as a literal continuation character.
            imported = ((r.get('trades_imported') or 0)
                        + (r.get('dividends_imported') or 0)
                        + (r.get('other_imported') or 0))
            skipped = r.get('items_skipped') or 0
            if imported == 0 and skipped > 0:
                print(f'  {leg}: error (nothing imported - all {skipped} item{"" if skipped == 1 else "s"} skipped)')
                continue
        print(f'  {leg}: {status if status is not None else "?"} ({detail})')
except Exception as e:
    print(f'  (parse error: {e})')
PARSE_EOF

export PRICE_MISSES_FILE="${PRICE_MISSES_FILE:-/opt/data/cron/portfolio-price-misses.json}"
SUMMARY=$(echo "$BODY" | python3 -c "$PARSE_PROG" 2>/dev/null || true)
[ -n "$SUMMARY" ] && printf '%s\n' "$SUMMARY"

log "sync complete"

# Hermes judges a no_agent script cron by its exit code alone (#81), so a step
# that printed an error line must fail the run. A price missing for less than three
# days prints a warning line instead. An all-skipped flex import is a
# quiet day with nothing new to import, so it stays a warning.
# No grep -q: exiting early could SIGPIPE the writer, which pipefail turns into "no match".
FAILED=$(printf '%s\n' "$SUMMARY" | grep -v 'nothing imported - all' \
    | grep -E '^  (error:|\(parse error|.*: error \()' || true)
if [ -n "$FAILED" ]; then
    # An expired or missing OneDrive login fails pull/push. Log in again and
    # rerun once; ONEDRIVE_RELOGGED stops a second login if that rerun fails too.
    if [ -z "${ONEDRIVE_RELOGGED:-}" ] && printf '%s\n' "$FAILED" \
        | grep -E '^  (pull|push): error \((Token HTTP 400|OneDrive refresh token not found)' >/dev/null; then
        log "OneDrive login expired; logging in again"
        if ${ONEDRIVE_LOGIN:-python3 "$(dirname "$0")/onedrive-login.py"}; then
            ONEDRIVE_RELOGGED=1 exec bash "$0" "$@"
        fi
    fi
    log "ERROR: a sync step failed"
    exit 1
fi
