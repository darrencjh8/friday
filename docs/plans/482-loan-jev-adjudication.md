QUESTIONS
q: When JEV confidently classifies a new account, include it automatically or always confirm in Dots? | a: Auto-include confident loan; persist decision; ask in Dots only when unsure (owner decision 2026-12-10)
q: Where do loan/not-loan decisions persist? | a: Portfolio-tracker local state file (data/loan-decisions.json) plus one wiki-proposals.jsonl line per decision for Hermes to fold into the wiki later; sync never writes the wiki (owner decision 2026-12-10)
q: Keep hardcoded actual_account_ids from wiki JSON as seed, or drop? | a: Drop. JEV decides every SGD off-budget account; decisions persist locally so later runs do not re-ask. Old JSON with IDs still validates, IDs ignored, so deploy and wiki edit can land in either order (owner decision 2026-12-10)
q: What counts as a candidate account? | a: Primary-budget accounts from Actual /accounts with offbudget===true, not closed, currency SGD or null. All of them get classified by name; no name or ID list is hardcoded in code
q: What evidence goes to JEV? | a: Account name only, plus off-budget status and balance sign (negative/zero/positive). No amounts, no account IDs, no credentials
q: What happens while a decision is pending or JEV is unavailable? | a: Account excluded from the loan sum that run; sync result names pending accounts (names only) so the gap is visible, never silent. Pending offer expires after 7 days like expense-tracker learning offers and is re-sent on a later sync

# Plan: JEV loan-account adjudication for daily PP sync (#482)

## Problem

Daily PP sync (`modules/portfolio-tracker/src/tools.js` loan leg) sums Actual
account IDs hardcoded in the private wiki page
`entities/accounts/portfolio-sync-targets.md` (`loans_primary.actual_account_ids`,
validated non-empty by `src/sync-targets.js`). Mari Loan (-S$44,400, added
2026-12-09) was missing from the human loan list in
`entities/accounts/loans-debts.md`, so the PP Loan balance inflated by ~S$40k:
the debt exists in Actual but never entered the sum. Every future loan account
has the same failure mode until a human edits the wiki JSON.

## Fact-check (base 641bda5)

- `sync-targets.js` loads the wiki JSON at runtime (read-only mount); PR #476
  already relaxed the count from exactly 3 to any positive.
- Loan leg (`tools.js:1217-1320`): validates each configured ID is off-budget,
  open, SGD, then sums `/accounts/balance/<id>`. Identifiers never appear in
  results or errors.
- Reusable JEV pattern: `modules/expense-tracker/src/jev.js` `ask`/`pick`
  (choice + noul evidence, confidence/margin/evidence gates, thresholds
  0.65/0.85 confidence, 0.3 margin, 0.8 evidence). Portfolio-tracker has no JEV
  client and no `JEV_API_KEY` env today.
- Reusable Dots pattern: expense-tracker `LearningNotifier` posts a signed
  message to the Hermes `learning-offer` webhook (verbatim, `deliver_only` to
  Dots, `modules/hermes/config.yaml`); Dots adapter regex
  (`plugins/dots/adapter.py` `_OFFER_RE`/`_OFFERS`) turns
  `Tap /remember_<id> or /forget_<id>` into an approval card; Hermes plugin
  `learning-commands` answers `/remember_`/`forget_` before the model sees it,
  calling the tracker with an HMAC derived from the Telegram bot token.
- Portfolio-tracker already has `HERMES_WEBHOOK_SECRET` and a signed-route
  precedent (`/process/portfolio`, `src/processing.js`). It lacks `NOTIFY_URL`.
- Wiki writes stay Hermes-only (mount is read-only in portfolio-tracker;
  `wiki-proposals.jsonl` precedent in `config.js`/`tools.js`).

## Change

1. `modules/portfolio-tracker/src/loan-accounts.js` (new, the only new
   production file):
   - `classifyLoanAccount({name, negative}, {apiKey, fetchImpl})`: minimal JEV
     client copied from the expense-tracker shape. One `choice` question over
     `LOAN` / `NOT A LOAN` / `NONE OF THESE` with per-option criteria (loan =
     money owed incl. debt and mirror-debt accounts; not a loan = asset,
     investment, cash, card-spend tracker), then a `noul` evidence check on
     the winner. Confident bar mirrors the expense-tracker category bar
     (auto-booked, no offer): confidence >= 0.85, margin >= 0.3,
     evidence >= 0.8. Returns `{loan: bool|null, confidence, evidence, reason}`;
     null = unsure (any gate fails, no answer, JEV disabled/unreachable).
   - `LoanAccountStore` over `data/loan-decisions.json`
     `{version:1, decisions:{<id>:{name, loan, source: jev|user, confidence,
     decidedAt}}, pending:{<offerId>:{accountId, name, suggestion, createdAt}}}`:
     load/save (atomic-ish write via temp+rename), `decide()` records a user
     answer and appends one wiki-proposal line, `offerFor()` mints/reuses a
     pending offer (7-day expiry; expired offer for same account re-mints).
   - `signLoanAnswer(action, id, token)` / `verifyLoanAnswer(...)`: HMAC keyed
     by HMAC(token, "loan-command"), message `<action>:<ID>` — same shape as
     expense-tracker `learning-notify.js` but a distinct domain string so the
     two protocols cannot cross.
   - `sendLoanOffer({url, secret, offer})`: posts
     `Is "<name>" a loan account? (Jev: <suggestion>) Tap /loan_<id> or
     /notloan_<id>. Nothing is counted until you choose.` to the
     `learning-offer` webhook URL, signed `X-Webhook-Signature` like
     `LearningNotifier`. Failures logged, never thrown.
