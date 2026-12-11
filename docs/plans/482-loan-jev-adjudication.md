QUESTIONS
q: When JEV confidently classifies a new account, include it automatically or always confirm in Dots? | a: Auto-include confident loan; persist decision; ask in Dots only when unsure (owner decision 2026-12-10)
q: Where do loan/not-loan decisions persist? | a: Portfolio-tracker local state file (data/loan-decisions.json) only. No wiki-proposal append: Hermes never reads portfolio-tracker's proposals file (verified round 1, finding M5), so the wiki handoff is the existing agent:hermes board-issue path, named in the Dots reply text. Sync never writes the wiki (owner decision 2026-12-10, mechanism revised per M5 evidence)
q: Keep hardcoded actual_account_ids from wiki JSON as seed, or drop? | a: Drop. JEV decides every SGD off-budget account; decisions persist locally so later runs do not re-ask. Old JSON with IDs still validates, IDs ignored, so deploy and wiki edit can land in either order (owner decision 2026-12-10)
q: What counts as a candidate account? | a: Primary-budget accounts from Actual /accounts with offbudget===true, not closed, currency SGD or null. All of them get classified by name; no name or ID list is hardcoded in code
q: What evidence goes to JEV? | a: Account name only, plus off-budget status and balance sign (negative/zero/positive). No amounts, no account IDs, no credentials. Balances are fetched and validated for every candidate before any classification or persistence (finding M3)
q: What happens while a decision is pending or JEV is unavailable? | a: Account excluded from the loan sum that run; sync result names pending accounts (names only) and both daily surfaces render them (finding M2), so the gap is visible, never silent. Pending offer expires after 7 days like expense-tracker learning offers and is re-sent on a later sync

# Plan: JEV loan-account adjudication for daily PP sync (#482)

## Problem

Daily PP sync (`modules/portfolio-tracker/src/tools.js` loan leg) sums Actual
account IDs hardcoded in the private wiki page
`entities/accounts/portfolio-sync-targets.md` (`loans_primary.actual_account_ids`,
validated non-empty by `src/sync-targets.js`). A new loan account (added
2026-12-09) was missing from the human loan list in
`entities/accounts/loans-debts.md`, so the summed loan balance was off by that account's balance:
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
- Reusable Dots pattern: expense-tracker `LearningNotifier` posts to the
  Hermes `learning-offer` webhook (verbatim, `deliver_only` to Dots,
  `modules/hermes/config.yaml`) using copied `webhookSignatureHeaders`
  (V1 + V2 timestamp headers, `HERMES_WEBHOOK_SECRET`); URL derived as
  `new URL("learning-offer", cfg.notifyUrl)` where `NOTIFY_URL` ends
  `/webhooks/notify` (expense `index.js:180`, `learning-notify.js:47-58`).
  Dots adapter regex (`plugins/dots/adapter.py` `_OFFER_RE`/`_OFFERS`) turns
  `Tap /remember_<id> or /forget_<id>` into an approval card; Hermes plugin
  `learning-commands` answers `/remember_`/`forget_` before the model sees it,
  calling the tracker with an HMAC derived from `TELEGRAM_BOT_TOKEN`
  (expense `config.js:89`, compose telegram env; plugin sign at
  `learning-commands/__init__.py:35-42,100`). Adapter `_on_approval` only runs
  that pre-gateway hook for `verb=="remember"` today
  (`adapter.py:2204-2212`); other verbs fall through to the model.
- Portfolio-tracker already has `HERMES_WEBHOOK_SECRET` and a signed-route
  precedent (`/process/portfolio`, `src/processing.js`). It lacks `NOTIFY_URL`,
  `JEV_API_KEY`, `TELEGRAM_BOT_TOKEN`.
- Wiki writes stay Hermes-only (mount is read-only in portfolio-tracker).
  Portfolio-tracker's `data/wiki-proposals.jsonl` is never read by Hermes
  (only expense-tracker's is mounted/digested/synced — compose:186 vs :358,
  seed digest, hermes-sync), so no proposal append is built (finding M5/P2).
