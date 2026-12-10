QUESTIONS
q: Which IP should the hermes hostname resolve to on prod? | a: 192.168.68.69 (laptop LAN IP where Hermes now runs), overridable via HERMES_HOST_IP env with that default. Verified from modules-portfolio-tracker-1: GET http://192.168.68.69:8644/health -> 200 (2026-12-10)
q: Which services need the entry? | a: portfolio-tracker and expense-tracker. Both post to http://hermes:8644/webhooks/* (NOTIFY_URL) and both verified ENOTFOUND (getent exit 2) on the prod modules_default network, which has no hermes container
q: What happens to stuck pending offers after deploy? | a: Nothing manual: pending entries carry sent=false, so the next finance-portfolio-sync resends the same offers and Dots cards arrive. Verified state in prod loan-decisions.json (8 pending, all sent:false)

# Plan: compose extra_hosts for hermes on prod (#486)

## Problem

Prod containers target `http://hermes:8644/webhooks/learning-offer` via
`NOTIFY_URL`, but no `hermes` container exists on the prod daemon network
(Hermes runs on the laptop). DNS fails (`ENOTFOUND hermes`), webhook posts
never arrive, and failures are silent. Loan-offer cards (#485) and
expense-tracker learning offers are stuck: 8 pending loan offers sat at
`sent:false` after the 2026-12-10 sync while Hermes logged zero webhook
POSTs that day.

## Fact-check (base c03542c)

- `modules/docker-compose.yml`: portfolio-tracker env includes `NOTIFY_URL`
  (added #485); expense-tracker likewise. Compose interpolation sources host
  env; no `extra_hosts` anywhere today.
- Verified live on prod: `getent hosts hermes` exit 2 in both containers;
  `modules_default` members listed (actual-api, dots-web, expense-tracker,
  hermes-sync, whisper, codex-router, portfolio-tracker — no hermes).
- Verified reachability: from modules-portfolio-tracker-1,
  `GET http://192.168.68.69:8644/health -> 200`.
- Rejected alternatives: editing `/etc/hosts` in running containers
  (ephemeral, lost on recreate); custom DNS server (overkill for one name);
  changing NOTIFY_URL to the literal IP (couples config to topology and
  diverges prod env from other hosts; extra_hosts keeps the `hermes` name).

## Change

`modules/docker-compose.yml`, service level (indent with other service keys)
on both `expense-tracker:` and `portfolio-tracker:`:

```yaml
    extra_hosts:
        - "hermes:${HERMES_HOST_IP:-192.168.68.69}"
```

No other files change. CI/CD rolling deploy recreates both containers with
the entry; `/etc/hosts` inside each gains the hermes line (docker-managed).

## Tests

- RED recorded: `modules/portfolio-tracker/tests/hermes-dns-486.test.js`
  (`hermes-dns-486.extra_hosts`) fails at base (no extra_hosts), passes
  after. It parses both service blocks and asserts the hermes entry.
- Existing `compose-config` CI job renders the full compose file, catching
  YAML/interpolation errors.
- Post-deploy verification (manual, not in PR): trigger
  finance-portfolio-sync via Hermes; the 8 pending offers resend and Dots
  cards arrive; confirm `sent:true` in loan-decisions.json.

Test command: docker `node:22` vitest `tests/hermes-dns-486.test.js` (same
harness as #485 loan tests). RED control via dev-loop repro at base
`c03542c`, exit 1 recorded.

## Rollout

Merge → CI/CD deploy recreates expense-tracker + portfolio-tracker →
trigger sync via Hermes → Dots cards for the 8 pending accounts. If the
laptop LAN IP ever changes, set `HERMES_HOST_IP` in prod env; default needs
no env change today.
