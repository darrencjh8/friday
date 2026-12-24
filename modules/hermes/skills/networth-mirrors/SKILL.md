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
than the tolerance defined in the wiki page
`entities/accounts/networth-mirrors.md` (**Mirror tolerance**) — read
that page before judging a gap. A mirror out of tolerance with nothing
missing whose gap is expected FX or market movement is not a mismatch —
the app marks it `expected` ("market" for PP-portfolio price movement,
"fx" for a cross-currency copy beyond its allowance; all-`drift` mirrors
also carry expected "market"), the dashboard shows a soft note, and the
monthly review proposes the re-sync or revalue. Do not ask for evidence
for an expected gap mid-month; judge it at the monthly review.

**Which copy counts:** the one in the money's own currency, in the app made for
that kind of account: PP for anything with holdings and prices, the Actual
budget in that currency for balances (cash, loans, pension balances).

## Rules

- **Never guess.** Do not decide which side is right, what caused a gap, or
  what an entry should be from the numbers alone. Neither copy is trusted
  until the owner's statement, app screenshot or own words confirm the real
  figure. A gap you cannot tie to evidence stays open.
- **Ask for the evidence.** For each mismatch, ask the owner for what settles
  it (see "What to ask for"). Ask for everything in one message, one line per
  account, so the owner can reply in one go.
- **Learn through the wiki.** Read the wiki before asking, so you do not ask
  for something already recorded; propose what you learn through the board
  after the owner answers (see "The wiki").
- **Propose, then apply source fixes after approval.** Once the evidence is in,
  show every fix in one table and change nothing until the owner approves in
  the conversation. "Go" or "all" approves the whole table; otherwise do only
  the rows they name. Wiki changes still require the board route below.

## Reading the data

The user's message lists each mismatch with account keys, balances in native
currency, last reconciled date, last transaction and price date. Read the live
figures too; they may have changed since the message was copied:

| Need | Call (from the hermes container) |
|---|---|
| Every account, mirror and check | `curl -s http://127.0.0.1:8301/api/networth` |
| Same, re-read from the sources | `curl -s 'http://127.0.0.1:8301/api/networth?refresh=1'` |
| One account's history and transactions | `curl -s 'http://127.0.0.1:8301/api/account?key=<url-encoded key>'` |

In `rows`, an uncounted mirror has `mirror`: `of` (keys it copies), `why`,
`currency`, `value` (mirror), `target` (sum of what it copies), `diff`
(value − target), `ok`, `drift` (true only when every copied account is a
PP portfolio), and `expected` ("market" when the gap is price movement,
"fx" when it is exchange-rate movement beyond the allowance, otherwise
absent/null — expected gaps are not mismatches). A counted account lists its copies in
`mirrored_by`. `checks` holds the owner's own cross-checks plus one
"Mirror: …" check per mirror. Keys look like `actual:<budget>:<account>`,
`pp:<account>` (a PP deposit account) and `pp-portfolio:<portfolio>`.

Actual is at `http://actual-api:3000` (amounts are integer **cents**,
`budget_id` is the budget name, URL-encoded): `GET /accounts`, `/payees`,
`/transactions?budget_id=…&since_date=…`, `POST /transactions`,
`POST /transactions/<id>/clear`. PP tools are on the portfolio-tracker
(`pp-status`, `pp-portfolio`, `pp-accounts`, `pp-update-balance`,
`pp-insert-transaction`, `ibkr-import-xml`, `pp-push`, `pp-sync-all`).

## Bill-plan sanity (monthly review run)

Scoped to the monthly review run; the reactive "Ask Friday to fix" flow is
unchanged.

- Read `plan.duplicates` and `plan.bills` from the same
  `GET /api/networth?refresh=1` response as the mirror check. Each duplicates
  entry names two bills (`a`/`b`) and reasons (`"same due date"`,
  `"same amount"`, `"amounts about 3x/4x/12x apart"`); join each name to the
  wiki-sourced entry in `plan.bills` (`source == "wiki"`) for amount,
  currency, due date and cadence — names match exactly (both are the parser's
  stripped names; card and config bills in `plan.bills` carry no `source` and
  must not be joined).
- Read `entities/accounts/recurring-payments.md` first, including its
  `## Confirmed separate` list: a pair listed there is settled, never re-ask.
  A pair that is the subject of a known open issue is already being handled;
  its one line appears only when a message is being sent for another reason,
  and it does not block [SILENT].
- Also flag a wiki-sourced bill in `plan.bills` with `amount` null and
  `amount_native` null: read its wiki row — amount cell says "variable" →
  expected, skip; otherwise it has no amount and no variable marking, flag
  it. (`amount` null with `amount_native` present means no exchange rate —
  unverified, never a missing amount.)
- A `"amounts about 3x apart"` reason may be a currency mix-up (a MYR figure
  read as SGD — the app keys currency off the RM prefix only, so an untagged
  MYR figure parses as SGD at face value). Judge nothing from the multiple
  alone; ask the owner to confirm the currency of each row from its source.