- Actual `/accounts` carries no balance (`actual-api/server.js:528-534`);
  balance is the separate per-account endpoint (`:652`, used today at
  `tools.js:1283-1292`).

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
     evidence >= 0.8. Returns `{loan: bool|null, suggestion: "loan"|"not loan"|
     "unsure", winner, confidence, evidence, reason}`; `loan:null` = unsure
     (any gate fails, no answer, JEV disabled/unreachable).
   - `LoanAccountStore(path)`: constructor takes the file path (default
     `data/loan-decisions.json` from config; no env knob — finding P1; tests
     pass a tmp path). File shape
     `{version:1, decisions:{<id>:{name, loan, source: jev|user, confidence,
     decidedAt}}, pending:{<OFFERID>:{accountId, name, suggestion, createdAt}}}`.
     Every operation re-reads the file from disk (expense `PendingLearning`
     pattern, finding M6); save = temp+rename in same directory. Missing file
     = empty store. Corrupt/unreadable-but-present file = throw; the loan leg
     fails closed with its safe error and the file is never overwritten.
     One shared instance is created in `index.js` and injected into the
     `ToolRegistry` and the answer route, so sync and answer cannot diverge.
     Concurrent sync + answer writes are last-write-wins on whole file;
     a lost pending offer is re-minted next sync (visible, not silent).
     `decide()` records a user answer and removes that account's pending
     offer. `offerFor(accountId, name, suggestion)` returns `{offer, created}`:
     reuses a live (<7d) pending offer only when accountId *and* name both
     match (rename mints fresh, replacing the account's old offer), else
     mints. Pending record carries `sent:false`; a successful send flips it
     true via `markSent(offerId)`, a failed send leaves it false so the next
     sync resends the *same* offer instead of minting a duplicate card
     (round-2 L1). Offer id = 8 chars `[a-z0-9]` from crypto random (lowercase in message
     text; stored and HMACed uppercased, matching expense-tracker
     `ID_RE = ^[A-Z0-9]{1,16}$` — finding M4).
   - `signLoanAnswer(action, id, token)` / `verifyLoanAnswer(...)`: HMAC keyed
     by HMAC(token, "loan-command"), message `<action>:<ID-UPPERCASE>` — same
     shape as expense-tracker `learning-notify.js` but a distinct domain
     string so the two protocols cannot cross. Token = `TELEGRAM_BOT_TOKEN`
     (finding H1); unset token fails closed (403, no verify possible).
   - `sendLoanOffer({url, secret, offer})`: posts
     `Is "<name>" a loan account? (Jev: <suggestion>) Tap /loan_<id> or
     /notloan_<id>. Nothing is counted until you choose.` to the
     `learning-offer` webhook: URL = `new URL("learning-offer", notifyUrl)`,
     headers = copied `webhookSignatureHeaders(body, secret)` (V1+V2+
     timestamp, finding M1). Failures logged, never thrown.
2. `tools.js` loan leg: drop `spec.actual_account_ids` loop. Order matters
   (finding M3): fetch `/accounts`; candidates = offbudget && !closed &&
   currency SGD/null; fetch+validate every candidate balance first (safe
   integer cents, same checks as today) and reuse for the sum — any failure
   takes the existing safe loan-leg error path before any classification,
   persistence, or offer send, leaving the store untouched. Then per
   candidate: sign = balance<0 / ==0 / >0 as JEV evidence; decided (same
   id+name) → include iff loan; undecided → JEV classify; confident →
   persist `source: jev`, include iff loan; unsure → `offerFor`, send Dots
   offer iff `created || !offer.sent`, `markSent` on success, exclude this
   run, collect name into `target.pending_accounts`.
   Sum balances of included accounts exactly as today (safe-integer checks
   retained). Result keeps the no-identifiers rule: pending account *names*
   only (owner's own names in owner's own sync report).
3. `sync-targets.js`: delete the `actual_account_ids` validation and copy
   entirely (round-2 L2). The key becomes just another ignored extra field:
   old wiki JSON (with IDs, any shape) and new JSON (without) both validate.
   Loans target metric/budget unchanged.
4. `config.js`: `jevApiKey` (env `JEV_API_KEY`, optional), `notifyUrl` (env
   `NOTIFY_URL`, optional), `telegramBotToken` (env `TELEGRAM_BOT_TOKEN`,
   optional — unset disables `/loan/answer` with 403, finding H1),
   `loanDecisionsPath` (default `data/loan-decisions.json`, no env — P1).
   No new required vars: without JEV key every undecided account goes to
   Dots; without NOTIFY_URL offers cannot send and accounts stay pending
   (visible via finding M2 surfaces).
5. `index.js`: create the one shared `LoanAccountStore`, inject into
   registry (`new ToolRegistry(..., {loanStore})` or setter mirroring
   `setLearningNotifier`), and mount `POST /loan/answer` (not a tool route,
   like `/process/portfolio` and expense `/learning/answer`): body exactly
   `{id, action}` with header `X-Loan-Signature` (finding M4); verify HMAC +
   action in {loan, notloan} + id shape `^[A-Z0-9]{1,16}$`; bad/unset-token
   signature → 403; unknown/expired offer → 404
   `{ok:false, reason:"expired"}`; else persist decision `source: user`,
   return `{ok:true, result: "loan"|"not-loan", name}`. A shared
   JS/Python signature vector pins both sides (H1/M4).
6. `modules/hermes/plugins/dots/adapter.py`: extend `_OFFER_RE` with the
   `loan`/`notloan` verb pair, add `_OFFERS["loan"]` card ("Is this a loan
   account?", Approve=Loan, Refuse=Not a loan, sends `/loan_<id>` /
   `/notloan_<id>`), and extend the `_on_approval` pre-gateway-hook gate
   from `verb=="remember"` to also fire for `loan` so a busy-session tap is
   answered by the plugin, never steered to the model (finding H2).
7. `modules/hermes/plugins/learning-commands/__init__.py`: extend the command
   regex with `loan|notloan`; those actions call `LOAN_ANSWER_URL`
   (default `http://portfolio-tracker:8081/loan/answer`) with body
   `{id, action}` and header `X-Loan-Signature` signed with the
   `loan-command` derived key; reply text names the account, states
   counted/not-counted from next sync, and says the wiki needs an
   agent:hermes board issue (same stance as learning replies, finding M5).
   Learning actions unchanged.
8. `modules/docker-compose.yml`: portfolio-tracker env += `JEV_API_KEY`,
   `NOTIFY_URL`, `TELEGRAM_BOT_TOKEN=${TELEGRAM_BOT_TOKEN:-}` (matching
   expense-tracker's lines; findings H1/M1).

## Surfaces for pending accounts (finding M2)

- `portfolio-sync.sh` summary: append pending account names to the loan
  target line (e.g. `Loan balance ... pending: a new account`) in the heredoc
  `PARSE_PROG` (lines 35-51).
- `mcp-server.js` `formatSyncResult`: pending lines go into the `pre` /
  legErrs path that survives the `analysis.message_body` early return
  (`mcp-server.js:174-178`) — *not* the `lines` array at `:42-46`, which the
  normal path discards (round-2 M1, the #627 silent-drop class).
Tests: MCP fixture *includes* `analysis.message_body`, asserts pending name
present and body intact; shell test extracts `PARSE_PROG` from
`portfolio-sync.sh`, executes it on fixture JSON with `pending_accounts`,
asserts the pending name is printed.

## Tests (RED first, named test: `loan-jev-482`)

New `modules/portfolio-tracker/tests/loan-jev-482.test.js` with stubbed JEV
fetch and stubbed Actual fetch, covering:
- confident JEV loan ("New Loan") → included in sum, decision persisted,
  second run makes no JEV call;
- confident JEV not-loan ("GXS Invest", positive) → excluded, persisted;
- unsure (low confidence) → excluded, pending offer sent (URL derived via
  `new URL("learning-offer", NOTIFY_URL)`, V1+V2 headers asserted, text has
  `/loan_<8 lowercase>` + `/notloan_<same>`), sync result lists the name as
  pending;
- JEV unavailable/no key → pending path, no throw;
- renamed account (same id, new name) → re-classified;
- duplicate/unsure account reuses existing pending offer (no second send);
  failed first send (`sent:false`) → next sync resends same offer id, and a
  user answer removes the pending offer so a later tap gets expired (L1);
- balance fetch failure → loan leg safe error, store file byte-identical
  (untouched), no JEV call made (M3);
- corrupt decisions file → loan leg fails closed, file untouched (M6);
- `POST /loan/answer` happy path persists user decision (shared signature
  vector with the Python plugin); bad signature → 403; unset token → 403;
  expired → 404;
- `loadSyncTargets` accepts JSON with, without, and with malformed
  `actual_account_ids` (key ignored entirely, L2);
- `formatSyncResult` renders pending names with `analysis.message_body`
  present (name in output, body intact — M1); shell `PARSE_PROG` executed
  on fixture JSON prints pending names (M1).

Existing `loan-sync-147.test.js` / `loan-loader.test.mjs` /
`loan-repro-147.test.js` updated to the new contract (no hardcoded IDs):
stubbed accounts list (with names) drives classification via stubbed JEV or
pre-seeded decisions file; destination-conflict and invalid-mapping cases
stay; the "empty loan source list" / "duplicate loan source ids" /
non-string-id invalid-mapping cases are removed (IDs no longer read) and
replaced by the back-compat acceptance cases above.
Hermes-side: extend `tests/test_dots_offer_card.py` (loan card regex +
busy-tap hook gate mirroring the remember case — finding H2) and
`tests/test_learning_commands_plugin.py` (loan/notloan dispatch, envelope,
signature vector — findings H1/M4) in `modules/hermes/tests/`, run per
`test.yml` unittest/docker runner convention.
CI gating (finding L1): add `tests/loan-jev-482.test.js` to the gating run
line in `.github/workflows/test.yml` and to `RENDERER_TESTS` in
`tests/ci-gating.test.js`.

Test command: portfolio-tracker `npx vitest run tests/loan-jev-482.test.js
tests/loan-sync-147.test.js tests/loan-repro-147.test.js` plus hermes
unittest files above. RED control: `loan-jev-482` fails at base
(module missing / hardcoded sum), passes at HEAD.

## Rollout / compatibility

- Deploy order safe both ways: code ignores wiki IDs if present; wiki JSON can
  drop `actual_account_ids` before or after deploy.
- First sync after deploy: JEV classifies all current off-budget SGD accounts
  (the current loan accounts obvious; investments
  not-loan). Anything unsure lands in Dots same day and is excluded until
  tapped — visible via `pending_accounts` in the sync result and both daily
  surfaces, never silent.
  ponytail: name+sign only as evidence; if a name like "Malaysia Debts" is
  judged unsure, criteria text covers mirror-debt accounts explicitly.
- Wiki page edits (loans-debts table row for the new loan account, JSON cleanup) are
  Hermes writes via its API with owner approval, out of this PR. Local-state
  decisions are the machine truth for the sum; the board-issue handoff (named
  in the plugin reply) is how Hermes learns of a new loan (finding M5).
- No change to emergency/warchest legs, PP destination validation, or the
  no-agent cron (`finance-portfolio-sync` stays `no_agent: true`; JEV calls
  are inside the tracker REST call, zero tokens).

## Out of scope

- Mounting portfolio-tracker's proposals file into Hermes (M5 alternative
  rejected: board-issue handoff already exists and is named in replies).
- Renaming/reclassifying already-decided accounts on balance-sign change
  (name change only).
- Secondary-budget (MYR) loans: PTPTN stays out of the SGD loan sum as today.
- Networth app loan classification (`modules/` networth loans are manual).