2. `tools.js` loan leg: drop `spec.actual_account_ids` loop. Fetch `/accounts`;
   candidates = offbudget && !closed && currency SGD/null. For each:
   decided (same id+name) → include iff loan; undecided → JEV classify;
   confident → persist `source: jev` (+ wiki proposal), include iff loan;
   unsure → create/reuse pending offer, send Dots offer, exclude this run,
   collect name into `target.pending_accounts`. Sum balances of included
   accounts exactly as today. Result keeps the no-identifiers rule: pending
   account *names* only (owner's own names in owner's own sync report).
3. `sync-targets.js`: `actual_account_ids` no longer required; if present it
   must still be a valid string array (back-compat), but is not copied to the
   target. Loans target metric/budget unchanged.
4. `config.js`: `jevApiKey` (env `JEV_API_KEY`, optional), `notifyUrl` (env
   `NOTIFY_URL`, optional), `loanDecisionsPath` (env
   `LOAN_DECISIONS_PATH`, default `data/loan-decisions.json`). No new required
   vars: without JEV key every undecided account goes to Dots; without
   NOTIFY_URL offers cannot send and accounts stay pending (visible).
5. `index.js`: mount `POST /loan/answer` (not a tool route, like
   `/process/portfolio`): verify HMAC + action in {loan, notloan} + offer id
   shape; unknown/expired offer → 404 `{ok:false, reason:"expired"}`; else
   persist decision `source: user`, return `{ok:true, result, name}`.
6. `modules/hermes/plugins/dots/adapter.py`: extend `_OFFER_RE` with the
   `loan`/`notloan` verb pair and add `_OFFERS["loan"]` card
   ("Is this a loan account?", Approve=Loan, Refuse=Not a loan,
   sends `/loan_<id>` / `/notloan_<id>`).
7. `modules/hermes/plugins/learning-commands/__init__.py`: extend the command
   regex with `loan|notloan`; those actions call
   `LOAN_ANSWER_URL` (default `http://portfolio-tracker:8081/loan/answer`)
   signed with the `loan-command` derived key; reply text names the account
   and says the wiki needs a board issue (same stance as learning replies).
   Learning actions unchanged.
8. `modules/docker-compose.yml`: portfolio-tracker env += `JEV_API_KEY`,
   `NOTIFY_URL` (matching expense-tracker's lines).

## Tests (RED first, named test: `loan-jev-482`)

New `modules/portfolio-tracker/tests/loan-jev-482.test.js` with stubbed JEV
fetch and stubbed Actual fetch, covering:
- confident JEV loan ("Mari Loan") → included in sum, decision persisted,
  second run makes no JEV call;
- confident JEV not-loan ("GXS Invest", positive) → excluded, persisted;
- unsure (low confidence) → excluded, pending offer sent with
  `/loan_` + `/notloan_` commands, sync result lists the name as pending;
- JEV unavailable/no key → pending path, no throw;
- renamed account (same id, new name) → re-classified;
- duplicate/unsure account reuses existing pending offer (no second send);
- `POST /loan/answer` happy path persists user decision; bad signature → 403;
  expired → 404;
- `loadSyncTargets` accepts JSON with and without `actual_account_ids`;
  rejects non-array ids.

Existing `loan-sync-147.test.js` / `loan-loader.test.mjs` /
`loan-repro-147.test.js` updated to the new contract (no hardcoded IDs):
stubbed accounts list drives classification instead of configured IDs;
destination-conflict and invalid-mapping cases stay.
Hermes-side: extend `tests/test_dots_offer_card.py` (loan card regex) and
`tests/test_learning_commands_plugin.py` (loan/notloan dispatch + signature)
in `modules/hermes/tests/`.

Test command: portfolio-tracker `npx vitest run tests/loan-jev-482.test.js`
plus the loan test files; hermes `python3 -m pytest
modules/hermes/tests/test_dots_offer_card.py
modules/hermes/tests/test_learning_commands_plugin.py` (exact runner per repo
convention at implementation time). RED control: `loan-jev-482` fails at base
(module missing / hardcoded sum), passes at HEAD.

## Rollout / compatibility

- Deploy order safe both ways: code ignores wiki IDs if present; wiki JSON can
  drop `actual_account_ids` before or after deploy.
- First sync after deploy: JEV classifies all current off-budget SGD accounts
  (Trust Loan, GXS Flexi Loan, Mari Loan, Malaysia Debts obvious; investments
  not-loan). Anything unsure lands in Dots same day and is excluded until
  tapped — visible via `pending_accounts` in the sync result, never silent.
  ponytail: name+sign only as evidence; if a name like "Malaysia Debts" is
  judged unsure, criteria text covers mirror-debt accounts explicitly.
- Wiki page edits (loans-debts table row for Mari Loan, JSON cleanup) are
  Hermes writes via its API with owner approval, out of this PR; code-side
  wiki-proposal lines are the handoff.
- No change to emergency/warchest legs, PP destination validation, or the
  no-agent cron (`finance-portfolio-sync` stays `no_agent: true`; JEV calls
  are inside the tracker REST call, zero tokens).

## Out of scope

- Renaming/reclassifying already-decided accounts on balance-sign change
  (name change only).
- Secondary-budget (MYR) loans: PTPTN stays out of the SGD loan sum as today.
- Networth app loan classification (`modules/` networth loans are manual).
