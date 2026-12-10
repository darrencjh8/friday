QUESTIONS
q: What counts as expected drift vs real mismatch? | a: expected="market" when any involved key is a PP securities portfolio (pp-portfolio:*) — prices moved between snapshot times; expected="fx" when a mirror compares across currencies (fx flag) and is out of tolerance. Everything else out-of-tolerance stays a real mismatch (same-currency cash/balance copies, e.g. Loans, EPF, CPF timing). Live classification 2026-12-10: counted 6 = mirror rows CPF (real), IBKR (market, mixed pp-portfolio+pp cash targets), Crypto.com (market+fx) + config checks CPFIA/SGX/Bursa leaking past drift rows. After fix only CPF remains real-counted.
q: Does drift field semantics change? | a: No. Existing `drift=True` (ALL targets pp-portfolio) stays for row labels/back-compat. New `expected` field (market/fx/None) drives counting/grouping. Mixed pp-portfolio+pp-cash mirrors get expected="market" but drift=False (existing test_mixed_portfolio_and_deposit_mirror_stays_hard expectation preserved for drift). `expected` is set ONLY when not ok and nothing missing (guard applies to mirrors and config checks alike); ok or missing rows/checks always carry expected=None (and drift=False on config checks).
q: Config checks (build_model list) — how classified? | a: Same rule from keys/currencies, present rows only: any pp-portfolio: key in a+b -> market; else currency sets of the two sides (from rows actually in by_key) disjoint and both non-empty -> fx; else None — and only when not ok and not missing. CPF check (pp:CPF cash accounts, SGD both sides) stays real — timing diffs there remain visible as mismatches by design.
q: Frontend surface changes? | a: Home "copies don't match" count and Ask-Friday prompt count only non-expected mismatches. Data & checks lists expected checks in their own "Expected drift (FX / market movement)" section (info icon, muted); ok and real checks stay in Cross-checks as today. Every `!drift` render gate is replaced by an expected check: mismatches() counting, mirrorNotice (both counted and not-counted sides, incl. hiding the "Ask Friday to fix this" button when expected), accountItem crit-text/icon/suffix, and the checks-page icon/suffix. Covered-set is NOT extended to expected rows (round-1 M2 cut): `other` relies on expected-exclusion; covered stays built from non-expected bad rows only, so a distinct real check sharing a key with an expected mirror row still counts.
q: Non-frontend drift consumers (monthly mirror review prompt + skill)? | a: They must see the same category (round-2 N1), else the 1st-of-month review asks for broker evidence on expected rows and contradicts the muted UI. The seed prompt's mirror field list gains `expected`, and its routine-frame sentence fires on `expected` (market or fx) instead of only `drift: true`; the networth-mirrors SKILL.md drift definition/evidence table is reworded from `drift` to `expected` (keeping drift=True rows covered, since all-pp-portfolio drift rows also carry expected="market").

# Plan: expected-drift category for Networth checks (#495)

## Problem

