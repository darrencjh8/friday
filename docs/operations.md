# Operations

## Health endpoints

| Service | Check |
|---|---|
| expense-tracker | `curl http://localhost:8080/health` |
| portfolio-tracker | `curl http://localhost:8081/health` |
| actual-api | `curl http://localhost:3000/health` |
| codex-router | `curl http://localhost:4100/health/liveliness` |
| hermes | `docker exec hermes /package/admin/s6/command/s6-svstat -o up /run/hermes-service/gateway-default` |

`deploy.sh` performs these checks itself after `compose up` and exits non-zero if any fails. The Hermes dashboard and the Hermes WebUI are not run (removed in #157 to save memory). The v0.23 browser Webapp (full Desktop workspace served by the gateway, port 9120) is run instead. After a successful deploy the script also runs `hermes mcp test expense-tracker` and `hermes mcp test portfolio-tracker` to confirm the MCP connections.

## Deploys happen through CI, not by hand

Production deploys are performed by `.github/workflows/deploy.yml` on a **self-hosted runner**:

1. Triggers on push to `main`, or manually via `workflow_dispatch` (which can force all components or name them explicitly).
2. Checks out this repo and the separate `darrencjh8/codex-router` repo into `modules/codex-router`.
3. Auto-detects which components changed from the pushed commit; a changed path no rule names, or a change to `docker-compose.yml` / `deploy.sh` / a root `Dockerfile`, falls back to `all`.
4. Runs `modules/build.sh` for those components.
5. Runs `modules/deploy.sh --component ... --non-interactive --skip-build` with secrets and variables injected as environment.
6. Records the deployed codex-router revision as a workflow artifact.

The runner is the one labelled by the repository variable `DEPLOY_RUNNER_LABEL` (default `self-hosted`). When `HERMES_TARGET` (the `hermes_target` dropdown on a manual run, default `friday-laptop`; on a push to main, the default written in `deploy.yml`, `friday-laptop` since the cutover) is `friday-laptop`, `hermes` deploys alone in a separate `deploy-hermes` job on the `friday-laptop` runner and the main job leaves it out; with `server`, everything deploys together as above. To move hermes back to the server, see the Rollback subsection below.

### Rollback: move Hermes back to the server

1. Stop Hermes on the laptop, then run `migrate-hermes.yml` with `dry_run=false`, `direction=to-server`. The server pulls the laptop's data and moves its own stale copy to `hermes.bak-<timestamp>` before renaming the stage into place. A dry run with `direction=to-server` beforehand (while Hermes still runs on the laptop) shortens the downtime.
2. Run `deploy.yml` with `force_all=true` and `hermes_target=server`, and revert the push default to `server`; `hermes` returns to the server.
3. Re-point the `tailscale serve` entries to `127.0.0.1`. The deploy in step 2 (target `server`) already recreated the sync idle.

Skipping step 1 loses everything Friday did on the laptop since cutover.

**Do not deploy or restart production by hand.** Merge to `main` and let CI do it. Manual `workflow_dispatch` runs are the intended escape hatch for component-specific or forced deployments.

A deploy of Hermes first waits for its running scheduled jobs and for chats started in the last 30 minutes, up to 75 minutes in all, because a restart cuts them off. Merges that arrive in the meantime go out together in the next run. For an urgent fix, dispatch with `force_all`, which does not wait. Changes to tests, or to workflows other than `deploy.yml`, deploy nothing.

Other workflows:

- `.github/workflows/test.yml` — unit tests on pull requests: expense-tracker, actual-api, portfolio-tracker, the Java `pp-cli`, Python compose/host tests, Hermes script lint/tests, and image-gen. `deploy.yml` also calls it for non-push events before deploying.
- `.github/workflows/sync-codex-router.yml` — every five minutes, compares `codex-router` `main` against the last deployed revision and triggers a deploy when they differ.
- `.github/workflows/recover-codex-router-auth.yml` — manual recovery for a codex-router account slot.
- `.github/workflows/migrate-hermes.yml` — manual, one-off copy of `/home/runner/data/hermes` between the server and the laptop for the Hermes cutover (`to-laptop`) or its rollback (`to-server`); `dry_run` (default) only fills the receiving side's stage while hermes runs, so the real run's downtime covers just the final changes. See the Rollback subsection above.
- `.github/workflows/codex-router-ci.yml` — runs the separate `darrencjh8/codex-router` unit suite against a named, reviewed commit SHA. It fires on `workflow_dispatch` with a `router_ref` input, or on a `codex-router-ci` `repository_dispatch` from that repository.
- `.github/workflows/nett-server.yml` — tests the private `darrencjh8/nett` server at a named commit (`workflow_dispatch` with `ref`), or tests its `main` and deploys it to Fly.io (`deploy=true`). Its backups and invitations run in `nett`, because this repository's logs and artifacts are public.
- `.github/workflows/secrets-scan.yml` and `.gitleaks.toml` — secret scanning.

## Ports

| Service | Host binding | Container port | Purpose |
|---|---|---|---|
| expense-tracker | `127.0.0.1:8080` | 8080 | REST `/tools/*`, MCP `/mcp`, `/health` |
| portfolio-tracker | `127.0.0.1:8081` | 8081 | REST `/tools/*` (plus `GET /tools`), MCP `/mcp`, `/health` |
| actual-api | `127.0.0.1:3000` | 3000 | Actual Budget proxy, `/health` |
| dots-link | `127.0.0.1:8789` | 8789 | Friday's link page and the Dots pairing relay (link.fridayos.fyi) |
| updates | `127.0.0.1:8790` | 8790 | Update files at `/android/dots/`, `/android/battery/` and `/desktop/` (updates.fridayos.fyi) |
| codex-router | `0.0.0.0:4100` | 4100 | caddy front for the two router colours: OpenAI-compatible `/v1`, `/health/liveliness` |
| hermes | `127.0.0.1:8642`, `127.0.0.1:8788`, `127.0.0.1:9120`, `127.0.0.1:8300`, `127.0.0.1:8301`, `0.0.0.0:8644` | same | Hermes gateway ports; 8788 is the Dots phone app gateway; 8642 is the API server (used by the `hermes-api` skill), bound to `0.0.0.0` inside the container by `API_SERVER_HOST` and published on loopback only; 9120 is the v0.23 browser Webapp (Desktop workspace), bound to `0.0.0.0` inside the container by `webapp.host` and published on loopback only; 8300 is the reminders dashboard; 8301 is the net worth dashboard; the webhook platform listens on 8644 (`NOTIFY_URL` target) |
| spare-phone-battery | `<SERVER_LAN_HOST>:8765` (server LAN override only) | 8765 | Battery reports from Darren's spare phone (`POST /battery`, `Authorization: Bearer <paired battery key>`, accepted only when its SHA-256 is in the `BATTERY_KEYS` JSON list dots-link writes for paired keys); a report below 25% that is not charging sends one Dots message through the hermes `notify` webhook, re-armed by charging or 30%+ (`modules/spare-phone-battery/receiver.py`) |
| whisper | — (no published port) | — | Speech-to-text backup for Hermes, used when Parakeet on the laptop does not answer (`modules/hermes/scripts/stt-transcribe.sh`); reachable only on the Compose network |

`expense-tracker`, `portfolio-tracker`, `actual-api`, and hermes `8642` publish to `127.0.0.1` only. `codex-router` binds `0.0.0.0:4100` so the `hermes_shared` network and external clients can reach it; callers on the home network must send `Authorization: Bearer <LITELLM_MASTER_KEY>` (the router's machine key, a GitHub secret; the manager's write key is the owner's password, `FRIDAY_PASSWORD`), while Docker, host (via localhost) and Tailscale callers need no key (nor does the laptop running hermes, trusted by its address through `CODEX_ROUTER_TRUSTED_IP` in `docker-compose.server-lan.yml`), and an unset secret refuses the home network entirely, and hermes publishes only `8644` on all interfaces (no host IP in `docker-compose.yml`). The front sits in front of two interchangeable router colours (`codex-router-a`, `codex-router-b`), which publish no ports of their own; a deploy rolls one colour at a time, so `4100` never goes dark. The Webapp publishes to `127.0.0.1` only for the same reason; Tailscale serve terminates TLS on the tailnet.

The `dots-link` image is built from `web/` in darrencjh8/hermes-dots at the commit pinned in
`modules/hermes-dots.sha`; friday keeps no copy of the web app. To ship a hermes-dots change to the
link page, merge it in hermes-dots, then open a friday pull request that moves the pin to the new
commit. The deploy rebuilds `dots-link` whenever the pin changes.

## Tailnet exposure (Tailscale serve)

Tailscale terminates TLS and proxies to host loopback, so nothing here is published to the LAN.
The tailnet host is `your-host.your-tailnet.ts.net`:

- `https://your-host.your-tailnet.ts.net:8642` — Hermes API server (`127.0.0.1:8642`), the endpoint
  the `hermes-api` skill uses; requests need `Authorization: Bearer <API_SERVER_KEY>`
- `https://your-host.your-tailnet.ts.net:9120` — Hermes browser Webapp
  (`127.0.0.1:9120`), the full Desktop workspace in a browser tab; it is now
  reached at `https://hermes.fridayos.fyi` through the Cloudflare tunnel, and
  sign-in is single sign-on through the Cloudflare login (no password)
- `https://your-host.your-tailnet.ts.net/router/v1` — codex-router OpenAI-compatible API
  (`127.0.0.1:4100`); `--set-path /router` strips the prefix, so the router still sees
  `/v1/...`

The API key lives in the container's `/opt/data/.env` as `API_SERVER_KEY`, not in compose or
GitHub secrets. To read it for a client, run `docker exec hermes sh -c '. /opt/data/.env; echo $API_SERVER_KEY'`
on the production host and move it over a safe channel.

The API server listens on `127.0.0.1` inside the container unless `API_SERVER_HOST` says
otherwise. Compose sets it to `0.0.0.0`, because Docker's published port forwards to the
container's interface address and cannot reach a container-loopback listener.

These are host state, not container state, so a rebuild does not restore them. Run them once
on the production host as a user with Tailscale operator rights (the CI runner user has
none, so `deploy.sh` never touches `tailscale`):

A host set up before #157 also has `--https=8443` (WebUI) and `--https=9119` (dashboard)
entries; remove them with `tailscale serve --https=8443 off` and `tailscale serve --https=9119 off`.
A host set up before the Dots web app moved to the Cloudflare tunnel also has `--https=8789`;
remove it with `tailscale serve --https=8789 off`.

```sh
tailscale serve --bg --https=443 --set-path /router http://127.0.0.1:4100
tailscale serve --bg --https=8642 http://127.0.0.1:8642
tailscale serve --bg --https=8788 http://127.0.0.1:8788
tailscale serve --bg --https=9120 http://127.0.0.1:9120
tailscale serve --bg --https=443 --set-path /reminders http://127.0.0.1:8300
tailscale serve --bg --https=443 --set-path /networth http://127.0.0.1:8300/networth
```

The Windows desktop app (Spotlight) connects to the Dots gateway from `http://tauri.localhost`;
the deploy secret `DOTS_WEB_ORIGINS` must list that origin, or the gateway refuses it.
It pairs through Friday's link page (below): its relay address defaults to
`https://link.fridayos.fyi`, and `DOTS_WEB_ORIGINS` must also list that origin, because the phone
sends it when it pairs the app.

Friday's link page (`dots-link`, friday-os#97) is served at `https://link.fridayos.fyi` through the
server's Cloudflare tunnel, behind a Cloudflare Access login, with `/api/pair` (the pairing relay)
left open. It owns all device linking (the router has none): it links a phone ("Link this phone"
or its QR code), lists linked devices and revokes them, has Cloudflare issue and revoke the Dots
client certificates (`CF_ZONE_ID`, `CF_CLIENT_CERT_TOKEN`), and keeps the battery reporter's key
hashes in its `dots_link_state` volume, which the battery receiver mounts read-only. Devices pair
at `/api/pair?device`. The desktop app gets linked when the phone scans its pairing QR code: the
gateway asks dots-link's gateway listener (port 8791, `DOTS_LINK_GATEWAY_KEY`; on the LAN only,
guarded by lan-guard when hermes runs on the laptop) for the PC's code.

`updates` serves `/home/runner/data/updates` on the server at `https://updates.fridayos.fyi`
through the same tunnel: `/android/dots/` (the Dots app's signed APK and `latest.json`, read by
its silent self-update), `/android/nett/` (the same for the Nett trial app, with a certificate the
phone gets from the link page), `/android/battery/` (the spare phone's battery app, behind the Access
login) and `/desktop/` (Friday desktop's installer and `latest.json`, behind a Cloudflare Access
service token, `DOTS_UPDATE_CLIENT_ID` / `DOTS_UPDATE_CLIENT_SECRET`, that dots-link hands with
each PC's code). The release workflows copy the files there.

Reminders dashboard: stdlib page over the structured snapshot
(`wiki-reminder-tasks.py --snapshot-out /opt/data/reminders/reminders.json`,
written by the daily job's pre-run script and added to by its agent) plus authenticated editing of the Daily
candidates table in `daily-habits.md`. No account data beyond your own
task titles; tailnet-only. Verify with `tailscale serve status`.

Net worth app (`/networth`, shown to the user as **Nett**): stdlib web app that adds up
Actual Budget (via actual-api) and Portfolio Performance (via
portfolio-tracker `pp-status`) in SGD, with each account's data age: last
reconciled date for Actual, oldest price or last transaction for Portfolio
Performance. Screens (tab labels): "Home"; "Accounts" (and each account);
"Spending"; "Calendar"; "Investments" (with dividends and cost basis as
its tabs); and under "More" the
insights, checks and settings pages; the front end lives
in `modules/hermes/webui/networth/` (bottom tabs on a phone, a sidebar on
wider screens). On a phone each screen shows one section at a time, picked
from a tab strip that is always first under the title. The app opens from
the service worker's cache and only data is read from the network; a page
address with `?signin=1` skips that cache so an expired sign-in can answer.
Artwork is kept on the device in its own cache that app updates leave alone:
it is shown at once, read again behind the scenes after 30 days, and replaced
when the file on the server changes. A picture that cannot be read shows the
drawn card or the initials and is tried again. Home's chart is month-end net worth: Actual balances plus
Portfolio Performance month-end values (`pp-status` `history_months`), at
today's exchange rates. Spending counts real spending only: categorised
lines on on-budget accounts, split lines one by one, in SGD; transfers
between accounts and money sent to the other budget (payee
"<account> (<budget>)") are left out, and that money is taken off the
sending budget's category budget so it is budgeted once. Calendar reads dated
bills from the wiki's `recurring-payments.md` `## Bills` table (one
structured row per bill: id, amount, explicit currency, cadence, ISO due
date, payer; rows with "collect" or a `bill_skip` text are left out) next
to card statement days. A bill moves on to its next date once Actual has
its payment: same name, amount within 5%, made in the week before it is due.
A card's row is the day its statement closes and what is on it so far, not a
bill to pay that day.
Each screen loads only what it needs: `/api/summary` for Home,
`/api/spending` for a month (`month=2026-03`) or a year (`month=2026`) of
spending by category with paged transactions (`show` keeps one kind, so the
list adds up to that kind's total; a payment is listed in the month it counts
in), `/api/benchmark` for the portfolio vs the S&P 500 (Yahoo daily
closes first, Stooq as the fallback, cached in `/opt/data/networth/spx.json` for 24 h, price return in
SGD, both series rebased to 100). The server cache is stale-while-
revalidate: a stale model is served at once and rebuilt in the background,
so the app opens fast; `?refresh=1` still forces a blocking rebuild.
Retirement is CPF + EPF + SRS, mapped in config (`retirement`), shown as
separate rows only where the source carries the split. Home shows liquid
cash (Cash group) and the housing budget (CPF Ordinary + CPF Investment +
liquid cash, with unmapped parts named, never estimated). Calendar's
Plans tab has a condo affordability calculator: max price = housing budget / (0.25 + 0.06) —
25% downpayment (module constant `DOWNPAYMENT_PCT`) + 6% stamp duty/legal
(`COSTS_PCT`), loan at 75% LTV — plus the debt/asset ratio; facts only,
never advice. The forecast (`/api/forecast`, on Calendar's Plans tab) projects the net
worth total 5/10/20 years out from its assumptions, labelled a projection,
not advice. The assumptions are set in the forecast card on Calendar's Plans tab: a
savings rate (S$/year) and an expected return (%/year), saved with the
edit token (see below) via `POST /api/forecast` into `forecast` in the
config file. Defaulting is config value, else the recent net-worth pace
once at least two daily snapshots exist, else unset — a 0 contribution is
shown only when the owner actually set 0, and the card labels each
value's source (saved setting / recent pace / not set yet for the rate;
setting / default for the return). The app is read-only towards both
sources; the only writes are to the local `config.json`, through two
authenticated POST endpoints — `/api/forecast` (the two `forecast` keys
only) and `/api/settings` (account/category/shared-cost/emergency-fund
settings). Both need the edit key. CPF sub-accounts (Ordinary / Special / MediSave /
Investment) are mapped in config `cpf_accounts`; the live OA/IA keys are
filled in from board issue #76. `GET /api/settings` reads the settings back,
by a fixed list of names and never the whole file, with the wiki's bills and
card fees, so that Nett can take them over. Accounts has a tab ("to update") that shows each account
that needs updating, why (age, or a card statement
that has closed since the last reconcile), and the step to take; the
primary action opens the Friday app (deep link, falling back to the web
route, or a ready-written message to share when neither is set), the secondary action opens the related bank/broker app — never
Telegram. Installable PWA: manifest, service worker, and icons served at
`/manifest.json`, `/sw.js`, `/icons/*`. Every answer the app reads is also
kept on the device, and the main pages are read once after opening, so they
all open while the server is down (each deploy restarts it) or the phone has
no connection. A strip under the title then says "Server is offline" with the
time of the figures, the app asks again every 20 seconds, and the strip goes
when the server answers. Changes are not queued: they say to try again later. Data older than ten minutes
is read again when the app is opened or comes back to the front; pulling down
from the top of a page (the refresh button on a wide screen) reads the sources
now. An expired
sign-in opens the login page. No database: one user,
a few dozen accounts, one snapshot a day — JSON files (`config.json`,
`history.json`, `spx.json`, `last-fetch.json`) plus an in-memory cache are enough. Personal
settings (budget names, mirrored accounts to leave out, group overrides
and display labels, retirement mapping, `cpf_accounts` mapping, forecast
assumptions, cross-checks, statement days,
bills, pay day and pay-from account, Friday-app and bank/broker links,
custom refresh steps) live in `/opt/data/networth/config.json`, never
in the repo; the shape is documented at the top of
`modules/hermes/scripts/networth-server.py`. Each complete build stores one
snapshot a day in `/opt/data/networth/history.json` for the trend, and the
last complete read of Actual and PP in `last-fetch.json`: after a restart
(every deploy) the app shows those figures at once and reads the sources
again in the background, instead of making the first visit wait for a
full read (which can outlast the page's 60-second limit). Shows
balances, so tailnet-only. It has no port of its own on the network: the
reminders server on 8300 forwards GET and POST `/networth/*` to it inside
the container.
Verify with `tailscale serve status`.

Card faces and bank logos in Nett are private files, never in this public
repo: `/opt/data/networth/art/cards/` and `/opt/data/networth/art/logos/`
(another folder with `NETWORTH_ART_DIR`), as `.webp`, `.png` or `.jpg`. The
file name is the only mapping: it is the start of the account name in lower
case with hyphens, and the best match wins, so `demo-bank.png` covers
every `demo bank ...` account and `demo-bank-gold.webp` only `demo bank
gold ...`. "+" in an account name is written `plus`. For accounts that share
a name, add the currency: `demo-pay-myr.png` covers only the ringgit one. Words of five
letters or more may differ by a typo or a plural; an abbreviation needs its
own copy of the file. Without a file, a card is
drawn plainly and a bank shows its initials, so the folder is optional. New
files appear after the next refresh. The currency list at the top right
changes the display currency only.

Mirrors: when the same money is recorded in more than one place, count
the copy kept in its own currency by the app made for that kind of
account — Portfolio Performance for anything with holdings and prices,
the Actual budget in the account's currency for balances (cash, loans,
EPF). The other copies are not counted and each records in `mirrors`
which account it copies and why. The app compares each copy with the
counted account (in their shared currency when there is one) and flags
differences over max(S$50, 1%) in Accounts and in Data & checks (3% for
a copy kept in another currency, which drifts with the exchange rate until
the month-end revaluation). "Ask Friday to fix"
(Data & checks, or a mismatched mirror's page) copies a message with every
mismatch and its figures. Friday's `networth-mirrors` skill does not guess:
it checks the wiki, asks the owner for statements or figures, proposes fixes,
writes only after approval, and records what it learned in the wiki
(`entities/accounts/networth-mirrors.md`).

Changing net worth settings from the app (an account's group, whether it
counts, how it is updated; shared-cost categories; emergency fund months;
forecast assumptions) goes through `POST /api/settings` and
`POST /api/forecast`, which need `Authorization: Bearer <edit key>` (the
router manager key, see below), and rewrite `config.json` atomically. Up-to-date
rules: bank and card accounts (statement) are out of date when a
transaction older than the last statement close minus
`statement_grace_days` (default 7) is still unreconciled, or the oldest
unreconciled one passes `fresh_days`. Their age counts from the end date of the
latest statement in the expense tracker's journal (`record_statement`), or from
the newest settled line when that is later or no statement is recorded; an
unsettled line older than that end date minus `statement_grace_days` keeps its
own date. Manual accounts (default for
off-budget ones, set per account) age from the last reconcile. In a shared
category (`shared_categories`, e.g. rent split with housemates) a repayment
counts in the month of the nearest bill within 31 days. A category counts
as variable, commitment, investment or not spending (`category_kinds`;
"excluded" is money that only funds spending booked elsewhere, such as a
transfer category whose real bills sit in the other budget), and
`category_merge` counts one category under another (two names for the
same bill); both can be set from the Spending page. Dates use
`NETWORTH_TZ` (default Asia/Singapore). The S&P 500 comes from Yahoo
Finance, with Stooq as the fallback; the `/api/benchmark` `source`
label names that fetch order, not which provider supplied a cached
series (the cache records closes plus `fetched_at`, not the provider).

Editing daily habits from the page requires the edit key. The edit key is
the owner's one password, `FRIDAY_PASSWORD` (friday-os#97: the same password
signs in to the router manager, the Webapp and the Dots app). The page
servers never hold it: deploy.sh passes only its SHA-256 as
`FRIDAY_PASSWORD_SHA256`, and the `reminders` and `networth` s6 run files
re-export it. Unset, editing is disabled.

Edits rewrite the wiki table atomically and take effect from the next
08:15 cron run. Removing a habit stops future task creation only —
already-created Google Tasks are never deleted; clear them in Google
Tasks. Titles/notes may not contain `|`, backticks, or newlines.

Saving the forecast assumptions and account settings in the net worth app
uses the same edit key; an empty/unset key disables saving (the card then points at the config-file path instead).
The app asks for the key in a sign-in dialog (a username plus
current-password form), so a password manager can fill the saved router
manager key and offer to save a new one; the key is kept in that
browser's localStorage. The saved values live in the config file
and apply on every device, with no restart.

Google access goes only through the MCP servers that Google itself runs. Its
[terms for agent-driven tools](https://workspace.google.com/terms/ai-tools)
require that from 2027-02-01, so nothing calls the REST endpoints for mail,
calendar, tasks or sheets. There are three connections:

| Connection | Used by | Login |
| --- | --- | --- |
| `gmail`, `google-calendar`, `google-tasks` in `mcp_servers` | the agent, in chats and cron prompts | `docker exec -it -u hermes hermes hermes mcp login <name>`, once for each |
| `modules/hermes/scripts/google_mcp.py` | the cron scripts | `docker exec -it -u hermes hermes python3 /opt/data/scripts/google_mcp.py login` |
| `modules/portfolio-tracker/src/sheets_client.js` | the taxonomy export | the service account; no login, but each update needs a tap in Dots |

The first two share one OAuth client of type "Desktop app", marked "Use this
client for an AI-powered agent". Its id and secret are the repository secrets
`GOOGLE_MCP_CLIENT_ID` and `GOOGLE_MCP_CLIENT_SECRET`. No port or tunnel is
needed: after consent the browser fails to open a `127.0.0.1` address, and
that address is pasted back into the waiting command. The `google-login`
skill has the steps and the troubleshooting.

Google can ask the user to approve single actions, such as deleting a task.
Scripts and cron runs never approve one; `gtasks-clear-completed` then sends
one line asking the user to clear the completed tasks himself.

The taxonomy export is the exception, because it can reach the owner. Google
asks before each change to a shared sheet, and
[keeps the question open for 7 days](https://developers.google.com/workspace/guides/mcp-elicitation#headless-with-human-review):

1. `pp-sync-all` sends the new figures to Google, one request for each block of
   neighbouring cells in a column, and gets Google's questions back. Nothing is written.
2. One card in Dots starts with "Looks normal", or "Check this" and the reason,
   then shows each region's share and the cash, old and new, and last the exact
   cell values. "Check this" means a figure moved 10% or more, a region's share
   moved one percentage point or more, a figure is missing, the current sheet
   values could not be read, or Google's question was not the usual one (the
   card then shows it). The limits are in `sheet-approval.js`. The job reports
   `taxonomy_export: waiting (<cells> not written until approved in Dots)`.
3. Approve makes the `learning-commands` plugin sign a call to
   `/sheet/answer`. Only then does the tracker answer yes to those questions,
   with exactly the figures shown, and read the cells back.
4. The reply in Dots, the tracker's log and the next run's output name every
   cell that was not updated and why.

Refuse, or no tap, leaves the sheet as it was. The next sync replaces the card,
and an old card then does nothing. The card offers only "allow once", never
Google's "always allow".

Verify with `tailscale serve status`. Any client that hardcoded
`https://your-host.your-tailnet.ts.net/v1` moves to `https://your-host.your-tailnet.ts.net/router/v1`.
