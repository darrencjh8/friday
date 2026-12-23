# shellcheck shell=bash
# Sourced by modules/deploy.sh. Stops the hermes gateways before the container
# goes away, because a container stop can reach them only at Docker's kill limit
# (#107). Every function tolerates a missing container: a first deploy has none.

# A gateway restart fails the scheduled jobs that are running, so wait for them.
# The longest are the weekly wiki jobs, a little over an hour. After the limit the
# deploy goes on, as it does at once when forced (force_all).
wait_for_hermes_jobs() {
  if [ "${FORCE_ALL:-false}" = true ]; then return 0; fi
  local running shown="" deadline=$((SECONDS + ${HERMES_JOB_WAIT_SECONDS:-4500}))
  while :; do
    if ! running="$(timeout -k 5 30 docker exec -u hermes hermes python3 -c '
import json, sqlite3, time
db = sqlite3.connect("file:/opt/data/cron/executions.db?mode=ro", uri=True)
busy = [r[0] for r in db.execute("select job_id from executions where status in (\"claimed\", \"running\")")]
# Chats in progress, from the interrupted-resend plugin. A stopped chat can leave
# its record behind, so one older than 30 minutes does not hold the deploy.
try:
    with open("/opt/data/pending-resend.json") as f:
        busy += ["chat:" + r["platform"] for r in json.load(f)
                 if r["state"] in ("inflight", "resending") and time.time() - r["created_at"] < 1800]
except Exception:  # no readable records, so no chat to wait for
    pass
print(*busy)
')"; then
      echo "  could not read the running jobs, not waiting for them"
      return 0
    fi
    if [ -z "$running" ]; then return 0; fi
    if [ "$SECONDS" -ge "$deadline" ]; then
      echo "  jobs still running at the limit, deploying anyway: $running"
      return 0
    fi
    if [ "$running" != "$shown" ]; then echo "  waiting for running jobs: $running"; fi
    shown="$running"
    sleep "${HERMES_JOB_POLL_SECONDS:-10}"
  done
}

stop_hermes_gateways() {
  # In parallel, so the deploy waits 45 s at most. A gateway still busy after that
  # is left to the container stop, which is what happened before this existed.
  docker exec hermes sh -c '
    for s in /run/hermes-service/gateway-*; do
      (
        if /package/admin/s6/command/s6-svc -wD -T 45000 -d "$s"; then
          echo "  $s stopped"
        else
          echo "  $s still running after 45 s"
        fi
      ) &
    done
    wait
  ' 2>/dev/null || true
}

# Compose keeps a container whose image and config did not change, and nothing
# else would restart its gateways. On a new container this changes nothing.
# A slot with a `down` file is disabled (50-seed-defaults does that to every profile
# but default). Started anyway, it takes the lock the default gateway needs, and
# Friday stays down (2026-12-22).
start_hermes_gateways() {
  docker exec hermes sh -c '
    for s in /run/hermes-service/gateway-*; do
      [ -e "$s/down" ] || /package/admin/s6/command/s6-svc -u "$s"
    done
  ' 2>/dev/null || true
}
