---
name: networth-mirrors
description: Fix mismatches between copies of the same money in the net worth app (an uncounted "mirror" account in Actual Budget or Portfolio Performance that disagrees with the counted account it copies). Use when the user sends the app's "Ask Friday to fix" message, or asks why a mirror, cross-check or "differs by" flag in the net worth app is off.
---

# Net worth mirrors

Some money is recorded in more than one place: an investment account in
Portfolio Performance (PP) and again as an off-budget account in Actual, or a
ringgit balance in the MYR budget and again in SGD in the SGD budget. The net
worth app counts **one** copy and marks the others as mirrors that are not
counted. It flags a mirror whose balance differs from what it copies by more
than max(S$50, 1%).

**Which copy counts:** the one in the money's own currency, in the app made for
that kind of account: PP for anything with holdings and prices, the Actual
budget in that currency for balances (cash, loans, pension balances). The
counted copy is the source of truth unless it is clearly out of date.

**Propose first, write after approval.** Show every fix in one table and write
nothing until the owner approves in the conversation. "Go" or "all" approves
the whole table; otherwise do only the rows they name.

## Reading the data

The user's message lists each mismatch with account keys, balances in native
currency, last reconciled date, last transaction and price date. Read the live
figures yourself too; they may have changed since the message was copied:

| Need | Call (from the hermes container) |
|---|---|
| Every account, mirror and check | `curl -s http://127.0.0.1:8301/api/networth` |
| Same, re-read from the sources | `curl -s 'http://127.0.0.1:8301/api/networth?refresh=1'` |
| One account's history and transactions | `curl -s 'http://127.0.0.1:8301/api/account?key=<url-encoded key>'` |

In `rows`, an uncounted mirror has `mirror`: `of` (keys it copies), `why`,
`currency`, `value` (mirror), `target` (sum of what it copies), `diff`
(value − target) and `ok`. A counted account lists its copies in
`mirrored_by`. `checks` holds the owner's own cross-checks plus one
"Mirror: …" check per mirror. Keys look like `actual:<budget>:<account>`,
`pp:<account>` (a PP deposit account) and `pp-portfolio:<portfolio>`.

Actual is at `http://actual-api:3000` (amounts are integer **cents**,
`budget_id` is the budget name, URL-encoded): `GET /accounts`, `/payees`,
`/transactions?budget_id=…&since_date=…`, `POST /transactions`,
`POST /transactions/<id>/clear`. PP tools are on the portfolio-tracker
(`pp-status`, `pp-portfolio`, `pp-accounts`, `pp-update-balance`,
`pp-insert-transaction`, `ibkr-import-xml`, `pp-push`, `pp-sync-all`).

## Finding the cause

Work out which side is behind before proposing anything. Compare dates first:
the mirror's `reconciled` / `last_activity` against the counted copy's
`price_date` / `last_activity`.

1. **Actual copy of a PP investment is behind** (most common). The Actual
   account records money moved in and out, plus a revaluation entry now and
   then; it was last revalued on its `reconciled` date while PP has prices up
   to today. Fix: one revaluation entry in Actual that brings it to the PP
   value (below).
2. **PP is behind.** The Actual copy has deposits, withdrawals or trades after
   PP's `last_activity`, or PP prices are old. Do not move Actual down to a
   stale PP figure. Fix PP: ask for the trade confirmation or statement, or
   for IBKR run `ibkr-import-xml`; for a PP deposit account use
   `pp-update-balance`, then `pp-push`. Then compare again.
3. **Exchange-rate gap.** An SGD copy of ringgit money (or the reverse) drifts
   as the rate moves. The monthly SGD→MYR skill (`sgd-myr-monthly`) revalues
   the SGD copies of MYR money at month end; leave those to it unless the
   owner asks for it now. Other currency copies: revalue at today's rate from
   the app's `fx`.
4. **The mirror is mapped wrongly** (`missing` is not empty, or the gap is
   large with no explaining transactions). Say so and ask the owner which
   account it copies; they fix it in the app (Account settings → Mirror of).
5. **Gap you cannot explain.** Show both sides' recent transactions and ask.
   Never invent an entry to make numbers meet.

## Writing a revaluation entry in Actual

For an off-budget Actual mirror (no category):

- `account`: the mirror's Actual account id (from `/accounts`)
- `date`: today; `amount`: (target − value) in that account's currency, cents
- `payee`: the payee named **Capital Gain** for a rise or **Capital loss** for
  a fall in that budget (id from `/payees`; if it does not exist, ask)
- `notes`: `Reconciliation balance adjustment`
- then `POST /transactions/<id>/clear`

An on-budget mirror needs a category: ask the owner which one rather than
guessing.

## The proposal

One table, one row per mismatch:

| Account (mirror) | Copies | Gap | Cause | Fix |
|---|---|---|---|---|

Under it, list anything you need from the owner (statements, confirmations,
which account a mirror copies). Then wait.

## After writing

Re-read `api/networth?refresh=1` and report: what was booked (account, date,
amount), which mismatches are cleared, and which remain and why. Do not
change which account is counted or a mirror's mapping yourself; those are the
owner's settings in the app.
