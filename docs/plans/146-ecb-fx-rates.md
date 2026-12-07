# Plan: price foreign holdings with ECB reference rates (friday-persona #146)

## QUESTIONS
q: Where does the ECB fetch run — inside build_model or in the rebuild path? | a: In the rebuild path (_do_rebuild), passed into build_model as an optional argument, so tests call build_model with no network.
q: File cache or in-memory cache for the day's rates? | a: In-memory module-level cache keyed by calendar date; one ECB fetch per process-day at most. No new file, no new env var. A server restart refetches once.
q: What wins when ECB covers a currency that fx_fallback also pins? | a: ECB wins. Existing merged rates (fx_rates_used, then fx_fallback overriding) are the per-currency fallback only where ECB has no rate, and the whole fallback when ECB is down.
q: What is fx_as_of when ECB is down? | a: null. The UI shows fallback wording instead of a date.
q: Does the UI change? | a: Yes, one line in the Sources card in modules/hermes/webui/networth/app.js, next to the rates it already lists.
q: Which currencies get ECB rates? | a: Every currency in the ECB feed is converted to SGD-per-unit; the merge is per currency, so any model currency ECB covers is priced from ECB. SGD stays 1.0.
q: What timeout does the ECB fetch use? | a: 10 seconds, matching _fetchLiveRates in tools.js. The server's 180 s HTTP_TIMEOUT is too long for a rebuild path.
q: How is the ECB XML parsed — what about its namespace? | a: Stdlib xml.etree.ElementTree, handling the default namespace http://www.ecb.int/vocabulary/2002-08-01/eurofxref. Feed shape verified live 2026-12-07: Cube time='2026-12-04', Cube currency/rate per currency, SGD 1.4002.
q: What if the ECB feed has no SGD rate? | a: Treat the whole fetch as failed (None) — the cross-rate has no anchor without SGD-per-EUR.
q: Does an ECB failure add a model error? | a: No. One stderr line, silent fallback to existing rates; fx_as_of null is the visible signal.

## Goal
Match Portfolio Performance desktop pricing: foreign holdings in the net worth
app are priced from ECB euro reference rates crossed through EUR, instead of
the open.er-api.com rates that come in via pp-status `summary.fx_rates_used`.
Same-day comparison showed the two feeds within ~0.2% per currency (~0.02% on
the total), so this is a correctness match, not a gap fix.

## Facts (verified in the worktree, base 0ef265e)
- `modules/hermes/scripts/networth-server.py:1632-1634` — `build_model` builds
  `rates` from `pp_status.summary.fx_rates_used`, then `rates.update(
  config.get("fx_fallback", {}))`, so fx_fallback currently overrides the
  live rates. `to_sgd` (line 392) special-cases SGD at 1.0 and reports any
  other currency with no rate in `model["errors"]`. The model already exposes
  `"fx": rates` (line 1800); there is no `fx_as_of` yet.
- `build_model` has exactly one production caller, `_do_rebuild` (line 2440),
  which calls it as `build_model(config, actual_data, pp, today_local(),
  errors, wiki_text)`. Tests call it directly with synthetic data.
- The ECB feed is free, no key, published each working day. Verified live:
  `https://www.ecb.europa.eu/stats/eurofxref/eurofxref-daily.xml` returns
  `<Cube time='2026-12-04'>` with per-currency `<Cube currency rate>`
  (USD 1.0801, MYR 4.5235, SGD 1.4002 per EUR). Note the reference date lags
  over weekends — on a Monday the feed still shows Friday's date, and
  `fx_as_of` shows that date, not today.
