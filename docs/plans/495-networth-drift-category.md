QUESTIONS
q: What counts as expected drift vs real mismatch? | a: expected="market" when any involved key is a PP securities portfolio (pp-portfolio:*) — prices moved between snapshot times; expected="fx" when a mirror compares across currencies (fx flag) and is out of tolerance. Everything else out-of-tolerance stays a real mismatch (same-currency cash/balance copies, e.g. Loans, EPF, CPF timing). Live classification 2026-12-10: counted 6 = mirror rows CPF (real), IBKR (market, mixed pp-portfolio+pp cash targets), Crypto.com (market+fx) + config checks CPFIA/SGX/Bursa leaking past drift rows. After fix only CPF remains real-counted.
q: Does drift field semantics change? | a: No. Existing `drift=True` (ALL targets pp-portfolio) stays for row labels/back-compat. New `expected` field (market/fx/None) drives counting/grouping. Mixed pp-portfolio+pp-cash mirrors get expected="market" but drift=False (existing test_mixed_portfolio_and_deposit_mirror_stays_hard expectation preserved for drift).
q: Config checks (build_model list) — how classified? | a: Same rule from keys/currencies: any pp-portfolio: key in a+b -> market; else disjoint currency sets across sides -> fx; else None. CPF check (pp:CPF cash accounts, SGD both sides) stays real — timing diffs there remain visible as mismatches by design.
q: Frontend surface changes? | a: Home "copies don't match" count and Ask-Friday prompt count only non-expected mismatches. Data & checks lists checks in two sections: "Mismatches" (alert) and "Expected drift (FX / market movement)" (info icon, muted). Row mirror labels use expected text (price drift / exchange-rate drift) instead of crit diff when expected.

# Plan: expected-drift category for Networth checks (#495)

## Problem

The home "copies don't match" count mixes real mismatches with expected
FX and market-movement drift, so real problems hide among noise (the
Mari Loan gap in #490 was invisible in a count of 7). Live enumeration
2026-12-10: counted 6 = mirror rows CPF (real), IBKR (mixed
pp-portfolio targets, drift=False today because drift requires ALL
targets pp-portfolio), Crypto.com (fx + pp-portfolio), plus config
checks CPFIA/SGX/Bursa whose mirror rows are drift-flagged but whose
config-check entries leak into the frontend `other` count because
coverage only includes non-drift bad rows.

## Fact-check (base be2a38e)

- `compare_mirrors` (networth-server.py ~2035+): `drift` = not ok and no
  missing and ALL targets pp-portfolio:. `fx` computed for cross-currency
  mirrors but not carried on the check dict (only on row mirror info).
- `build_model` config checks (~1827): no drift/fx/expected fields;
  tolerance max(50, 1%).
- Frontend `mismatches()` (app.js:264): bad = mirror ok===false &&
  !drift; other = non-Mirror checks !ok whose keys are not covered by
  bad rows. Drift rows' config checks therefore leak into `other`.
- Checks page render (app.js:~1640): single list, alert icon unless
  ok||drift; label suffix "· price drift" when c.drift.
- Existing tests: `test_mixed_portfolio_and_deposit_mirror_stays_hard`
  pins drift=False for mixed pp-portfolio+pp-cash targets — preserved
  by keeping drift semantics and adding `expected` alongside.

## Change

Server (`modules/hermes/scripts/networth-server.py`):
1. `compare_mirrors`: compute
   `expected = "market" if any(k.startswith("pp-portfolio:") for k in m["of"]) else ("fx" if fx else None)`
   when not ok and no missing and targets non-empty; else None.
   Add `expected` to check dict and mirror `info`. `drift` unchanged.
2. `build_model` config checks: compute expected from a_keys+b_keys
   (market if any pp-portfolio: key; fx if currency value-sets of the two
   sides are disjoint and both non-empty); add `expected` and
   `drift = (expected == "market")` to the check dict.

Frontend (`modules/hermes/webui/networth/app.js`):
3. `mismatches()`: expected-of-check = `c.expected || (c.drift ? "market" : null)`;
   bad rows filtered by `!expectedOf(r.mirror)`; covered set includes
   expected-bad row keys too; `other` excludes expected checks.
4. Checks page: render real checks under "Mismatches" and expected
   checks under "Expected drift (FX / market movement)" (info icon,
   muted diff, suffix "price drift"|"exchange-rate drift").
5. Row mirror label (mirrorText): when mirror not ok but expected,
   show muted expected-drift text instead of crit diff (fx →
   exchange-rate drift; market → price drift, existing wording).

No config changes needed; stale config lists untouched.

## Tests

- Server (python, RED first):
  - mixed pp-portfolio+pp-cash mirror out of tolerance: expected="market",
    drift=False (existing hard-test expectation preserved).
  - fx-only mirror out of tolerance (>3%): expected="fx".
  - all-pp-portfolio mirror: expected="market", drift=True (unchanged).
  - build_model config check with pp-portfolio key: expected="market";
    CPF-like cash check (pp cash accounts, same currency): expected=None.
  - same-currency cash mirror out of tolerance: expected=None.
- Frontend: no JS harness; verify by browsing Networth after deploy:
  home count drops to real-only (live expectation: 1 = CPF), checks page
  shows Loans green/absent-from-mismatches, expected section lists
  IBKR/Crypto/CPFIA/SGX/Bursa with drift labels.
- Full `test_networth_server.py` suite green; `#487` PII control green
  (synthetic fixtures only).

Test command: `python3 -m unittest discover -s modules/tests -p test_networth_server.py`.

## Rollout

Merge → CI/CD deploy updates hermes container networth server + webui →
next Networth read: home count = real mismatches only; expected drift
visible but categorised. Loans/EPF-style cash mismatches still alert.
