#!/bin/sh
# Two-way folder sync between the server and the hermes machine (the laptop),
# run on the server every minute while hermes lives on the laptop:
#   server -> laptop  expense-tracker's data/ (dedup.db, wiki-proposals.jsonl,
#                     ...), which the laptop's hermes mounts read-only;
#   laptop -> server  hermes's wiki/entities/accounts, which expense-tracker and
#                     portfolio-tracker mount read-only at /wiki/accounts.
#
# It does nothing unless HERMES_TARGET is friday-laptop. Before cutover the
# laptop's accounts copy is empty or stale and must never reach the server, and
# a deploy back to the server recreates this container idle.
#
# After ALERT_AFTER failed runs in a row it alerts once, and once more when a run
# succeeds again: to the Hermes notify webhook, and by email when SMTP_USERNAME,
# SMTP_PASSWORD and ALERT_EMAIL_TO are set. The webhook is hermes on the laptop,
# so when the laptop is down only the email arrives.
#
# It also asks Hermes for its health over SSH, because the folders keep syncing
# when only Hermes has stopped. That alert goes by email alone.
#
# It also watches the Dots gateway, which Tailscale Funnel publishes to the
# internet: when hermes has logged DOTS_PROBE_ALERT_AT or more refused requests
# in the last hour, it emails once with the top sources, and arms again once the
# hour is back under the threshold.
set -u

: "${LAPTOP_LAN_HOST:?}"
HERMES_TARGET="${HERMES_TARGET:-server}"
LAPTOP_SSH_USER="${LAPTOP_SSH_USER:-darren}"
LAPTOP_SSH_PORT="${LAPTOP_SSH_PORT:-2222}"
STATE_DIR="${STATE_DIR:-/state}"
SNAPSHOT_DIR="${SNAPSHOT_DIR:-/tmp/hermes-sync-snapshot}"
ET_DATA_DIR="${ET_DATA_DIR:-/home/runner/data/expense-tracker/data}"
ACCOUNTS_DIR="${ACCOUNTS_DIR:-/home/runner/data/hermes/data/home/wiki/entities/accounts}"
HERMES_DATA_DIR="${HERMES_DATA_DIR:-/home/runner/data/hermes/data}"
INTERVAL="${HERMES_SYNC_INTERVAL:-60}"
SMTP_URL="${SMTP_URL:-smtps://smtp.zoho.com:465}"
ALERT_AFTER="${HERMES_SYNC_ALERT_AFTER:-10}"
PROBE_ALERT_AT="${DOTS_PROBE_ALERT_AT:-5}"
# 0 runs forever; the tests set a count.
RUNS="${HERMES_SYNC_RUNS:-0}"

log() { echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) hermes-sync: $*"; }

if [ "$HERMES_TARGET" != friday-laptop ]; then
  log "idle: HERMES_TARGET is $HERMES_TARGET, not friday-laptop"
  [ "$RUNS" -gt 0 ] && exit 0
  exec sleep infinity
fi

for tool in rsync ssh sqlite3 curl openssl; do
  if ! command -v "$tool" >/dev/null; then
    # ponytail: installs the tools at every start (needs the Alpine mirror), as
    # lan-guard does; bake an image if the server must boot without internet.
    apk add --no-cache rsync openssh-client sqlite curl openssl >/dev/null
    break
  fi
done

SSH="ssh -p $LAPTOP_SSH_PORT -i $STATE_DIR/laptop_ssh_key -o BatchMode=yes -o IdentitiesOnly=yes -o ConnectTimeout=10 -o StrictHostKeyChecking=accept-new -o UserKnownHostsFile=$STATE_DIR/known_hosts"
REMOTE="$LAPTOP_SSH_USER@$LAPTOP_LAN_HOST"

