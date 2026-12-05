QUESTIONS
q: When avg_spend is 0.0 with instalments set, should emergency_target be monthly_need * emergency_months instead of None? | a: Yes — the issue states the target must cover the instalments; monthly_need is already correct in that case.
q: When there is no spending data at all (avg_spend is None), should the fields stay None? | a: Yes — None still means "no data"; only the 0.0 case changes.
q: Does the frontend need a change to display the new numbers? | a: No — app.js already renders ins.emergency_target / ins.runway_months as numbers (mhtml, emPct guard); null was the only value it could not show.
q: Does the same None-vs-0.0 conflation in savings_rate (gated on avg_income) belong in this fix? | assumption: No — out of scope; the issue names only emergency_target and runway_months. Flag it on the issue if the reviewer wants it tracked separately.

# Plan: emergency target stays null when living costs are 0 but loan instalments are set

- Issue: darrencjh8/friday-persona#99 (follow-up from the review of friday#407, merged d7cb5ed4).
- Base: d7cb5ed430a42e76bc96d81649d116a77786385f. Branch: fix/99-emergency-target-zero-spend.
- Change kind: bug, one-line fix (two gate expressions, same line pattern).

## Goal

`emergency_target` and `runway_months` in Insights must be computed when the
owner has zero living costs but scheduled loan instalments, instead of both
staying `None`.

## Root cause (verified in the worktree)

In `insights_projection` (`modules/hermes/scripts/networth-server.py`,
~line 1956):

```python
emergency = (monthly_need * emergency_months) if avg_spend else None
...
"runway_months": (round(liquid_cash / monthly_need, 1)
                  if avg_spend and monthly_need else None),
```

Both gates test the truthiness of `avg_spend`, conflating "no data"
(`avg_spend is None`, `months` empty) with "zero living costs"
(`avg_spend == 0.0`). The zero case arises when all three prior months'
only outflow was loan paydowns: `spent` is `total_spent - loan_repayments`
= 0.0 each month, while `monthly_need = (avg_spend or 0.0) + instalments`
is the instalment sum (> 0). So a real monthly need exists but both
outputs are `None`.

## Fix

Gate on `None` instead of truthiness, in the same two expressions:

```python
emergency = (monthly_need * emergency_months) if avg_spend is not None else None
...
"runway_months": (round(liquid_cash / monthly_need, 1)
                  if avg_spend is not None and monthly_need else None),
```

- No-data case unchanged: `avg_spend is None` still yields `None` for both.
- Zero-need case unchanged: `monthly_need == 0` (no spend, no
  instalments) still yields `runway_months None` (division guard kept)
  and `emergency_target 0.0`.
- Knock-on, intended: `investable_cash` subtracts the emergency target once
  it exists (`investable = liquid_cash - (emergency or 0) - due_total`),
  so cash kept aside now reflects the instalments.

No other file changes. No frontend change (see QUESTIONS). No config,
schema, or API-shape change: both fields keep their existing types
(number or null).

## Reproduction / verification

- Repro test (already written, fails at base):
  `modules/tests/test_networth_emergency_zero_spend.py` —
  `ZeroSpendEmergencyTests.test_emergency_target_and_runway_when_only_loan_paydowns`.
  Synthetic ledger: each of 2025-12, 2026-01, 2026-02 has only a
  −6000 loan-repayment expense plus income; config
  `{"emergency_months": 6, "loan_instalments": {"actual:B:Car Loan": 500}}`,
  Cash 40000. Asserts `avg_spend == 0.0`, `monthly_need == 500.0`,
  `emergency_target == 3000.0`, `runway_months == 80.0`.
  Verified RED at base: `TypeError` on `None - float` at the
  `emergency_target` assertion. Recorded with the dev-loop driver
  (phase REPRODUCED).
- GREEN control: the same test must pass at HEAD after the fix.
- Regression: `python -m unittest discover -s modules/tests -p 'test_*.py'`
  (the repo's CI test command, `.github/workflows/test.yml`) must pass;
  in particular the existing
  `LoanRepaymentInsightTests.test_savings_rate_and_emergency_leave_paydowns_out`
  (avg_spend 4000, target 6 × 4500) must be unchanged.

## Acceptance

1. The repro test passes at HEAD (was RED at base).
2. Full `modules/tests` suite green.
3. `avg_spend is None` (no ledger months) still yields
   `emergency_target` and `runway_months` `None`.
4. No changes outside `modules/hermes/scripts/networth-server.py` and the
   new test file.