The home "copies don't match" count mixes real mismatches with expected
FX and market-movement drift, so real problems hide among noise (the
a loan-account gap in #490 was invisible in a count of 7). Live enumeration
2026-12-10: counted 6 = mirror rows CPF (real), IBKR (mixed
pp-portfolio targets, drift=False today because drift requires ALL
targets pp-portfolio), Crypto.com (fx + pp-portfolio), plus config
checks CPFIA/SGX/Bursa whose mirror rows are drift-flagged but whose
config-check entries leak into the frontend `other` count because
coverage only includes non-drift bad rows.

## Fact-check (base be2a38e, verified in plan-pack)

- `compare_mirrors` (networth-server.py:1991+): `drift` = not ok and no
  missing and ALL targets pp-portfolio:. `fx` computed for cross-currency
  mirrors but not carried on the check dict (only on row mirror info).
  Base `info` dict (~:2016) and missing-only check branch (~:2054) have
  no `expected` key today (round-1 L1).
- `build_model` config checks (~:1827): no drift/fx/expected fields;
  tolerance max(50, 1%); ok already incorporates `not missing`.
  Currency sets for classification must come from rows present in
  by_key, not from key strings alone (round-1 H1).
- Frontend `mismatches()` (app.js:264): bad = mirror ok===false &&
  !drift; other = non-Mirror checks !ok whose keys are not covered by
  bad rows. Drift rows' config checks therefore leak into `other`.
- Crit rendering sites gated on `!drift` (round-1 M1): `mirrorNotice`
  not-counted side (~:898: cmp text, warn/info notice class+icon, and
  the fix button), `mirrorNotice` counted side (~:908: per-item drift
  suffix and `bad` warn computation), `accountItem` (~:919: crit-text
  class, alert icon, diff suffix). `mirrorText` itself only builds the
  "Mirror of X" label and is NOT a diff site.
- Checks page render (~:1640): single list, icon tick/alert/info by
  ok/drift, suffix "· price drift" when c.drift; fix-all button driven
  by mismatches().count.
- Existing tests: `test_mixed_portfolio_and_deposit_mirror_stays_hard`
  pins drift=False for mixed pp-portfolio+pp-cash targets — preserved
  by keeping drift semantics and adding `expected` alongside.

## Change

Server (`modules/hermes/scripts/networth-server.py`):
1. `compare_mirrors`: `expected = "market" if any(k.startswith("pp-portfolio:")
   for k in m["of"]) else ("fx" if fx else None)` ONLY when not ok and no
   missing and targets non-empty; else None. Add `expected` to the main
   check dict and mirror `info` update. Init `expected=None` in the base
   `info` dict and in the missing-only check dict (round-1 L1).
   `drift` unchanged. Market takes precedence over fx (Crypto.com case).
2. `build_model` config checks: compute expected ONLY when not ok and
   not missing (round-1 H1 guard, same as step 1): market if any
   pp-portfolio: key in a_keys+b_keys; else fx if currency sets of the
   two sides — built from rows present in by_key (their `values` keys) —
   are disjoint and both non-empty; else None. Add `expected` and
   `drift = (expected == "market")` to the check dict. Ok or missing
   checks get expected=None, drift=False.

Frontend (`modules/hermes/webui/networth/app.js`): add one helper
`expectedOf(x) = x && (x.expected || (x.drift ? "market" : null))`
(back-compat for any payload without the new field) and use it at every
site below; no other `!drift` gates remain for counting/rendering.
3. `mismatches()`: bad = mirror ok===false && !expectedOf(r.mirror);
   covered built from bad rows ONLY (round-1 M2: do NOT add expected-bad
   keys); other = non-Mirror checks !ok && !expectedOf(c) whose keys are
   not covered. Duplicate mirror/config pairs classify identically on
   both sides, so expected-exclusion alone removes the leak, while a
   distinct real check sharing a key with an expected row still counts.
4. Checks page: partition checks into expected (!ok && expectedOf(c))
   vs rest. Rest renders as today under Cross-checks (tick if ok, alert
   otherwise). Expected render under their own section "Expected drift
   (FX / market movement)": info icon, muted diff amount, suffix
   "price drift" (market) or "exchange-rate drift" (fx) via expectedOf.
   Only render the expected section when non-empty. Fix-all button
   unchanged (already driven by mismatches().count, now real-only).
5. Row sites (round-1 M1), replacing every `!drift` gate with
   `!expectedOf(...)`:
   - `mirrorNotice` not-counted: cmp text when not ok shows muted
     expected text ("price drift since the last monthly sync…" for
     market; exchange-rate drift wording for fx) instead of crit diff;
     notice class/icon warn only when not ok && !expectedOf(m); fix
     button rendered only when not ok && !expectedOf(m) (hides the
     dead-end button whose prompt would be empty).
   - `mirrorNotice` counted side: per-item suffix muted "price drift" /
     "exchange-rate drift" when expectedOf(x.mirror); `bad` warn only
     when some mirrored-by row is ok===false && !expectedOf(...).
   - `accountItem`: crit-text class and alert icon only when not ok &&
     !expectedOf(r.mirror); suffix muted expected text when expected,
     crit mirrorDiffText only when not ok && !expectedOf.
   `mirrorDiffText` itself unchanged (only called from non-expected
   branches after this change).

Non-frontend consumers (round-2 N1):
6. `modules/hermes/50-seed-defaults` monthly mirror-review prompt:
   add `expected` to the mirror field list (`mirror.of/why/currency/
   value/target/diff/ok/fx/drift/expected`) and reword the routine-frame
   sentence to fire when `expected` is "market" or "fx" (expected FX /
   market movement, not a mismatch; frame as routine re-sync/revalue,
   do not ask for evidence), keeping the drift:true case covered.
7. `modules/hermes/skills/networth-mirrors/SKILL.md`: reword the drift
   definition (:14-18), the evidence-field list (:53-56) and the
   evidence table row (:142, "non-drift mismatch only") from `drift` to
   `expected` (market/fx), so the skill judges expected rows as routine,
   not evidence-worthy mismatches.

No config changes needed; stale config lists untouched.

## Tests

Server (python, RED first — named new tests in
`modules/tests/test_networth_server.py`, class `ExpectedDriftTests`;
existing mixed test extended to also assert expected):
Mirrors via compare_mirrors:
- Existing `test_mixed_portfolio_and_deposit_mirror_stays_hard` extended
  (round-2 N3 cut: no duplicate fixture) to also assert
  expected="market" on both row mirror info and check dict, drift=False
  unchanged.
- `test_fx_only_mirror_expected_fx` — cross-currency mirror >3% out,
  no pp-portfolio: expected="fx", drift=False.
- `test_all_pp_portfolio_expected_market_drift_true` — expected="market",
  drift=True (existing behavior preserved).
- `test_same_currency_cash_expected_none` — pp cash targets, same
  currency, out of tolerance: expected=None, drift=False.
- `test_in_tolerance_pp_mirror_expected_none` — ok pp-portfolio mirror:
  expected=None, drift=False (round-1 H1 guard).
- `test_missing_pp_portfolio_mirror_expected_none` — target missing:
  check and info carry expected=None (key present, no KeyError;
  round-1 L1), drift=False.
Config checks via build_model:
- `test_config_check_pp_portfolio_expected_market` — pp-portfolio key,
  out of tolerance, nothing missing: expected="market", drift=True.
- `test_config_check_fx_expected_fx` — disjoint currency sets from
  present rows, no pp-portfolio key, out of tolerance: expected="fx",
  drift=False (round-1 M3 gap).
- `test_config_check_ok_pp_expected_none` — in-tolerance pp-portfolio
  check: expected=None, drift=False (round-1 H1 guard).
- `test_config_check_missing_pp_expected_none` — pp-portfolio key absent
  from rows: expected=None, drift=False, missing listed (round-1 H1).
- `test_config_check_same_currency_cash_expected_none` — CPF-like cash
  check out of tolerance: expected=None (stays a real mismatch).

Frontend (no JS harness in repo; gateable static assertions, round-1
M3): new python test class `ExpectedDriftJsTests` in the same file
reading `modules/hermes/webui/networth/app.js` as text:
- `test_js_mismatches_excludes_expected_and_keeps_covered_narrow` —
  mismatches() source contains `!expectedOf(` for bad rows and for
  `other`; covered set built only from bad (assert no expected-row keys
  added — covered line references bad only).
- `test_js_row_sites_use_expected` — mirrorNotice and accountItem
  sources use expectedOf for warn/fix-button/crit gates (fix button
  condition includes expectedOf; no remaining `!m.drift`/`!r.mirror.drift`
  crit gate in those functions).
- `test_js_checks_page_groups_expected` — checks render partitions by
  expectedOf and contains the "Expected drift" section title.
Plus `test_js_syntax_parses` in the same class: `@unittest.skipUnless(
shutil.which("node"))` guard (precedent
test_compose_laptop_override.py) running `node --check app.js`
(round-2 N2) — app.js is a classic script, parseable as-is; where node
exists (local dev, possibly CI ubuntu-latest) a template syntax error
fails pre-merge instead of blanking the page post-deploy. Static
assertions remain the always-on gate; post-deploy browse verification
(below) is the live confirmation. The
distinct-real-check case (round-1 M2 trigger) is covered by the
covered-narrow assertion: a real check sharing a key with an expected
row is not covered (covered from bad only) and not expected itself, so
it remains in `other`.

Consumer fragments (round-2 N1): extend
`modules/tests/test_networth_mirror_review_seed.py` (existing fragment
pattern) to assert the seed prompt lists `expected` in the mirror field
list and frames expected market/fx as routine/no-evidence; SKILL.md
fragment assertions (same test class or file) that the drift definition
and evidence-table row key on `expected`, not drift-only.

Full suite green, including the #487 PII control file (synthetic
fixtures only; round-1 M3 — named explicitly in the command).

Test command:
`.venv/bin/python -m unittest discover -s modules/tests -p test_networth_server.py`
and `.venv/bin/python -m unittest modules.tests.test_issue_487_pii_loan_name`
and `.venv/bin/python -m unittest discover -s modules/tests -p test_networth_mirror_review_seed.py`
(all must run; discover layout as used in this repo).

## Rollout

Merge → CI/CD deploy updates hermes container networth server + webui →
next Networth read: home count = real mismatches only; expected drift
visible but categorised. Loans/EPF-style cash mismatches still alert.
Post-deploy browse verification (pre-merge gate is the static tests
above; this is confirmation, not the only evidence): home count drops
to real-only (live expectation: 1 = CPF), checks page shows Loans
green/absent-from-mismatches, expected section lists
IBKR/Crypto/CPFIA/SGX/Bursa with drift labels, no fix button on
expected rows.