- Ask once, in the run's single message, one line per pair with the evidence,
  and one grouped question covering all pairs (for each pair: which row is
  the real bill, or are they separate?). A missing-amount finding is one line
  naming the bill and its null amount, with the grouped question gaining a
  per-bill clause (for each amount-less bill, what is the amount, or is it
  variable?). Never edit a bill, never remove a row, never infer which row
  is right from the figures alone.
- When the owner confirms a pair is separate in the session, raise an
  `agent:hermes` board issue for the `## Confirmed separate` list after
  approval, never in the run; include the source, what was checked live, and
  when. Proposed format (bullets, never a table — table rows are parsed as
  bills; Plan names, parser-stripped, as shown in `plan.duplicates`):
  `- <bill A> / <bill B> — confirmed separate <date>: <one line why>`

## The wiki

Use the `llm-wiki` skill and follow its workflow and the wiki's `SCHEMA.md`.
The account pages live under `entities/accounts/` (start from its
`index.md`; investments, loans and portfolio sync targets have their own
pages). Propose what this skill learns for `entities/accounts/networth-mirrors.md`,
linked from the accounts hub. Do not write to the wiki from chat, including `raw/`,
except when the owner's own message in the Dots owner chat asks for it (rule in SOUL.md);
otherwise raise a `darrencjh8/friday-os` issue labelled `agent:hermes` and `status:ready`.

**Before asking**, read that page and the related account pages for each
mismatched account: how the owner keeps it, which statement is the real
source, past causes of gaps, and decisions already made. Only ask for what
the wiki does not settle, and say what you already know ("Last time the
gap was unrecorded dividends; is that the case again?").

**After the owner answers**, raise the board request per account with the
source, what was checked live, and when. Mark facts given only in chat as
such, cite an existing statement or screenshot without copying private values
into the issue, and propose:

- which document or app holds the real figure, and how often it changes;
- the confirmed figure and its date;
- the cause of the gap, as the owner confirmed it;
- how it was fixed, or that the owner chose to leave it;
- any standing rule the owner gives ("revalue this one only at year end").

Never record a guess as a fact. Name secrets and logins, never their values.

## What to ask for

Ask per mismatch, naming the account, both figures and their dates:

| Kind of account | Ask for |
|---|---|
| Brokerage or investment holdings (non-expected mismatch only) | the current holdings or balance from the broker app or the latest statement, and any trades, deposits, withdrawals or dividends since the older of the two dates |
| Pension or government fund balance | the latest statement or app balance, with its date |
| Loan | the current outstanding balance from the lender's app or statement |
| Copy in another currency | whether the gap is only the exchange rate; if yes, which rate and date to use |
| Mapping looks wrong (`missing` not empty, or the figures look unrelated) | which account this copy really mirrors |

Also ask whether the owner wants the copy kept in step at all. Some copies
are kept only to track money moved in, and the owner may prefer to leave
them.

## Fixing, once the evidence is in

Match each fix to what the evidence shows; if the evidence does not settle
it, ask again rather than choosing.

- **Actual copy behind the confirmed figure:** one revaluation entry in Actual
  (below).
- **PP behind the confirmed figure:** add what is missing in PP from the
  owner's documents (trades with `pp-insert-transaction`, IBKR with
  `ibkr-import-xml`, a deposit account with `pp-update-balance`), then
  `pp-push`. Never move Actual to match a PP figure the owner has not
  confirmed.
- **Exchange-rate gap on an SGD copy of ringgit money:** the scheduled
  monthly SGD→MYR job revalues those at month end (it uses the
  `sgd-myr-monthly` skill installed on Hermes, not one in this repo); leave
  it to that run unless the owner asks for it now.
- **Wrong mapping:** the owner fixes it in the app (Account settings →
  Mirror of). Do not change which account counts or a mirror's mapping
  yourself.

### Revaluation entry in Actual

For an off-budget Actual mirror (no category):

- `account`: the mirror's Actual account id (from `/accounts`)
- `date`: the date of the confirmed figure; `amount`: (confirmed − current
  balance on that date) in that account's currency, cents
- `payee`: the payee named **Capital Gain** for a rise or **Capital loss** for
  a fall in that budget (id from `/payees`; if it does not exist, ask)
- `notes`: `Reconciliation balance adjustment`
- then `POST /transactions/<id>/clear`

An on-budget mirror needs a category: ask the owner which one.

## The proposal

One table, one row per mismatch:

| Account (mirror) | Copies | Confirmed figure (source, date) | Cause (as confirmed) | Fix |
|---|---|---|---|---|

Rows still waiting for evidence say so and have no fix. Then wait.

## After writing

Re-read `api/networth?refresh=1` and report what was booked (account, date,
amount), which mismatches are cleared, and which remain and what is still
needed. Then follow the same wiki rule as above for the page and log.
