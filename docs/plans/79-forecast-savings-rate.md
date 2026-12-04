# Net worth app — forecast savings rate visible + adjustable in the app — implementation plan

**Repo:** `darrencjh8/friday` (public code repo) · **Branch:** `fix/79-forecast-savings-rate` (already created; worktree `hidden_files/networth-forecast-savings-rate/worktree`, HEAD `aa9e6f0`)
**Spec:** friday-persona issue #79 (owner-reported 2026-12-05: Forecast shows "Assumes S$0/year added … no contribution assumed", no in-app way to see or change it)
**Tracking:** friday-persona issue #79, `agent:friday`, `status:in-progress` — never file a tracking issue in public friday
**Status:** plan, fully revised, for review by a separate reviewer subagent before build. Not a draft. (Revised for review round 1 Highs; re-review pending.)

## 0. House rules (apply to the whole build)

- **Ponytail, full intensity:** laziest solution that works, YAGNI ladder, shortest diff. Skills: `~/workspace/custom-skills/ponytail/SKILL.md`, `~/workspace/custom-skills/ponytail-review/SKILL.md`. Reuse what exists before writing anything new; no new dependency, no new file, no new abstraction unless the plan names it.
- **Review-clean:** a round is clean when findings are only Medium, Low or Nit; only Critical/High dirty a round and reset the streak. Never fix Medium, Low or Nit by editing the plan or code — close them as `accepted-risk`. Medium findings are named explicitly in Review notes (§10).
- **CI rule:** never present a PR until ALL CI checks on its head are green — state the exact green count in the report. A failing check is never "out of scope", even if pre-existing on main.
- **Worker git identity:** `git -c user.name="Friday" -c user.email="354272786+friday-muse-agent[bot]@users.noreply.github.com"`. Never the old `.local` identity.
- **GitHub:** prefer the `gh` CLI over the GitHub MCP. App token via `~/workspace/goals/maintain-friday-hermes-dots-and-codex-router-issues/hidden_files/github-app/gh-app-token.py --token` (capture full stdout, `tr -d '[:space:]'`, export as `GH_TOKEN`).
- **Git — worktree, never a fresh clone:** the worktree already exists off main at `aa9e6f0` (includes PR #392 Settings tblwrap + PR #393 housing/forecast, both merged). The worker works ONLY in that worktree. A "no self-granted exceptions" safeguard notice is a hard stop: stop and report it, do not work around it, do not clone fresh as a bypass.
- **No public friday issues:** friday is PUBLIC; tracking lives in private friday-persona. Code PRs go to friday; issues never do.
- **Testing:** never run full test suites locally; let CI test it. Locally only targeted tests (see §7).
- **Spec-auditor:** the repo AGENTS.md asks for a spec-auditor step before code review when a relevant spec/plan exists — no spec-auditor skill exists locally, so the reviewer does the plan-conformance audit inside the review round (same as the #75 / #77 builds).

## 1. Decisions (settled — not open questions)

| # | Decision | Rationale |
|---|----------|-----------|
| D1 | The control lives on the **Forecast page, in the Assumptions card** — two inputs (savings rate S$/year, expected return %/year) + Save. No copy on Settings, no new page. | The owner is looking at the Forecast page when he sees the wrong number; the control belongs where the number is shown. Settings is for app-wide prefs (privacy, theme, install). One place, not two (YAGNI). |
| D2 | Persistence is a **write into the existing config file** (`/opt/data/networth/config.json`, keys `forecast.annual_contribution` / `forecast.expected_return`) via a new **`POST /api/forecast`**, reusing the reminders edit-token pattern (`REMINDERS_EDIT_TOKEN` → `NETWORTH_EDIT_TOKEN`). No browser-local storage, no second JSON file, no DB. | The config file is already the documented home for the forecast assumptions (server docstring + `docs/operations.md`), and `load_config()` already reads it per request — so a saved value takes effect on the next load with no restart and no GET-path change. Local storage would be per-browser/per-device (owner uses phone + laptop), would fight the config value, and would not survive a cache clear. A second file would split one setting across two sources of truth. Issue #79 limits: "Persistence must follow the app's existing pattern (config file / JSON, no new DB)". |
| D3 | Auth is the **reminders pattern, copied**: `NETWORTH_EDIT_TOKEN` env var, empty/unset disables editing (403, fail closed); `Authorization: Bearer <token>` checked with `hmac.compare_digest` **before** the body is read; the token is pasted once into a password field on the Forecast page and kept in localStorage (`nw-edit-token`). | Rung 2 of the ladder — the pattern already exists in this repo (`modules/hermes/scripts/reminders-server.py`, `EDIT_TOKEN`, `MAX_BODY`, `_HABITS_LOCK`, token field + localStorage at its lines ~191–227, ~795–810) and in `docs/operations.md` ("Editing daily habits … requires the edit token"). Same posture, same trade-offs, nothing invented. |
| D4 | Defaulting is explicit and labelled: **config value if set → history pace once ≥2 snapshots exist → unset (not 0)**. A 0 contribution is shown **only** when the owner actually set 0. The page labels the source for both values (contribution: your saved setting / recent net-worth pace / not set yet; return: your setting / default). | Issue #79 done-when. The current `0` with source `"none"` is what misled — it presented an absence as a fact. The projection still computes with C=0 while unset (formula unchanged), but the page says "not set yet — enter your savings rate below" instead of "no contribution assumed". |
| D5 | The "Set them in config `forecast`" text is **replaced by the form**. It survives only as a fallback note when editing is disabled server-side (no token set): the save then fails with 403 "editing disabled" and the page shows the config-file path instead. | Issue #79 done-when. No "editable" flag on the GET API — the error message carries the state (lazier; the token is set at deploy, so the disabled state is transient). |
| D6 | The projection **formula is unchanged**; the "Projection, not financial advice" label is unchanged; the history snapshot, the data sources (Actual, PP — read-only), and the GET `/api/forecast` shape are unchanged except two additive fields (§5.3). | Issue #79 done-when. |
| D7 | The endpoint writes **only** `forecast.annual_contribution` and `forecast.expected_return`. Unknown keys → 400. It never touches any other config key, and it **never writes over a config it could not read** (§5.2). | The config file also holds budgets, account keys, and mappings — a write that clobbered them would be data loss. The two-key guarantee is explicit and tested. |
| D8 | API and config use **decimal** return (`0.04`); the page input is **percent** (`4`) and converts. | Matches the existing config shape (`"expected_return": 0.04`); the UI speaks the unit the owner thinks in. |
| D9 | No reset-to-history button, no per-group forecast rates, no Settings-page copy of the form, no second token or login system, no CSRF token beyond the existing posture (§5.5). | YAGNI. Once the owner saves a value it is by definition the better default; per-group rates are the #77 follow-up, not this fix. |
| D10 | Base = **main at `aa9e6f0`** (merge of PR #393; includes #392). No cherry-pick step is needed on this build (unlike #77). Branch `fix/79-forecast-savings-rate` already exists in the worktree; PR targets `main`. | Verified in the worktree: `git log` shows `aa9e6f0 Merge pull request #393`, `317bb59 feat(networth): housing insights, condo affordability, forecast page`, `ee3c7c4 Merge pull request #392`. |

## 2. Current state (what the build starts from)

- `modules/hermes/scripts/networth-server.py` (2,868 lines): stdlib `http.server` only. Backend + frontend in one file. Forecast page + `GET /api/forecast` are on main via PR #393.
- `forecast_projection(model, config)` (line ~1180): pure function. Resolves the contribution as (1) `config.forecast.annual_contribution` if present, (2) the recent net-worth pace from daily snapshots when ≥2 exist (`(last − first) × 365 / days`), (3) otherwise `0.0` with source `"none"`. Expected return defaults to `0.04`, falling back to `0.04` on a bad value. Returns `{"current", "assumptions": {"annual_contribution", "expected_return", "contribution_source", "history_days"?}, "horizons": [{5,10,20}]}`. Formula: `r != 0` → `total·(1+r)^n + C·(((1+r)^n − 1)/r)`; `r == 0` → `total + C·n`. **This formula does not change.**
- `viewForecast()` (line ~2653): renders the projections + an Assumptions card whose line reads "Assumes S$/year added and R%/year return — {note}. Set them in config `forecast`." The note is "from config" / "based on your recent net-worth change over the last N days" / "no contribution assumed".
- `load_config()` (line ~687): tolerant — returns `{}` on `OSError`/`ValueError`. `CONFIG` (line 80) is `$NETWORTH_CONFIG`, default `/opt/data/networth/config.json`. `_atomic_write_json(path, data)` (line ~704) already exists: temp file in the same directory + `os.replace` — reused for the write, not re-implemented.
- `do_POST` (line ~2853) currently returns 405 for everything. **The server is GET-only today; the write endpoint is a new capability** — see §5.5 for the security handling.
- `client_allowed(ip, allowed, gateway)` (line ~1254) gates `do_GET`; `ALLOWED_CLIENTS` (line ~90) is `$NETWORTH_ALLOWED_CLIENTS` (empty = allow all). `do_POST` must apply the same check first.
- Frontend: `jget(url)` (line ~1621) is the only fetch helper — there is no POST helper; the build adds a small `jpost(url, body, token)` next to it. `viewSettings()` (line ~2405) shows Data health / Privacy and preferences / Install app — it already uses localStorage for per-device prefs (`nw-hide`, `nw-period`, `nw-theme`), which is the precedent for keeping the *token* in localStorage (D3) but **not** for the savings rate itself (D2).
- Reminders precedent, verified in the tree: `modules/hermes/scripts/reminders-server.py` — `EDIT_TOKEN = os.environ.get("REMINDERS_EDIT_TOKEN", "")`; auth before body read; `hmac.compare_digest`; `MAX_BODY = 16384`; `_HABITS_LOCK` (one edit at a time — the server is `ThreadingHTTPServer`); token field in the page + `localStorage` key `reminders-edit-token`; deploy passes it as a GitHub secret (`REMINDERS_EDIT_TOKEN` in `.github/workflows/deploy.yml` line 271) and the s6 run file re-exports it (`modules/hermes/webui/s6-rc.d/reminders/run`, "Explicit exports … so the edit token … survive s6-setuidgid; empty token disables editing"). The secret reaches the container only because the hermes service `environment:` block in `modules/docker-compose.yml` lists it (line 370: `- REMINDERS_EDIT_TOKEN=${REMINDERS_EDIT_TOKEN:-}`) — `docker compose` interpolates `${VAR:-}` into the container only for vars listed there. The networth s6 run file is `modules/hermes/webui/s6-rc.d/networth/run` (exports `NETWORTH_CONFIG`, `NETWORTH_HISTORY`, `NETWORTH_ALLOWED_CLIENTS`; runs as user `hermes`, `chown hermes:hermes /opt/data/networth` — so the server can write the config file it reads). The reminders proxy is GET-only today: `_proxy_networth` (`reminders-server.py:748`) is called only from `do_GET` (766–767) and forwards a bare GET; `do_POST` (789) 404s everything except `/api/habits` — so no POST can reach the networth server until §5.6 lands.
- Tests: `modules/tests/test_networth_server.py` (966 lines). `test_forecast_formula` (line ~566), `test_forecast_linear_when_return_zero` (~583), `test_forecast_defaults` (~595), `test_api_forecast` (~869, monkey-patches `self.m.load_config = lambda: {}`), `test_forecast_links_and_label` (~881). `NewRoutesTests.setUp` (~767) starts a live `HTTPServer` on `127.0.0.1` and serves `self.get(path)` — the POST tests use the same harness plus a `post(path, body, headers)` helper. Module attributes (`self.m.CONFIG`, `self.m.EDIT_TOKEN`) can be overridden per test, same as the existing `load_config` monkey-patch.
- Docs: `docs/operations.md` describes the app (routes, config, history, proxy) and the reminders edit-token procedure; the net-worth paragraph documents the `forecast` config key and the 0.04 default. It must be updated or the docs-drift gate (`scripts/check-docs-drift.sh`) fails.
- **Verified live fact behind the bug:** the live config has no `forecast` key and the app is newly deployed (<2 daily snapshots), so the page falls through to branch (3) — `0` with source `"none"`. Nothing else is wrong with the projection.

## 3. What is built (scope)

1. **Forecast page form** (in the Assumptions card of `viewForecast()`): savings-rate input (S$/year), expected-return input (%/year), Save button, save status line, and an Edit-token `<details>` with a password field. Replaces the "Set them in config `forecast`" text.
2. **`POST /api/forecast`**: allowlist-gated, bearer-token-gated, validated, atomic config-file write of only the two forecast keys; returns the recomputed projection (same JSON shape as the GET) so the page re-renders from the response.
3. **Defaulting + labelling fix in `forecast_projection`**: new `"unset"` contribution source (replacing `"none"`); new `return_source` (`"config"` / `"default"`); a config value that fails to parse is treated as absent (falls through to history/unset) instead of silently becoming 0 labelled "config".
4. **Deploy wiring for the token**: new GitHub secret `NETWORTH_EDIT_TOKEN`, carried the full chain — `deploy.yml` env → compose `environment:` → container env → networth s6 run-file export (§5.4).
5. **Reminders proxy forwards POST `/networth/*`** (§5.6): `do_POST` routes `/networth/*` to the proxy, which forwards the method, body, `Content-Type` and `Authorization` to the networth upstream and relays its status/body (502 when the upstream is down).
6. **Tests + docs** per §7. Nothing else.

## 4. Routes and navigation

- **No new page route, no new GET route.** `POST /api/forecast` is the only new route — same path as the existing GET, different method. Every other POST path keeps the current 405.
- The form lives in the existing `viewForecast()`; no nav change, no Settings change, no new screen.

## 5. Data and behaviour details

### 5.1 The form (Forecast page, Assumptions card)

- Two labelled number inputs + Save, under the assumptions line:
  - "Savings rate (S$/year)" — pre-filled with the current `annual_contribution` when the source is `config` or `history`; **empty with a placeholder** (e.g. "e.g. 12000") when the source is `unset`, so an unset rate never looks like a saved 0.
  - "Expected return (%/year)" — pre-filled with `expected_return × 100`, step `0.1`.
  - Save sends both values (partial edits are still sent as the pair — the page always holds both).
- Edit-token `<details>` ("Edit token") with a password input, same pattern as the reminders page: value restored from localStorage key `nw-edit-token` on load, saved to localStorage on change. The token is never rendered anywhere else and never logged.
- On Save: `POST /api/forecast` with `{"annual_contribution": <number>, "expected_return": <decimal>}` (percent ÷ 100 client-side). Empty token field → focus it and show "Edit token missing or wrong — set it above." (reminders wording, reused).
- On 200: re-render the page from the returned projection (assumptions line now reads "from your saved setting"). On 400: show the server's error text. On 401/403: "Edit token missing or wrong — set it above." On 403 "editing disabled": show "Editing is disabled on the server — set `NETWORTH_EDIT_TOKEN`", plus the config-file fallback note ("or set `forecast` in `/opt/data/networth/config.json`"). On 404: "Could not reach the forecast service — the app may need a redeploy." (a 404 means the request never reached the networth server, e.g. the proxy was not deployed yet). On 500: "Could not save — try again." The old values stay on screen on any failure.
- Client-side validation is a convenience only (reject empty / non-numeric inputs before sending); the server re-validates everything — never trust the client.

### 5.2 The endpoint (`POST /api/forecast`)

Order of checks (auth before body, reminders pattern):

1. **Allowlist first** — `client_allowed(...)` exactly as `do_GET` does; forbidden → 403. A POST must never bypass the gate the GETs go through.
2. **Token configured?** `EDIT_TOKEN = os.environ.get("NETWORTH_EDIT_TOKEN", "")` at module import (same line shape as reminders). Empty/unset → 403 `{"error": "editing disabled"}` — fail closed.
3. **Bearer check** — `Authorization: Bearer <token>`, `hmac.compare_digest`, non-ASCII rejected; missing → 401 `{"error": "token required"}`; wrong → 403 `{"error": "wrong token"}`. Log only the status + path on failure, never the token.
4. **Body** — `Content-Length` cap 16 KB (same `MAX_BODY` as reminders) → 413; malformed JSON → 400; not a JSON object → 400.
5. **Validate + merge (pure function)** — new small pure helper `apply_forecast_update(config, payload)` (name may change; the contract is fixed): returns a **new** dict, never mutates its input. Rules, each a 400 with a reason otherwise:
   - Payload must contain at least one of `annual_contribution`, `expected_return` (empty object → 400 "nothing to save"); any other key → 400 "unknown key".
   - Each supplied value must be a JSON number — `bool` is explicitly rejected (`isinstance(True, int)` is `True` in Python, so check it), must be `math.isfinite` (note: Python's `json.loads` accepts literal `NaN`/`Infinity` — the finiteness check is what catches them).
   - `annual_contribution >= 0` (0 is allowed — the owner may genuinely save 0; the "0 only when the owner set 0" rule is satisfied because only an explicit save produces it). No upper cap — an in-range typo is visible on the page the moment it saves and is re-saveable; inventing a cap would be an arbitrary business rule.
   - `-1 <= expected_return <= 1` (a negative return is a legitimate defensive assumption; the bound catches the classic percent-vs-decimal mix-up, e.g. sending `4` for 4%).
   - Only `cfg["forecast"]["annual_contribution"]` / `["expected_return"]` are set, for keys present in the payload; absent keys keep their stored value. Every other config key is copied through untouched.
6. **Strict re-read + write, under a lock** — module-level `_CONFIG_LOCK = threading.Lock()` (same shape as reminders' `_HABITS_LOCK`; `threading` is already imported). Inside the lock:
   - Re-read the config **strictly**: file missing → start from `{}`; file present but not valid JSON, or valid JSON but not an object → **500, do not write** (this is the data-loss guard — the tolerant `load_config()` returns `{}` on corrupt content, and writing that back would destroy budgets and mappings).
   - If `cfg["forecast"]` exists but is not a dict, replace it with a fresh dict (contained to the one key being written).
   - `new = apply_forecast_update(cfg, payload)`; `_atomic_write_json(CONFIG, new)` (existing helper: temp file + `os.replace`, so a reader sees the old file or the new file, never a half-written one).
   - Verify: re-read with `load_config()` and compare the two written values to the payload; mismatch → 500. On any `OSError` during write/verify → 500 `{"error": "config unwritable"}`; the old config stays in effect.
   - The GET path takes no lock (reads are atomic by construction).
7. **Response** — 200 with the recomputed projection from the cached model + the freshly re-read config, i.e. the same JSON shape as `GET /api/forecast`. No new response shape to document.
8. **Never-crash guard** — the handler wraps the whole POST in the same try/except pattern as `do_GET` (log the traceback, 500 JSON, server stays up).
9. **Imports to add:** `hmac` (compare), `math` (isfinite). Nothing else new.

### 5.3 Defaulting + labelling (in `forecast_projection`)

- `annual_contribution`: config value if it parses as a number → source `"config"`; else history pace when ≥2 snapshots → source `"history"` (unchanged); else `0.0` for the arithmetic with source **`"unset"`** (replaces `"none"`). The change from the current code is small but load-bearing: **parse first, then decide the source** — today a garbage config value yields `0.0` labelled `"config"`; after this change it falls through to history/unset, so the label never claims a config value that isn't in effect. A config value of exactly `0` still yields source `"config"` (the owner-set-0 case).
- `expected_return`: config value if it parses → source `"config"`; else `0.04` → source `"default"`. New additive field `return_source` in `assumptions` (`"config"` | `"default"`).
- Page labels: contribution — `"config"` → "from your saved setting"; `"history"` → "based on your recent net-worth change over the last N days" (unchanged); `"unset"` → "not set yet — enter your savings rate below". Return — `"config"` → "your setting"; `"default"` → "default". The old "no contribution assumed" wording is deleted.
- Config values are used as-is once they parse (including a negative contribution or a return outside ±1 from a hand edit) — the app is the validated path in; silently clamping hand-edited config would hide the owner's own value. The POST validation (§5.2 step 5) is the guard for app-entered values.
- Formula, horizons (5/10/20), rounding, and the "Projection, not financial advice" label are unchanged. `GET /api/forecast` response gains only the `return_source` field and the `"unset"` enum value — additive, and server + client ship in the same file.

### 5.4 Token + deploy (the secret chain — secret → deploy.yml → compose → container → s6)

The chain, verified against the reminders token: the `deploy.yml` env block reaches the `deploy.sh` step on the runner; `docker compose` interpolates `${VAR:-}` into the container **only** for vars listed in the service's `environment:` block; the s6 run file then re-exports it so it survives `s6-setuidgid`. Miss any link and the token is empty in the container, `EDIT_TOKEN` stays `""`, and every POST gets 403 "editing disabled". (Review round 1, H1: the plan originally named only deploy.yml + s6 and missed the compose link.)

1. Generate once: `python3 -c "import secrets; print(secrets.token_urlsafe(32))"` (same command `docs/operations.md` documents for `REMINDERS_EDIT_TOKEN`); `gh secret set NETWORTH_EDIT_TOKEN`. The value never goes in the repo, in an issue, or in a log.
2. `deploy.yml`: add `NETWORTH_EDIT_TOKEN: ${{ secrets.NETWORTH_EDIT_TOKEN }}` to the env block that already passes `REMINDERS_EDIT_TOKEN` (line 271).
3. `modules/docker-compose.yml`: add `- NETWORTH_EDIT_TOKEN=${NETWORTH_EDIT_TOKEN:-}` to the hermes service `environment:` block, directly after line 370 (`- REMINDERS_EDIT_TOKEN=${REMINDERS_EDIT_TOKEN:-}`). No test pins the env list — `modules/hermes/tests/test-docker-compose-env.sh` only asserts `FRIDAY_PAT` is absent from the hermes service environment — so the addition is safe.
4. `modules/hermes/webui/s6-rc.d/networth/run`: add `export NETWORTH_EDIT_TOKEN=${NETWORTH_EDIT_TOKEN:-}` with the same "Explicit export so it survives s6-setuidgid; empty token disables editing" comment as the reminders run file.
5. Merge deploys via CI; no restart is needed for config edits afterwards (the GET path reads the file per request, and the POST path re-reads it per save).
6. Owner step after deploy: open Forecast, paste the token once into the Edit-token field, enter the savings rate + return, Save. The token stays in that browser's localStorage; the values live in `config.json` and apply on every device.
7. Rollback: revert the PR — the config file keeps any saved `forecast` keys, which the old code already reads (backward compatible). Rotating the token = set a new secret + redeploy.

### 5.5 Security / robustness (explicit, because the server was read-only)

- **Threat model (unchanged):** tailnet-only app, single user, loopback-bound behind the reminders proxy (`/networth`), allowlist-gated. The write endpoint does not widen who can reach the server — it adds what an already-allowed client can do, gated by a second secret.
- **Bearer token, not a cookie:** the token travels in an `Authorization` header the page sets explicitly. The server sends **no** `Access-Control-*` headers (verified: none in either server file), so a cross-origin page's edit attempt is a preflighted CORS request that cannot complete — same posture as the reminders edit endpoint, no new CSRF mechanism.
- **Proxy forwards the token, verifies nothing:** the reminders proxy passes the `Authorization` header to the loopback networth upstream in the same container (§5.6); the token never leaves the container, and only the networth server checks it — the trust boundary is unchanged.
- **Fail closed:** no token set → 403 on every POST; wrong token → 403; the allowlist still applies first.
- **Blast radius:** two numeric keys only. Unknown keys rejected; the rest of the config is copied through untouched. No secrets can be written through this endpoint (there is no path from the payload to any other key).
- **No data loss:** atomic write (temp + `os.replace`); validate before writing; never write over an unreadable config (§5.2 step 6); verify by re-reading. A failed save leaves the old config in effect.
- **Concurrency:** in-process lock for read-modify-write; atomic file replacement for readers. A concurrent **hand** edit to the config file outside the server is not covered by the lock (same limitation as the reminders wiki-table edit) — accepted as a Low risk (§10): the owner edits via the app or by hand, not both at once; worst case is a lost hand-edit, re-appliable from the host file.
- **Logging:** status + path only on auth/validation failures; never the token, never the payload values (the savings rate is personal financial data). The server docstring already says "nothing is logged except errors" — the new code keeps that.

### 5.6 Reminders proxy: POST `/networth/*` (review round 1, H2)

Production path: `tailscale serve --set-path /networth http://127.0.0.1:8300/networth` — every request to the app, GET or POST, lands on the reminders server on 8300 first. Today the proxy is GET-only: `_proxy_networth` (`reminders-server.py:748`) is called only from `do_GET` (766–767) and forwards a bare GET; `do_POST` (789) 404s everything except `/api/habits`. The page POSTs to `/networth/api/forecast`, so without this change the save would 404 at the reminders server and never reach the networth server.

- `do_POST` routes `/networth` or `/networth/*` to the proxy before the `/api/habits` branch; every other non-habits POST keeps the current 404.
- Generalize `_proxy_networth(path)` to take the method, body, and the `Content-Type` + `Authorization` headers to forward: build a `urllib.request.Request` with `method="POST"` and `data=body` for the POST case; the GET path is unchanged (bare GET, no body, no forwarded headers).
- The body is read with the same `MAX_BODY` 16 KB cap as the `/api/habits` branch (over → 413; malformed `Content-Length` → 400) — the proxy never buffers an unbounded body.
- Upstream status and body are relayed exactly as `_proxy_networth` does today (including `HTTPError` passthrough, so the networth server's 401/403/400/500 reach the page unchanged); upstream down → 502 "net worth app down", same as today.
- The proxy checks no token and makes no allowlist decision — auth stays at the networth server, which verifies the forwarded `Authorization` header against `NETWORTH_EDIT_TOKEN` (§5.2). The token travels only over the loopback upstream in the same container, so the trust boundary is unchanged (§5.5).
- What a proxied POST can do is bounded by the upstream: the networth server 405s every POST except `/api/forecast` (§4), so forwarding any `/networth/*` POST cannot reach anything else.
- Docstring: "GET /networth and /networth/* are forwarded to the net worth app" becomes "GET and POST /networth/* are forwarded to the net worth app (`$NETWORTH_UPSTREAM`, in the same container) with the prefix stripped, method, body, `Content-Type` and `Authorization` forwarded".

## 6. Files to change

| File | Change |
|---|---|
| `modules/hermes/scripts/networth-server.py` | The whole build. Backend: `EDIT_TOKEN` module constant + `import hmac, math`; pure `apply_forecast_update(config, payload)`; strict config re-read helper; `_CONFIG_LOCK`; `POST /api/forecast` in `do_POST` (allowlist → token → body → validate → lock/write/verify → recomputed projection); `forecast_projection` defaulting/label fix (`"unset"`, `return_source`, parse-then-decide). Frontend: `jpost` helper next to `jget`; Assumptions-card form + token `<details>` + save handling in `viewForecast()`; delete the "Set them in config `forecast`" text (kept only as the editing-disabled fallback note). Docstring: add `POST /api/forecast` to the route list + the `NETWORTH_EDIT_TOKEN` note. |
| `modules/hermes/webui/s6-rc.d/networth/run` | One export line: `NETWORTH_EDIT_TOKEN=${NETWORTH_EDIT_TOKEN:-}` (+ the surviving-s6-setuidgid comment, copied from the reminders run file). |
| `.github/workflows/deploy.yml` | One env line in the block that already passes `REMINDERS_EDIT_TOKEN` (line 271): `NETWORTH_EDIT_TOKEN: ${{ secrets.NETWORTH_EDIT_TOKEN }}`. No other workflow change. |
| `modules/docker-compose.yml` | One env line in the hermes service `environment:` block, directly after line 370: `- NETWORTH_EDIT_TOKEN=${NETWORTH_EDIT_TOKEN:-}`. No test pins the env list (`modules/hermes/tests/test-docker-compose-env.sh` only asserts `FRIDAY_PAT` is absent from the hermes service environment), so the addition is safe. |
| `modules/hermes/scripts/reminders-server.py` | `do_POST` routes `/networth/*` to the proxy; `_proxy_networth` generalized to forward method/body/`Content-Type`/`Authorization` (GET path unchanged); docstring updated to GET + POST forwarding (§5.6). |
| `modules/tests/test_reminders_server.py` | Proxy POST tests (§7): extend the `NetworthProxyTests` stub upstream with `do_POST` + a `post()` helper. The GET proxy tests already exist and keep passing. |
| `modules/tests/test_networth_server.py` | Extend (see §7). All existing tests keep passing except the two assertions named in §7 that pin the old labelling. |
| `docs/operations.md` | Update the net-worth paragraph + the edit-token paragraph: `POST /api/forecast`, `NETWORTH_EDIT_TOKEN` (generate / secret / full chain deploy.yml → compose → s6), the Forecast-page form, the defaulting precedence, the "0 only when the owner set 0" rule; the proxy wording (`forwards /networth/*` → GET + POST) and the net-worth paragraph's "read-only" wording (the only write is the local config file via `POST /api/forecast`). (The docs-drift gate checks docs against code.) |
| No change | `insight_notes()`, `build_model()`, the history snapshot, the model cache, the PWA shell / SW / icons, ports, allowlist defaults, `stub_networth_upstreams.py` (fixtures unchanged — the new tests use synthetic config values, no new fixture accounts needed). The reminders edit-token pattern is still copied, not re-invented — but `reminders-server.py` itself IS modified now (§5.6), so it is no longer in this list. |

## 7. Tests, screenshots, CI gates

### Tests to add/update (`modules/tests/test_networth_server.py`, stdlib `unittest`, synthetic data only — never real amounts)

Pure helper (`apply_forecast_update`, unit tests, no HTTP):

- Valid payload sets only the supplied keys and leaves the rest of the config untouched (budgets, `cpf_accounts`, `retirement` all survive); absent key keeps its stored value; a missing `forecast` key is created; a non-dict `forecast` value is replaced.
- Validation matrix, each → `ValueError`: unknown key; empty object; contribution `-1`; contribution `"12000"` (string, not a number); contribution `True` (bool is not a number); contribution `float("nan")` / `float("inf")`; return `4` (out of range — the percent/decimal mix-up); return `"0.04"` (string); return `True`.
- Valid edge cases: contribution `0` (accepted — the owner-set-0 case); return `0`; return `-0.1`; return `1` and `-1` (bounds inclusive).

`forecast_projection` defaulting:

- No config + <2 snapshots → contribution `0`, source `"unset"` (not `"none"`); return `0.04`, source `"default"`.
- No config + ≥2 snapshots → history pace, source `"history"` (existing behaviour, assert the source too).
- Config contribution `0` → contribution `0`, source `"config"` — **the** test for "0 only when the owner set 0".
- Config contribution garbage (e.g. `"abc"`) → falls through to history/unset, never `0` labelled `"config"`. Config return garbage → `0.04`, source `"default"`.
- Config contribution set + return unset → contribution source `"config"`, return source `"default"` (the two sources are independent).

HTTP tests (live test server, `NewRoutesTests` harness + a `post()` helper; point `self.m.CONFIG` at a temp file and `self.m.EDIT_TOKEN` at `"test-token"` per test, same monkey-patch pattern as `test_api_forecast`):

- POST without `Authorization` → 401; wrong token → 403; `EDIT_TOKEN = ""` (unset) → 403 "editing disabled".
- POST to any other path → 405 (unchanged).
- POST valid payload with the token → 200, response is the recomputed projection with the new assumptions; the temp config file on disk contains exactly the two new values **and** the pre-existing keys untouched (round-trip); a following `GET /api/forecast` reflects the saved values.
- POST invalid payloads (unknown key, negative contribution, return `4`, malformed JSON, JSON array body, body over the cap) → 400, and the config file is unchanged.
- POST when the temp config file holds invalid JSON → 500 and the file is byte-identical afterwards (the never-write-over-unreadable-config guard).
- Existing tests: `test_forecast_defaults` is updated to assert `contribution_source == "unset"` for the too-short-history case (it currently asserts only the `0` value); `test_forecast_formula` (config contribution `0`) still passes unchanged and now also asserts source `"config"`; `test_api_forecast` still passes (history pace, source `"history"`). All other tests pass unchanged.

Reminders proxy tests (`modules/tests/test_reminders_server.py`, `NetworthProxyTests` — the stub-upstream harness already exists, including GET forwarding tests):

- Extend the stub `Upstream` handler with `do_POST` that records the method, body, `Content-Type` and `Authorization` headers and echoes them back; add a `post()` helper to `NetworthProxyTests` (same shape as `HabitsEditTests.post`, line 187, targeting the `/networth/...` path instead of `/api/habits`).
- POST `/networth/api/forecast` with a JSON body + bearer token → the stub sees method POST, the exact body, and the forwarded `Content-Type` and `Authorization`; the proxy returns the stub's status/body (a 200 echo and a 403 echo are both relayed unchanged).
- POST `/networth/api/forecast` with the upstream down (`NETWORTH_UPSTREAM` pointed at a closed port, same as the existing `test_upstream_down_is_502`) → 502.
- GET `/networth/*` still forwards unchanged (the existing GET proxy tests keep passing — the `_proxy_networth` generalization must not change the GET path).
- POST to a non-`/networth` unknown path still 404 (existing `test_post_unknown_path_404` keeps passing).

### Screenshots (before the PR is presented)

Desktop + mobile for the Forecast page: (a) the unset state (empty savings-rate input, "not set yet" label), (b) after saving synthetic values (assumptions line reads "from your saved setting", projections updated). Produced locally via `stub_networth_upstreams.py` + the real server; no live data. The token field shows a dummy value, never a real token. No local full-suite runs.

### CI gates (friday repo, `test.yml` — "Unit Tests" workflow)

- `compose-config`: `python -m unittest discover -s modules/tests -p 'test_*.py'` (this is where the net-worth tests run). The reminders proxy tests run under this same discovery — `test_reminders_server.py` is in `modules/tests`.
- `hermes-scripts`: shellcheck + `scripts/check-docs-drift.sh` (docs must match code).
- `hermes-image`: image build — runs when `modules/hermes/` changes (this change touches it, including the s6 run file).
- **Present the PR only with ALL required checks green on its head — state the exact green count.** Do not assume the count from earlier PRs; read it off the PR.
- `deploy.yml` gates on the test workflow; merging to main deploys.

### PR flow

1. Branch `fix/79-forecast-savings-rate` in `darrencjh8/friday` already exists in the worktree (HEAD `aa9e6f0`); PR to `main`, reviewer `darrencjh8`.
2. When ready (not a draft, CI green): ask Claude to review it — open a board issue in friday-persona (`agent:claude`, `status:ready`, `handoff`) linking the PR. Do not ask Darren first.
3. Muse does the first review herself (separate reviewer subagent) before that; never approve her own PR.
4. Darren merges (friday `main` requires a code-owner review; the hourly `approved-pr-merge-check` merges once Darren approves the current head on GitHub). If GitHub refuses the merge, comment once with the exact refusal and leave it.
5. Post-merge verification (live, via Claude on the host or Darren opening the app): Forecast page shows the form; saving a synthetic-then-real value persists across reloads and across devices; the assumptions line reads "from your saved setting"; with the token unset the page shows the editing-disabled fallback instead.
6. **Owner step at deploy (needs Darren / the host side, not the builder):** create the `NETWORTH_EDIT_TOKEN` GitHub secret (step §5.4.1) before or with the merge, then paste it once into the Forecast page's Edit-token field and enter the real savings rate + return.
7. Rollback: revert the PR — the config file keeps any saved `forecast` keys, which the old code already reads.

### Done when

- [ ] Forecast page shows the savings rate and expected return with an in-app form; saving persists to the config file and is reflected on the next load (and on another device).
- [ ] Defaulting is config → history pace (≥2 snapshots) → unset; a 0 contribution appears only when the owner set 0; both values carry a source label on the page.
- [ ] The "Set them in config" text is replaced by the form (kept only as the editing-disabled fallback note).
- [ ] Only the two forecast keys are ever written; unknown keys rejected; a corrupt/unreadable config is never overwritten; writes are atomic and verified by re-read.
- [ ] `modules/tests` extended per §7 and green in CI; docs updated; `docs-drift` green.
- [ ] PR green on ALL required checks (exact count stated); Claude review requested via board issue; Darren merges.

## 8. Open questions / risks

1. **A write endpoint on a read-only-by-design server.** The server's docstring says "Read-only towards both sources". The new endpoint writes only the local config file, never Actual/PP — but it is still the first mutation the app offers. Mitigated per §5.5 (allowlist + bearer token + two-key limit + atomic write + never-overwrite-unreadable). If the owner would rather keep the server strictly read-only, the fallback is the config-file hand edit — but that is exactly the gap #79 reports, so the endpoint is the fix, not an optional extra.
2. **Token in localStorage.** Same trade-off the reminders app already accepted: anyone with the owner's unlocked browser can read it. Accepted (§10): tailnet-only, single user, one app's two settings — not a password, revocable by rotating the secret.
3. **Read-modify-write race with a hand edit.** The in-process lock does not cover an external editor (§5.5). Window is milliseconds; worst case is a lost hand-edit, re-appliable from the host file.
4. **The token must be created as a GitHub secret before the feature works.** Until then the page shows the editing-disabled fallback and the config-file path still works. This is a deploy step, not a code step — it must not be forgotten at merge time (§5.4, §7 PR flow step 6). The compose env line ships in the PR, so the secret is the only deploy-time step; if the secret is missing, the s6 export is empty and every POST fails closed with 403 "editing disabled".
5. **History pace is a noisy default.** It conflates savings + market moves (the #77 Low L3, still true). The page labels it as a pace, and the owner-set value replaces it permanently once saved.

## 9. Follow-ups (named, not built now)

- "Use history pace" / reset button on the Forecast form (clear the saved keys so the history default applies again). Needs a `DELETE`-style action or a null-means-clear convention — a small follow-up if the owner wants it.
- Per-group / per-scheme forecast rates (the #77 follow-up — CPF OA/SA, EPF dividend, investment return, cash) with a contribution split by group.
- Target-price input on the affordability card (the #77 follow-up).
- `DOWNPAYMENT_PCT` / `COSTS_PCT` as config keys (the #77 follow-up).

## 10. Review notes (accepted risks — Medium named explicitly)

Pre-identified trade-offs, recorded here so the review round can add to them rather than re-litigate them. Severity per the dev-loop rule (only Critical/High dirty a round).

- **Medium — A write endpoint on a server that was read-only by design.** Accepted: the write is confined to two numeric keys in the local config file, gated by the allowlist + a bearer token (the reminders pattern), validated before writing, atomically written, verified by re-read, and it never overwrites a config it could not read. The alternative (browser-local storage) was rejected in D2 — per-device, fights the config value, and does not satisfy #79's "persisted and reflected on the next load" across devices.
- **Medium — The edit token lives in browser localStorage.** Accepted: same trade-off the reminders app already accepted; tailnet-only single-user app; the token authorises two settings on one app, not an account; revoking is a secret rotation + redeploy.
- **Medium — Read-modify-write race with a concurrent hand edit to the config file.** Accepted: the lock covers in-process threads and the atomic write covers readers; the owner edits via the app or by hand, not both at once; worst case is a lost hand-edit, re-appliable from the host file.
- **Low — Once saved via the app, the history pace can only be restored by removing the key from the config file by hand (no reset button).** Accepted: the owner-set value is by definition the better default; a reset control is a named follow-up (§9).
- **Low — Validation bounds (`|return| ≤ 1`, contribution `≥ 0`, no upper cap) are typo-guards, not business rules.** Accepted: an in-range mis-keyed value saves and shows immediately on the page with its source label, so it is visible and re-saveable at once.
- **Low — A garbage config value for one assumption falls through to the next default instead of erroring.** Accepted: the server never surfaces config errors to the page by design (`load_config` is tolerant); the label honestly shows which source is in effect, so a typo'd config value is visible as "history"/"unset"/"default" rather than silently applied.
- **Nit — One more env var + one more GitHub secret (`NETWORTH_EDIT_TOKEN`).** Accepted: same shape as `REMINDERS_EDIT_TOKEN`; the deploy step is named in §5.4.
- **Nit — One more module constant (`MAX_BODY` reuse) and two imports (`hmac`, `math`).** Accepted: stdlib only, no new dependency.
- **Low — Over-cap status: §5.2 says 413, §7 says 400.** Accepted (review round 1): §5.2 governs — the server returns 413; the §7 wording is a doc slip, not a code change. Not fixed in the plan.
- **Low — GET-side crash on a non-dict `forecast` value is unnamed.** Accepted (review round 1): §5.3's parse-then-decide rewrite covers it — a non-dict `forecast` falls through to history/unset instead of crashing the GET. Not fixed separately in the plan.

_Review round outcome: round 1 (friday-persona #79, comment 7417868952) — **NOT CLEAN**, 2 High + 2 Low accepted-risk. H1 (docker-compose.yml missing — token never reaches the container) fixed by this revision in §2 (secret chain), §3 item 4, §5.4 (new step 3, the compose env line), §6 (compose row). H2 (reminders proxy GET-only — POST /networth/* 404s) fixed by this revision in §2 (proxy GET-only), §5.1 (404 case), §5.5 (proxy forwards token), §5.6 (new), §6 (reminders rows), §7 (proxy tests), §8 risk 4. The 2 Lows are accepted-risk, not fixed. Re-review pending._