sync_once() {
  # A live SQLite file copied byte by byte can tear mid-write, so each database
  # goes through SQLite's backup API into a snapshot first. The snapshot is put
  # in rollback-journal mode so hermes can open it from a read-only mount
  # without the -wal and -shm files.
  rm -rf "$SNAPSHOT_DIR" && mkdir -p "$SNAPSHOT_DIR" || return 1
  for db in "$ET_DATA_DIR"/*.db; do
    [ -f "$db" ] || continue
    snap="$SNAPSHOT_DIR/$(basename "$db")"
    sqlite3 "$db" ".backup '$snap'" || return 1
    sqlite3 "$snap" "PRAGMA journal_mode=DELETE" >/dev/null || return 1
  done

  # Server -> laptop. --delete stays inside the laptop's copy of this one
  # directory, which nothing on the laptop writes, so it mirrors the server.
  # Excluded files (the snapshots) are never deleted by it.
  rsync -a --delete --mkpath --chmod=a+rX \
    --exclude='*.db' --exclude='*.db-wal' --exclude='*.db-shm' --exclude='*.db-journal' \
    -e "$SSH" "$ET_DATA_DIR/" "$REMOTE:$ET_DATA_DIR/" || return 1
  rsync -a --mkpath --chmod=a+rX -e "$SSH" "$SNAPSHOT_DIR/" "$REMOTE:$ET_DATA_DIR/" || return 1

  # Laptop -> server. Never --delete: an empty or half-copied laptop directory
  # must not be able to remove the server's mappings. --update also skips any
  # file that is newer on the server. A mapping deleted on the laptop therefore
  # stays on the server until it is removed there by hand.
  #
  # The read passes through hermes's data/ (0700, owned by the container user),
  # which needs o+x for the SSH user. Hermes resets it to 0700 when it starts,
  # so a refused read grants that traverse bit again through a root container
  # on the laptop and retries once. o+x still does not let data/ be listed.
  rsync -a --update -e "$SSH" "$REMOTE:$ACCOUNTS_DIR/" "$ACCOUNTS_DIR/" && return 0
  log "accounts read refused; granting traverse on hermes data/ and retrying"
  $SSH "$REMOTE" "docker run --rm --network none -v '$HERMES_DATA_DIR:/d' alpine:3 chmod o+x /d" || return 1
  rsync -a --update -e "$SSH" "$REMOTE:$ACCOUNTS_DIR/" "$ACCOUNTS_DIR/" || return 1
}

email() {
  if [ -z "${SMTP_USERNAME:-}" ] || [ -z "${SMTP_PASSWORD:-}" ] || [ -z "${ALERT_EMAIL_TO:-}" ]; then
    log "email settings unset, not emailing"
    return 0
  fi
  mail="${TMPDIR:-/tmp}/hermes-sync-alert.eml"
  printf 'From: Friday <%s>\r\nTo: %s\r\nSubject: %s\r\n\r\n%s\r\n' \
    "$SMTP_USERNAME" "$ALERT_EMAIL_TO" "$1" "$2" > "$mail" || return 0
  # The password reaches curl as a config line on stdin, never on its command line.
  printf 'user = "%s:%s"\n' "$SMTP_USERNAME" "$SMTP_PASSWORD" \
    | curl -sS -m 30 --ssl-reqd --url "$SMTP_URL" -K - \
        --mail-from "$SMTP_USERNAME" --mail-rcpt "$ALERT_EMAIL_TO" -T "$mail" >/dev/null \
    || log "email not delivered"
  rm -f "$mail"
}

notify() {
  email "$2" "$1"
  if [ -z "${NOTIFY_URL:-}" ]; then
    log "NOTIFY_URL unset, not alerting: $1"
    return 0
  fi
  # The messages are fixed strings without quotes, so no JSON escaping needed.
  body="{\"message\":\"$1\"}"
  set --
  if [ -n "${HERMES_WEBHOOK_SECRET:-}" ]; then
    # The Hermes gateway rejects body-only HMAC (V1) as replayable and verifies V2:
    # HMAC of "<timestamp>.<body>" with X-Webhook-Timestamp. Both are sent; V2 wins.
    sig=$(printf '%s' "$body" | openssl dgst -sha256 -hmac "$HERMES_WEBHOOK_SECRET" | sed 's/^.*= //')
    ts=$(date +%s)
    sig2=$(printf '%s.%s' "$ts" "$body" | openssl dgst -sha256 -hmac "$HERMES_WEBHOOK_SECRET" | sed 's/^.*= //')
    set -- -H "X-Webhook-Signature: $sig" -H "X-Webhook-Timestamp: $ts" -H "X-Webhook-Signature-V2: $sig2"
  fi
  curl -fsS -m 10 -H "Content-Type: application/json" "$@" -d "$body" "$NOTIFY_URL" >/dev/null \
    || log "alert not delivered"
}

hermes_fails=0
check_hermes() {
  $SSH "$REMOTE" "curl -fsS -m 10 -o /dev/null http://127.0.0.1:8642/health" >/dev/null 2>&1
  case $? in
    0)
      if [ "$hermes_fails" -ge "$ALERT_AFTER" ]; then
        email "Friday is running again" "Friday answers again after $hermes_fails failed checks, one a minute."
      fi
      hermes_fails=0 ;;
    255) ;; # SSH itself failed: the sync alert covers an unreachable laptop.
    *)
      hermes_fails=$((hermes_fails + 1))
      log "hermes does not answer ($hermes_fails in a row)"
      if [ "$hermes_fails" -eq "$ALERT_AFTER" ]; then
        email "Friday has stopped" \
"The laptop is on, but Friday has not answered for $ALERT_AFTER minutes. Reminders, backups and alerts are not running.

See on the laptop: docker ps -a --filter name=hermes, then docker logs --tail 50 hermes"
      fi ;;
  esac
}

probes_alerted=0
check_probes() {
  # An unreachable laptop keeps the previous state: the sync alert covers it.
  refused=$($SSH "$REMOTE" "docker logs --since 1h hermes 2>&1 | grep -F '[Dots] Refused' || true") || return 0
  count=$(printf '%s' "$refused" | grep -c Refused)
  if [ "$count" -lt "$PROBE_ALERT_AT" ]; then
    probes_alerted=0
    return 0
  fi
  [ "$probes_alerted" = 1 ] && return 0
  probes_alerted=1
  sources=$(printf '%s\n' "$refused" | sed -n 's/.* from \([^ ]*\) (.*/\1/p' | sort | uniq -c | sort -rn | head -5)
  log "dots gateway refused $count requests in the last hour; emailing"
  email "Friday: $count refused requests to the Dots gateway in an hour" \
"The Dots gateway, published to the internet with Tailscale Funnel, refused $count requests in the last hour.

Top sources (requests, address):
$sources

Latest:
$(printf '%s\n' "$refused" | tail -5)

If this is not your own devices with an old token, change FRIDAY_PASSWORD, or close the public route on the server with: tailscale funnel --https=8443 off
Full list on the laptop: docker logs --since 1h hermes 2>&1 | grep Refused"
}

