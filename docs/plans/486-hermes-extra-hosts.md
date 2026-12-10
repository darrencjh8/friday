QUESTIONS
q: Which IP should the hermes hostname resolve to on prod, and where does the entry live? | a: the laptop LAN host (<laptop-host>) today, via the existing LAPTOP_LAN_HOST env (required-when-set, deploy.yml server-lan topology) — NOT a new HERMES_HOST_IP and NOT in base docker-compose.yml (which defines a local hermes service; an unconditional /etc/hosts entry there would override Docker DNS in server-local topology). Entry goes in docker-compose.server-lan.yml, mirroring hermes-sync's existing pattern (round-1 H1)
q: Which services need the entry? | a: expense-tracker, portfolio-tracker, actual-api. All hold NOTIFY_URL=http://hermes:8644/... (docker-compose.yml expense env, portfolio env #485, actual-api env :168 with version-check.js notifyOnce). ENOTFOUND verified live for portfolio+expense on prod modules_default; actual-api inferred (same network + same NOTIFY_URL pattern, round-2 L2)
q: What happens to stuck pending offers after deploy? | a: Loan offers resend automatically (sent=false, tools.js sends iff !sent). Expense-tracker learning offers do NOT resend while live (already_offered, 7-day TTL learning.js:54) — they expire silently; only new expense offers deliver normally after the fix (round-1 L1). Verified loan state in prod: 8 pending, all sent:false

# Plan: compose extra_hosts for hermes on prod (#486)

## Problem

Prod containers target `http://hermes:8644/webhooks/learning-offer` via
`NOTIFY_URL`, but no `hermes` container exists on the prod daemon network
(Hermes runs on the laptop). DNS fails (`ENOTFOUND hermes`), webhook posts
never arrive, and failures are silent. Loan-offer cards (#485) and
expense-tracker learning offers are stuck: 8 pending loan offers sat at
`sent:false` after the 2026-12-10 sync while Hermes logged zero webhook
POSTs that day.

## Fact-check (base c03542c, corrected round 1)

- Two topologies: base `docker-compose.yml` defines a local `hermes:`
  service (single-host). `docker-compose.server-lan.yml` is the override
  added by deploy jobs only when `SERVER_LAN_HOST` is set (deploy.yml),
  for the server-with-Hermes-on-laptop topology. It already maps
  `hermes:${LAPTOP_LAN_HOST:?LAPTOP_LAN_HOST is required}` in `/etc/hosts`
  for hermes-sync (server-lan:57-59) — the pattern to mirror.
- Services holding `NOTIFY_URL` with the `hermes` hostname: expense-tracker,
  portfolio-tracker (#485), actual-api (version-check.js notifyOnce).
- Verified live on prod: `getent hosts hermes` exit 2 in portfolio-tracker
  and expense-tracker; `modules_default` has no hermes container.
- Verified reachability: from modules-portfolio-tracker-1,
  `GET http://<laptop-host>:8644/health -> 200`.
- Rejected: entry in base compose (breaks server-local topology, H1);
  editing `/etc/hosts` in running containers (ephemeral); custom DNS
  (overkill for one name); literal IP in NOTIFY_URL (diverges prod env).

## Change

`modules/docker-compose.server-lan.yml` only. Under each existing service
stanza (expense-tracker, portfolio-tracker, actual-api — alongside their
`ports:` entries), add:

```yaml
        extra_hosts:
            - "hermes:${LAPTOP_LAN_HOST:?LAPTOP_LAN_HOST is required}"
```

Base `docker-compose.yml` untouched: without the override, Docker DNS
resolves the local hermes service as today. No other files change except
tests. CI/CD rolling deploy recreates the three containers on the server
topology; each container's `/etc/hosts` gains the hermes line.

## Tests

- RED recorded: `modules/portfolio-tracker/tests/hermes-dns-486.test.js`
  (`hermes-dns-486.extra_hosts`) fails at base c03542c. Updated to parse
  `docker-compose.server-lan.yml` and assert the exact
  `hermes:${LAPTOP_LAN_HOST:?LAPTOP_LAN_HOST is required}` value for all
  three services (presence + value, not just prefix — round-1 M2). Kept as
  the repro-control vehicle; the python rendered test below is primary.
- Primary: extend `modules/tests/test_server_lan_override.py`
  (`ServerLanOverrideTests`, existing rendered-config harness): with
  `SERVER_LAN_HOST` + `LAPTOP_LAN_HOST=198.51.100.20` set, assert rendered
  `extra_hosts` for expense-tracker, portfolio-tracker, actual-api equals
  `hermes=198.51.100.20` (compose JSON rendered form, cf.
  test_hermes_sync.py:372 — round-2 L1). Placement invariant (round-2 M1):
  base-only render (single `-f docker-compose.yml`) asserts the three
  services carry NO hermes extra_hosts entry, so the round-1 H1 misrouting
  cannot silently recur. Existing `test_missing_addresses_fail_loudly`
  already covers the `:?` guards.
- Implementation order: update the JS test first and re-record RED against
  base before touching compose (round-2 L2); the tests gate's mutation
  command replays the same JS test.
- Existing `compose-config` CI job renders compose files (YAML validity).
- Post-deploy verification (manual, not in PR): trigger
  finance-portfolio-sync via Hermes; the 8 pending loan offers resend
  (`sent:true` in loan-decisions.json) and Dots cards arrive. Expense
  learning offers stuck pre-fix expire at 7d without resend (L1) — only
  new ones deliver.

Test commands: docker `node:22` vitest `tests/hermes-dns-486.test.js`;
host `python3 -m unittest modules.tests.test_server_lan_override`. RED
control via dev-loop repro at base (recorded, exit 1).

## Rollout

Merge → CI/CD deploy (server-lan override active via SERVER_LAN_HOST) →
three containers recreated → trigger sync via Hermes → Dots cards for the
8 pending loan accounts. If the laptop LAN IP changes, `LAPTOP_LAN_HOST`
in prod env is the single knob (already required by hermes-sync today).
