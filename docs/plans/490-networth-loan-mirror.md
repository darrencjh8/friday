QUESTIONS
q: Why does the pp:Loan cross-check miss new loan accounts if grouping is dynamic? | a: Grouping is dynamic (default_group: Actual + offbudget + negative -> Loans), but the pp:Loan mirror's source list is a fixed config list in networth config state (GXS Flexi Loan, Trust Loan, PTPTN MYR — verified live 2026-12-10). compare_mirrors sums exactly that list, so Mari Loan never enters the Actual side (prod diff -44,338 reproduced in RED test)
q: Dynamic derivation predicate? | a: Actual rows from the Darren SGD budget that are off-budget with negative balance — the same set the PP sync sums (JEV-decided loans live in portfolio-tracker state on prod, not readable here; offbudget+negative in SGD is the networth-side equivalent and matches default_group Loans without its config-override surface). PTPTN (MYR budget) drops out; its SGD mirror Malaysia Debts is in the set, so the comparison becomes exact instead of FX-approximate
q: Scope: special-case pp:Loan or generalize mirrors? | a: Special-case pp:Loan in compare_mirrors only. Generic group-query mirrors are a bigger schema change; one named special case with a comment is the ponytail floor. All other mirrors keep config lists.
q: What if the dynamic set is empty or pp:Loan row absent? | a: Empty set -> targets empty, existing missing/empty handling applies (ok=False only via missing list; targets empty and missing empty yields no check append — same as a config mirror with all targets absent except missing tracking). Absent pp:Loan row -> loop skips as today via by_key.get

# Plan: dynamic pp:Loan mirror sources in Networth (#490)

## Problem

Networth Data & checks cross-check "Loans (Actual vs PP Loan)" mismatches
by +44,400 after #485 fixed the PP sync: PP side is correct (-60,727.03),
Networth's Actual side aggregates a fixed config mirror list
(GXS/Trust/PTPTN) that predates Mari Loan. Every future loan account
recreates the mismatch until someone hand-edits the mirror config. Owner
requirement: dynamic, no per-account fixes.

## Fact-check (base 9807bc1)

- `modules/hermes/scripts/networth-server.py` `default_group` (line ~477):
  Actual + offbudget + balance<0 -> "Loans" (dynamic grouping exists).
- `compare_mirrors` (~1991): for mirror key `pp:Loan`, targets come from
  config `mirrors["pp:Loan"]["of"]` verbatim. Live config
  (/opt/data/networth/config.json in hermes container):
  `{"of": ["actual:Darren SGD:GXS Flexi Loan", "actual:Darren SGD:Trust
  Loan", "actual:Darren MYR:PTPTN"], "why": "Written by the PP sync..."}`.
- Rows carry key/source/offbudget/balance/sgd/values; Actual keys are
  `actual:<Budget>:<Name>` (budgets "Darren SGD"/"Darren MYR").
- RED test reproduces prod exactly: pp:Loan -60727.03 vs stale-list target
  -16388.98 -> diff -44338.05, ok=False.
- Stale config list itself is left in place (harmless once derivation
  overrides it for pp:Loan); no config migration needed.

## Change

`modules/hermes/scripts/networth-server.py`, in `compare_mirrors`, when
`key == "pp:Loan"`: replace `m["of"]` with derived sources:

```python
m["of"] = [r["key"] for r in rows
           if r["key"].startswith("actual:Darren SGD:")
           and r.get("offbudget") and (r.get("balance") or 0) < 0]
```

(with a comment naming #490 and why the config list is bypassed for this
key). Nothing else changes: currency/FX/tolerance logic downstream is
unchanged; with all-SGD targets the comparison runs in SGD exactly.
`mirrored_by` markings follow the derived list automatically.

## Tests

- RED recorded: `MirrorCompareTests.test_networth_loan_490_dynamic_pp_loan_sources`
  in `modules/tests/test_networth_server.py` — stale config list incl.
  PTPTN present, Mari/Trust/GXS/Malaysia-Debts rows present; asserts
  ok=True, diff=0.0, Mari in b_keys, PTPTN not in b_keys. Fails at base
  (diff -44338.05), passes after.
- Full `test_networth_server.py` suite green (other mirrors untouched).
- Post-deploy verification: browse Networth Data & checks — "Loans (Actual
  vs PP Loan)" diff ~0/ok, copies-don't-match drops by one.

Test command: `python3 -m unittest discover -s modules/tests -p test_networth_server.py`.

## Rollout

Merge → CI/CD deploy updates the hermes container's networth server →
next Networth read shows the cross-check green with no config edits.