fails=0
run=0
while :; do
  run=$((run + 1))
  if out=$(sync_once 2>&1); then
    log "ok"
    if [ "$fails" -ge "$ALERT_AFTER" ]; then
      notify "hermes-sync recovered: the server and laptop folders are syncing again after $fails failed minutes." \
        "Friday: hermes-sync recovered"
    fi
    fails=0
  else
    fails=$((fails + 1))
    log "failed ($fails in a row): $out"
    if [ "$fails" -eq "$ALERT_AFTER" ]; then
      KEY="$STATE_DIR/laptop_ssh_key"
      if [ ! -f "$KEY" ] || [ ! -s "$KEY" ]; then
        # A missing or empty key is a certain local fault, not a down laptop.
        notify "hermes-sync cannot log in to the laptop: the sync key file $KEY is missing or empty. The folders are not syncing — fix or redeploy the key and the sync resumes on its own." \
          "Friday: hermes-sync cannot log in to the laptop"
      elif ssh_err=$($SSH "$REMOTE" true 2>&1 >/dev/null); then
        notify "hermes-sync has failed for $ALERT_AFTER minutes in a row: expense-tracker data is not reaching the laptop and wiki account mappings are not reaching the server. See docker logs modules-hermes-sync-1 on the server." \
          "Friday: hermes-sync is failing"
      else
        # SSH failed: tell a login failure apart from a down laptop with one
        # plain network check. The reason comes from a fixed mapping of known
        # stderr fragments to plain words, never raw stderr (notify builds its
        # JSON by hand, so no quotes may reach it). Key-file reasons come
        # first: ssh still ends with "Permission denied" after warning about
        # the key, so testing that first would blame the laptop. Only a
        # timeout or an unknown failure needs the ping: the other reasons
        # already prove the laptop answered.
        needs_ping=0
        case "$ssh_err" in
          *"bad permissions"*|*"UNPROTECTED PRIVATE KEY"*) reason="the sync key file has the wrong permissions" ;;
          *"not accessible"*|*"No such file"*) reason="the sync key file could not be read" ;;
          *"invalid format"*) reason="the sync key file has invalid content" ;;
          *"Permission denied (publickey)"*) reason="the laptop rejected the sync key" ;;
          *"Host key verification failed"*) reason="the laptop's host key changed" ;;
          *"Connection refused"*) reason="the laptop refused the SSH connection on port $LAPTOP_SSH_PORT" ;;
          *"Connection timed out"*) reason="the SSH connection to the laptop timed out"; needs_ping=1 ;;
          *) reason="SSH to the laptop failed for an unknown reason"; needs_ping=1 ;;
        esac
        if [ "$needs_ping" = 1 ] && ! ping -c1 -W2 "$LAPTOP_LAN_HOST" >/dev/null 2>&1; then
          notify "The laptop has not answered for $ALERT_AFTER minutes, and hermes-sync is stalled. It may be off, asleep or off the network." \
            "Friday: the laptop is down"
        else
          notify "hermes-sync cannot log in to the laptop: $reason. The folders are not syncing." \
            "Friday: hermes-sync cannot log in to the laptop"
        fi
      fi
    fi
  fi
  check_hermes
  check_probes
  [ "$RUNS" -gt 0 ] && [ "$run" -ge "$RUNS" ] && exit 0
  sleep "$INTERVAL"
done
