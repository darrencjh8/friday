QUESTIONS
q: Why does the Loans cross-check miss new loan accounts if grouping is dynamic? | a: Grouping is dynamic (default_group: Actual + offbudget + negative -> Loans), but both cross-check surfaces use fixed config lists: the pp:Loan mirror `of` list and the config `checks` entry "Loans (Actual vs PP Loan)" a-list (both verified live in networth config state 2026-12-10, neither includes the new loan account). compare/build_model sum exactly those lists, so new accounts never enter either Actual side (round-1 M1)
q: Dynamic derivation predicate? | a: Row-field predicate, no budget-name literal: source=="Actual" and currency=="SGD" and offbudget and balance<0 (round-1 M3; real rows carry source/budget/currency/offbudget/balance). This is a recorded proxy for the PP sync's JEV-decided set, NOT identical by construction (round-1 M2): divergence classes are (1) pending negative account — PP excludes until answered, proxy includes (transient false red), (2) decided not-loan with negative balance — PP excludes permanently, proxy includes (permanent false red), (3) decided loan with positive balance — PP includes, proxy excludes. Current prod set matches exactly (live diff ~0 after deploy proves current set only). Owner acceptance: proxy + documented divergence, per explicit no-per-account-fixes requirement; counted net-worth totals are unaffected either way (diagnostic check only)
q: Scope: special-case pp:Loan or generalize? | a: One shared helper `loan_mirror_sources(rows)` used by both compare_mirrors (pp:Loan mirror) and build_model's config-check computation (checks involving pp:Loan). No generic group-query mirror schema. All other mirrors/checks keep config lists.
q: Empty derived set? | a: pp:Loan row present + derived empty => ok=False check appended (b=0.0, diff=pp sgd, b_keys=[]) and mirror info ok=False — never a silent vanish (round-1 M4). Config-check side: derived empty replaces a-list with [] so the same check computes b=0/false rather than disappearing.

# Plan: dynamic pp:Loan mirror sources in Networth (#490)

## Problem

Networth Data & checks cross-check "Loans (Actual vs PP Loan)" mismatches
by the full amount of the newest loan account after #485 fixed the PP
sync: PP side is correct, Networth's Actual side aggregates fixed config
lists that predate that account. Every future loan account recreates the
mismatch until someone hand-edits two config lists. Owner requirement:
dynamic, no per-account fixes.

All fixtures/prose here use synthetic names and round amounts (round-1 H1,
#487 control): no real account name or balance token in tracked files.

## Fact-check (base b785382, corrected rounds 1-2)

- `default_group` (~477): Actual + offbudget + negative -> "Loans"
  (dynamic grouping exists; not the bug).
- Two fixed-list surfaces, both verified live in
  `/opt/data/networth/config.json` (hermes container, 2026-12-10):
  - `mirrors["pp:Loan"].of` = [SGD loan A, SGD loan B, MYR loan]
  - `checks[]` entry label "Loans (Actual vs PP Loan)", a=[SGD loan A,
    SGD loan B, SGD loan C], b=["pp:Loan"] — orientation
    matches the live five-figure diff.
- `compare_mirrors` (~1991) sums `m["of"]` verbatim; build_model config
  checks (~1827-1837) sum config a/b lists before compare_mirrors (~1840),
  deduped after (~1838-1843).
- Real rows carry `source/budget/currency/offbudget/balance` (~317-320);
  budget names are config-resident (operations.md), never literals in code.
- RED test reproduces prod mismatch shape with synthetic fixtures:
  pp:Loan -60000 vs stale-list target -29000 -> diff -31000, ok=False.

## Change

`modules/hermes/scripts/networth-server.py`:

1. Helper (near compare_mirrors):
   ```python
   def loan_mirror_sources(rows):
       return [r["key"] for r in rows
               if r.get("source") == "Actual" and r.get("currency") == "SGD"
               and r.get("offbudget") and (r.get("balance") or 0) < 0]
   ```
2. `compare_mirrors`: when `key == "pp:Loan"`, override `m["of"]` with
   `loan_mirror_sources(rows)`. If derived is empty and the pp:Loan row is
   present with nonzero sgd, append an ok=False check
   (`b=0.0, diff=r["sgd"], b_keys=[]`) and set info ok=False (M4).
3. `build_model` config-check computation: for checks whose a- or b-list
   contains "pp:Loan", replace the Actual-side list (the side that is not
   pp:Loan) with `loan_mirror_sources(rows)`. Existing dedupe then
   collapses mirror+config Loans checks when identical.
4. `apply_settings_update` mirror action: when key is "pp:Loan" and
   `"of" in payload` (any value — list, null, or note-string; the UI sends
   `of: null` when the last chip is removed), raise ValueError (sources
   are derived, #490) so a settings-UI edit fails loudly instead of being
   silently ignored or popping the mirror entry. Note/why-only payloads
   (no `of` key, as the UI note-save sends) stay allowed.

Stale config lists left in place (ignored for pp:Loan paths). No other
mirrors/checks change.

## Tests

- RED (recorded at base): `test_networth_loan_490_dynamic_pp_loan_sources`
  — synthetic round amounts, stale config list incl. an MYR loan row;
  asserts ok=True, diff=0.0, new-loan key in b_keys, MYR key absent.
  Updated fixture uses field-complete rows (source/currency/offbudget/
  balance) with synthetic budget names.
- Predicate clauses (M2): add rows — positive-balance SGD offbudget
  (excluded), negative on-budget SGD (excluded), negative MYR offbudget
  (excluded), non-Actual source with SGD/negative/offbudget fields
  (excluded) — assert none in b_keys.
- Empty-set (M4): pp:Loan row only (no qualifying Actual rows) asserts
  ok=False check appended with b_keys=[].
- build_model (M1): config check named "Loans (Actual vs PP Loan)" with
  stale a-list produces exactly one green Loans check after derivation
  (dedupe with mirror check); reversed orientation (pp:Loan in a-list)
  derives b-side identically; integrated build_model with empty derived
  set keeps one red Loans check (no silent vanish).
- Settings reject (L3, round-2 M1): apply_settings_update mirror action
  on pp:Loan raises ValueError for list-form AND null-form `of` payloads;
  note-only payload (no `of` key) succeeds.
- `python3 modules/tests/test_issue_487_pii_loan_name.py` green (H1
  control); full suite green.
- Post-deploy verification: browse Networth Data & checks — Loans
  cross-check diff ~0/ok, copies-don't-match drops by one.

Test command: `python3 -m unittest discover -s modules/tests -p 'test_*.py'`
(full modules/tests discover, as CI runs it). RED control via dev-loop
repro at base (recorded, synthetic fixture updated in the same commit as
this revision).

## Rollout

Merge → CI/CD deploy updates networth server in hermes container → next
Networth read shows one deduplicated green Loans check with no config
edits. New SGD
loan accounts participate automatically (subject to documented proxy
divergence classes in Q2).