- The portfolio-tracker's `_fetchLiveRates` (`modules/portfolio-tracker/src/
  tools.js:2062`) is untouched — out of scope per the issue.
- `modules/hermes/webui/networth/app.js:1646` already lists the model's `fx`
  rates in a Sources card (`1 USD -> S$...`); `app.js:551,1546` show the
  `generated_at` stamp. No FX date is shown anywhere today.
- Tests: `modules/tests/test_networth_server.py`, stdlib `unittest`, synthetic
  data only, module loaded via `importlib` (`load_module()`). CI runs
  `python -m unittest discover -s modules/tests -p 'test_*.py'`
  (`.github/workflows/test.yml:163`). Existing `PP_STATUS` fixture has
  `fx_rates_used` USD 1.3 / MYR 0.3 / SGD 1.
- No new dependency: `xml.etree.ElementTree` is stdlib. No config change, no
  new env var, no new file.
- `model["fx"]` is also read by the forecast (`networth-server.py:2800`,
  USD rate) — ECB rates flow through it unchanged in shape.

## Change
1. `networth-server.py`: add `ECB_URL =
   "https://www.ecb.europa.eu/stats/eurofxref/eurofxref-daily.xml"` and
   `import xml.etree.ElementTree as ET`.
2. Add pure `_parse_ecb_rates(text)` -> `({currency: SGD-per-unit},
   reference_date)` or `None`. Parse the `Cube time` date and each
   `Cube currency/rate` (X per EUR). Anchor on the feed's SGD rate:
   `X -> SGD = SGD-per-EUR / X-per-EUR`; EUR itself is `SGD-per-EUR`;
   SGD is 1.0 by the same division. Return `None` when the XML is
   malformed, the date is missing, or SGD is absent. Skip (don't fail) a
   single currency whose rate is unparsable or <= 0 — it falls back
   per currency. Keep full float precision; no rounding (display rounds
   already, `app.js` `toFixed(4)`).
3. Add `fetch_ecb_rates()` — `urllib.request.urlopen(ECB_URL, timeout=10)`,
   read text, return `_parse_ecb_rates(text)`; on any exception write one
   `sys.stderr` line (`networth: ECB rates unavailable: <type>`) and return
   `None`. Never raise into the rebuild.
4. Add `get_ecb_rates(today)` — module-level day cache (`_ecb_cache` dict
   keyed by date): return the cached `(rates, as_of)` when the cached date
   is `today`, else fetch once and cache the result, including a `None`
   (failed) result? No — do not cache failures; a later rebuild the same
   day retries, one small request each. Only a successful fetch is cached.
5. `build_model(..., ecb=None)` — new optional keyword argument at the end
   of the signature (existing positional calls keep working). When `ecb`
   is a `(rates, as_of)` tuple: overlay the ECB rates onto the merged
   existing rates (`rates.update(ecb_rates)` after the fx_fallback update)
   and set `model["fx_as_of"] = as_of`. When `ecb` is `None`: behaviour
   unchanged, `model["fx_as_of"] = None`. This is a deliberate precedence
   change: a rate pinned in `fx_fallback` no longer wins over ECB for a
   currency ECB covers — that is the issue's stated intent ("use these
   rates in place of fx_rates_used", fallback only when ECB is missing).
6. `_do_rebuild`: before `build_model`, call `get_ecb_rates(
   today_local().date())` and pass the result as `ecb=`. The warm-start
   path (`_load_last_fetch`) needs no change — the ECB fetch is fresh per
   rebuild, and the day cache makes it one network call per day. Trend
   history (`month_end_networth`) takes the same `rates`, so it picks up
   ECB rates with no extra change.
7. `app.js` Sources card (line 1646): one line under the listed rates —
   `ECB rates as of <fx_as_of>` when set, else `Fallback rates (ECB
   unavailable)`. Use the existing `esc()`/`fmtDate()` helpers.
8. No change to `fetch_sources`, `to_sgd`, the forecast, or the
   portfolio-tracker. No PII: tests and fixtures use synthetic numbers
   only (the repo is public — no real balances, returns, or account names).

## Tests (modules/tests/test_networth_server.py, new class EcbFxTests)
Synthetic numbers only. The ECB XML fixture is a small hand-written snippet
in the test, e.g. SGD 1.4000, USD 1.0800, MYR 4.5000 per EUR, date
2026-12-04.
- `test_ecb_cross_rate_maths`: `_parse_ecb_rates` on the fixture returns
  USD -> 1.4000/1.0800 (~1.2963), MYR -> 1.4000/4.5000 (~0.3111),
  EUR -> 1.4000, SGD -> 1.0, date "2026-12-04".
- `test_ecb_rates_used_in_model`: `build_model` with `ecb=` from the
  fixture prices the USD/MYR holdings from ECB (not from the fixture's
  `fx_rates_used` USD 1.3 / MYR 0.3), and `model["fx_as_of"] ==
  "2026-12-04"`.
- `test_ecb_missing_currency_falls_back`: a holding in a currency absent
  from the ECB fixture (e.g. `ZZZ`, present in `fx_rates_used`) is priced
  from `fx_rates_used`; `fx_as_of` is still set. A currency missing from
  both keeps the existing "No exchange rate" error path.
- `test_ecb_down_falls_back`: `build_model` with `ecb=None` uses
  `fx_rates_used` + `fx_fallback` exactly as today, and
  `model["fx_as_of"] is None`. `fetch_ecb_rates` with `urlopen`
  monkeypatched to raise `URLError` returns `None`.
- `test_ecb_malformed_feed_returns_none`: `_parse_ecb_rates` on garbage
  XML, and on a feed with no SGD rate, returns `None`.

## Verification
- RED control: the new tests fail at base (no `_parse_ecb_rates`,
  no `fx_as_of`, no `ecb` parameter).
- GREEN: `python -m unittest discover -s modules/tests -p
  'test_networth_server.py'` passes at HEAD; full suite is CI's job
  (`test.yml:163`), not run locally.
- CI: no workflow change — the new tests are picked up by the existing
  discover command. A plan-only change to this file needs no CI run; the
  build PR runs it.

## Out of scope (not this issue)
- Changing the portfolio-tracker's own rate source (open.er-api.com).
- The PP-file reconciliation Hermes is checking, and the CPF / CPFIA
  reconciliation checks failing for data reasons.
- Any change to `fx_fallback` config on the host.

## Risks
- Weekend lag: `fx_as_of` shows the last working day's ECB date (e.g.
  Friday on a Monday). That is the feed's own date, shown honestly.
- ECB feed format change: parse returns `None`, silent fallback to
  existing rates — the failure mode is the old behaviour, not an outage.
- `fx_fallback` precedence change (step 5): if the owner pinned a rate
  deliberately, ECB now wins for that currency while ECB is up.
