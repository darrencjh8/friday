QUESTIONS
q: Does PP accept a non-zero DELIVERY_INBOUND through save/reload? | assumption: yes — same constructor/setters as the zero-cost branch #111 proved; the spike proves it in both save formats before implementation lands; if it fails the plan is revised, not the spike worked around.
q: Is DELIVERY_INBOUND a purchase for PP cost purposes? | assumption: yes — PortfolioTransaction.Type.isPurchase() includes it (spike prints it); querySecurity is aligned to match PP instead of diverging.
q: Can a transaction be removed from a Portfolio? | a: no — Portfolio exposes addTransaction only, no remove (verified via javap on the vendored 0.84.1 jar), so reversal is a DELIVERY_OUTBOUND, never a delete.
q: Can an existing delivery be mutated in place? | a: yes — Transaction (parent class) exposes setShares/setMonetaryAmount/setNote/setDateTime (verified via javap); the spike proves the mutation survives save/reload.
q: Where does the provisional/estimated marker live? | a: in the note only, prefix "[ESTIMATED] "; no new PP field, no file-schema change; dumpTransactions already exposes notes + uuid, so Hermes can find provisional entries.
q: What base does this build on, given #111's push is blocked? | a: branch from fix/111-inbound-delivery head ec39839, stacked; merges only after #111 merges (rebase then). See Dependency.
q: Does a correction need portfolio selection? | a: no — update/reverse find the transaction by UUID across portfolios; no portfolio_id is needed or accepted.
q: Does the JS dedup journal need maintenance on correction? | a: yes for update — the journal row is keyed by correlation_id (the delivery UUID), so remove the old row by correlation id and record the new hash; reverse records nothing, since DELIVERY_OUTBOUND is never insertable.
q: Can fee/tax units be replaced on an existing transaction? | a: yes — Transaction exposes removeUnits(Type) and clearUnits (verified via javap on the vendored 0.84.1 jar); the spike proves the replacement survives save/reload.
q: Does querySecurity avg cost change? | a: yes — DELIVERY_INBOUND joins BUY in the cost accumulation; a deliberate, tested change to #111's documented limitation, flagged for Claude.
q: Are fees/taxes allowed on a non-zero delivery? | a: yes, each >= 0, added as units exactly like the Buy path; still no cash leg. Zero-cost deliveries keep working (price/fees/taxes all 0).
q: Does correction need new tools, or can it ride insert? | a: new — insert cannot update or reverse; one tool correct_pp_delivery (action update|reverse) + one MCP tool portfolio_correct_delivery, pull → correct → push like insert.
q: What if #111 lands via the M-b Maven-phase route instead of the workflow edit? | assumption: #115 follows whichever CI route #111 lands; if the route changes, the CI section is revised (plan revision + Claude re-review if material).

## Intent

Extend the #111 zero-cost `DELIVERY_INBOUND` path with what the Hermes handoff on #111 asked for: an explicit non-zero acquisition value where PP semantics allow it, precise fractional units, source-neutral portfolio selection, and an unmistakable provisional/estimated note plus a safe correction workflow once the broker confirms the actual units and value. A funded purchase or awarded shares may have a non-zero acquisition value and must not be silently forced to zero cost; an estimated holding recorded after the source account was already debited must not cause a second cash deduction. Tracked by friday-persona #115, split out of #111.

## Dependency on #111

- This plan builds on the #111 branch, not on main: branch `fix/115-nonzero-provisional-delivery` from `fix/111-inbound-delivery` head `ec39839` (the #111 build, review-clean, push BLOCKED — GitHub refuses the App pushing `.github/workflows/test.yml`; Darren's decision pending on #111, options: hand the push to Claude, or rework #111 to avoid the workflow edit per Claude's M-b).
- The #115 PR is stacked on #111: it merges only after #111 merges, rebased onto main at that point. It never merges ahead of #111 and never duplicates #111's change.
- If #111's design changes first (M-b rework, or a Claude re-review change to the DeliveryInbound branch): rebase onto the new #111 head. If the change touches the DeliveryInbound branch shape (validation, dedup key, portfolio selection, CI route), revise this plan and get a Claude re-review before building; a rebase that only moves the base needs no re-review.
- If #111 merges first, rebase this branch onto main; the plan is unchanged.

## Current behaviour (measured at `ec39839`, the #111 head)

- `PpClient.insertTransaction` (`modules/portfolio-tracker/pp-cli/src/main/java/name/abuchen/portfolio/cli/PpClient.java:146`) has a `DeliveryInbound` branch (`:285-310`): explicit security/portfolio/date, fractional shares via `Values.Share.factorize`, and a hard reject when `price != 0 || fees != 0 || taxes != 0` — a non-zero acquisition value is impossible today. Amount is always `Money.of(currency, 0)`. No cash leg: no `BuySellEntry`, no `AccountTransaction`.
- `isPotentialDuplicate` (`:1195-1208`) compares date, currency, amount, shares, security — the same comparison already fits a non-zero delivery (amount differs, so a different price is a different delivery). `isPotentialDuplicateAgainst` (`:1211`) scans one portfolio.
- `querySecurity` cost basis (`:1053-1056`) accumulates `acctCostCents`/`acctBoughtShares` only for `Type.BUY`, so a delivery — zero or non-zero — raises `shares_held` but never moves `total_cost_basis` / `avg_cost_per_share`. The #111 README documents this as a limitation.
- No update or delete transaction capability exists anywhere: no `updateTransaction`/`deleteTransaction`/`removeTransaction` in `pp-cli` or `src/` (grep, zero hits). `Portfolio` exposes `addTransaction` only, no remove (verified via `javap` on the vendored 0.84.1 jar). `Transaction` (parent class) exposes `setShares`, `setMonetaryAmount`, `setNote`, `setDateTime` (verified via `javap`) — in-place mutation is possible, deletion is not.
- `dumpTransactions` (`:1089-1158`) exposes `uuid`, `notes`, `amount_cents`, `type`, `security_id` per row but no `shares` field — a provisional entry is findable by its note prefix + uuid, and correction returns old/new values in its own result (no dump change needed).
- `Main.java` (`:39-57`) `insert` requires `--price` (non-negative parser, `:141-148`) and forwards `--portfolio-id`; `parseArgs` (`:117-131`) already treats a bare `--flag` as `"true"`, so `--provisional` / `--confirm` need no parser change. Help (`:176-180`) lists the types; new commands get help lines.
- `src/java_bridge.js:205-260` `insertTransaction` is type-agnostic and forwards `txnType` verbatim; it takes no `provisional` param today.
- `src/tools.js` `insert_pp_transaction`: schema enum (`:180-191`) includes `DeliveryInbound` + optional `portfolio_id`; handler (`:636-655`) rejects nonzero price/fees/taxes for DeliveryInbound; dedup arm (`:656-675`) sets `amountCents = 0` for DeliveryInbound; shares component is the factorized integer, passed to `check`/`record` (`:676-712`).
- `src/dedup.js`: `computeHash(date, amountCents, accountId, securityId, txnType, shares='')` appends `|shares` only when non-empty; `DedupJournal` has `check`/`record`/`bulkSeed` and NO `remove` method.
- `src/mcp-server.js:310-386` `portfolio_insert_transaction`: `portfolio_id` required for DeliveryInbound, no `PP_OFFSET_MAP` fallback for this type, pull → insert → push, duplicate skips the push.
- `modules/portfolio-tracker/README.md:129-190`: the #111 delivery section; its Limitations name this issue as the follow-up for nonzero value, provisional marker, correction/reversal.
- CI (`.github/workflows/test.yml`, as of the #111 head): `pp-cli` job runs `mvn test` (gating) plus a gating shaded-jar step running `PpClientDeliveryInboundPersistTest` via JUnitCore in both save formats; `portfolio-tracker-unit` runs the pinned vitest subset including `tests/tools-extended.test.js` and `tests/dedup.test.js`, pinned by `RENDERER_TESTS` in `tests/ci-gating.test.js:50-59`. No new files need gating — all new JS tests land in already-gated files, and the persist test is extended in place.
- `PortfolioTransaction.Type` has `DELIVERY_INBOUND` / `DELIVERY_OUTBOUND` plus `isPurchase()` / `isLiquidation()` (verified via `javap`); the spike confirms `DELIVERY_INBOUND.isPurchase()` is true.

## Target design

One relaxed branch, one marker flag, one correction tool. No new storage, no new endpoint, no new PP field.

### 1. Java CLI — relax the DeliveryInbound branch, add update + reverse

**Non-zero value** (`PpClient.insertTransaction`, `DeliveryInbound` branch): replace the zero-cost reject with a non-negativity check — `price < 0 || fees < 0 || taxes < 0` throws (defense in depth behind `Main`'s non-negative parser). Amount becomes `Money.of(security.getCurrencyCode(), Math.round(price * shares * 100))` — the same per-share-price × shares formula the Buy path uses. Fees/taxes > 0 are added as `FEE`/`TAX` units exactly like Buy (`:211-219` pattern). Everything else in the branch is unchanged: explicit `portfolio_id` required via `findPortfolio`, `Values.Share.factorize(shares) > 0`, currency must match the security, no `BuySellEntry`, no cash leg, `isPotentialDuplicateAgainst` before `addTransaction`. Zero-cost inserts behave exactly as #111 (price/fees/taxes 0 → amount 0).

**Provisional marker**: `insertTransaction` gains a trailing `boolean provisional` parameter (new overload keeps the old signature for existing callers; `Main` passes it). When `provisional` is true, the note stored is always `"[ESTIMATED] "` + user notes — the trailing space is kept even when notes are empty, so there is exactly one marker form. When false and the user notes start with `"[ESTIMATED]"`, throw — a caller cannot spoof the marker without the flag. The marker lives only in the note; nothing else reads or writes it.

**Update in place** — new `PpClient.updateDelivery(transactionId, shares, price, fees, taxes, notes, confirm)`:
- Find the transaction by UUID across all portfolios (new `findPortfolioTransaction` helper, ~10 lines, scans `client.getPortfolios()`); unknown UUID throws `Transaction not found: <id>` and nothing is saved.
- Must be `Type.DELIVERY_INBOUND`, else throw `Only a DELIVERY_INBOUND can be updated`; must carry a note starting with `"[ESTIMATED]"`, else throw `Only a provisional (estimated) delivery can be updated — reverse and re-insert a confirmed one`. A confirmed entry is never silently rewritten.
- New shares must factorize > 0; price/fees/taxes ≥ 0; currency is unchanged (still the security's currency — the security itself is never changed by an update).
- Apply `setShares(Values.Share.factorize(shares))`, `setMonetaryAmount(Money.of(currency, round(price*shares*100)))`, replace fee/tax units with the new ones (`removeUnits(Transaction.Unit.Type.FEE)` / `removeUnits(TAX)` — verified via `javap` on the vendored 0.84.1 jar — then re-add, same as the branch builds them), and set the note: the caller-supplied `notes`, with the `"[ESTIMATED] "` prefix re-prepended unless `confirm` is true, in which case it is stripped (an update without `confirm` keeps the entry provisional even when the caller passes bare notes). `confirm` means "the broker confirmed these values".
- Return a result map with the UUID, portfolio id, security id, account id (the portfolio's reference account UUID, `""` when the portfolio has none), date (unchanged by an update — the update never changes the date), new factorized shares, new `amount_cents`, and notes, so the JS layer can maintain the dedup journal and the caller can verify. No new transaction is created, no cash movement, unrelated transactions untouched (only the one UUID is mutated).

**Reverse** — new `PpClient.reverseDelivery(transactionId, notes)`:
- Find by UUID as above; must be `Type.DELIVERY_INBOUND`, else throw. No marker requirement — reversal is the safe way to undo a confirmed entry too.
- Insert a `DELIVERY_OUTBOUND` into the same portfolio with the same security, same date, same shares, amount = the original amount, note `"[REVERSAL of <uuid>] "` + supplied notes. No cash leg. The original delivery is left untouched — both legs stay visible as the audit trail.
- `isPotentialDuplicate` compares date, currency, amount, shares and security but never type, so the reversal outbound would match the original inbound on all five fields: the duplicate check MUST exclude the transaction being reversed — iterate the portfolio's transactions, skip the one with the reversed UUID, and run `isPotentialDuplicateAgainst` on the rest. A second reverse of the same UUID then throws (the second outbound matches the first outbound), but the first always succeeds. Re-insert of identical values after a reversal is still rejected (it matches the still-present original inbound) — intended; re-insert with corrected values works. Return the new outbound UUID + the reversed UUID.
- `Main.java`: two new commands, `update-delivery --transaction-id <uuid> --shares <n> --price <n> [--fees <n>] [--taxes <n>] [--notes <text>] [--confirm]` and `reverse-delivery --transaction-id <uuid> [--notes <text>]`, plus help lines. `--confirm` is a bare flag (`parseArgs` already maps it to `"true"`).

### 2. Cost basis — `querySecurity` includes deliveries

Change the accumulation at `PpClient.java:1053` from `t.getType() == BUY` to `BUY || DELIVERY_INBOUND`, so `acctCostCents`/`acctBoughtShares` count a delivery's amount and shares exactly like a buy — and subtract `DELIVERY_OUTBOUND` amount/shares in the same accumulation, so a reversal unwinds the cost it added (the shares switch already nets outbound shares; the cost accumulation must net too, otherwise a reversed delivery leaves phantom cost). SELL handling is unchanged: the pre-existing BUY/SELL asymmetry (a sell does not unwind cost) stays as it is and is out of scope. Rationale: PP itself treats a delivery inbound as a purchase (`Type.isPurchase()`), and without this the recorded non-zero acquisition value is invisible in the one reporting path the owner uses. This is a deliberate, tested behavior change to #111's documented limitation: a zero-cost delivery now dilutes `avg_cost_per_share` toward the blended cost (more shares, same cost), which matches PP desktop; a non-zero delivery raises both cost basis and shares; a reversal returns both to zero. The README limitation is updated to say so. Nothing else in `querySecurity` changes.

### 3. Node bridge — two new methods, one new flag

- `src/java_bridge.js`: `insertTransaction` gains an optional `provisional` param, forwarded as `--provisional` when true. New `updateDelivery({transactionId, shares, price, fees, taxes, notes, confirm})` forwarding to `update-delivery`, and `reverseDelivery({transactionId, notes})` forwarding to `reverse-delivery` (same `--flag value` shape, same write lock, same `_runCommand`).

### 4. Tool layer — `src/tools.js`

- `insert_pp_transaction`: add optional `provisional: { type: "boolean" }` schema field; pass `provisional: args.provisional === true` to the bridge. Dedup arm for DeliveryInbound becomes the Buy formula — `amountCents = Math.round((args.price || 0) * Math.abs(args.shares || 0) * 100)` — so a zero-cost and a non-zero delivery with the same shares no longer collide, and neither do two different prices. The shares component is unchanged. The nonzero price/fees/taxes rejection for DeliveryInbound is removed; the JS validation keeps the factorized-shares check and the `portfolio_id` requirement.
- New tool `correct_pp_delivery`, schema: `action: { enum: ["update", "reverse"] }`, `transaction_id` (required), `shares`, `price`, `fees`, `taxes`, `notes`, `confirm` (boolean, update only). Handler: validate before any bridge call (`transaction_id` present; `action` known; update requires finite `shares` factorizing > 0 and non-negative `price`/`fees`/`taxes`); call the matching bridge method; on update success, maintain the dedup journal from the result's values — `removeByCorrelationId(transaction_id)` drops the old row (the journal stores `correlation_id` = the delivery UUID, so no account/security lookup is needed), then `record` the new hash (date, new amount, the result's `account_id`, security id, `"DeliveryInbound"`, new factorized shares) with the same transaction id as correlation id. Note the account caveat: the recorded account is the portfolio's reference account from the Java result, which may differ from the `account_id` a later insert passes — in that case the JS journal does not catch the re-insert, and the Java live-state `isPotentialDuplicateAgainst` check remains the authoritative guard. On reverse success, record nothing (the outbound is never insertable, so it needs no journal entry; the original delivery's hash stays, correctly, since that transaction still exists). Any bridge error returns `{ error }` with no journal change.
- `src/dedup.js`: add `DedupJournal.removeByCorrelationId(correlationId)` — one `DELETE ... WHERE correlation_id = ?`; deleting a correlation id that is not there is a no-op. No table change.

### 5. MCP — `src/mcp-server.js`

- New tool `portfolio_correct_delivery` with the same fields as `correct_pp_delivery` (zod schema, `action` enum, `transaction_id` required), handler: validate `transaction_id` before the pull, then pull → `registry.executeTool("correct_pp_delivery", args)` → push; correct-failure returns without push (same shape as `portfolio_insert_transaction`). `insert_pp_transaction` gains the optional `provisional: z.boolean().optional()` field; no other MCP change. A duplicate/error result from the correct call returns without pushing, same as insert.

### 6. Docs — `modules/portfolio-tracker/README.md`

Extend the #111 delivery section: non-zero example (MCP + CLI), the `[ESTIMATED]` marker and what it means, the correction workflow (update a provisional entry with `--confirm` once the broker confirms; reverse any delivery with an outbound leg), the cost-basis change, and updated limitations:
- A confirmed (non-provisional) delivery can only be undone by reversal, never by in-place update.
- Two genuine same-day deliveries with identical security/date/quantity/amount are still hard-rejected as duplicates with no override (unchanged from #111).
- `avg_cost_per_share` now blends deliveries with buys (PP semantics); a zero-cost delivery dilutes the reported average cost.
- The provisional marker is a note prefix, not a PP field — PP desktop shows it as note text.

## Tests (RED first, per the approved plan; names are the test ids)

Java — `pp-cli/src/test/java/name/abuchen/portfolio/cli/PpClientTest.java`, same in-memory `Client` + no-op `load()`/`save()` pattern as the #111 tests:

- `testInsertDeliveryInboundNonzeroCost` — price 2.50, 10 shares: one `DELIVERY_INBOUND`, amount exactly 2500 (cents), currency = security currency, `transaction_id` returned; both accounts have zero new `AccountTransaction`s (no cash movement).
- `testInsertDeliveryInboundNonzeroWithFees` — fees 1.00 as a FEE unit on the transaction, amount still price × shares, no cash leg.
- `testInsertDeliveryInboundRejectsNegativePrice` — price -0.01 via direct `PpClient` call throws, nothing saved.
- `testInsertDeliveryInboundProvisionalMarker` — provisional=true stores the note `"[ESTIMATED] <notes>"`; provisional=false stores notes unchanged.
- `testInsertDeliveryInboundRejectsSpoofedMarker` — notes starting `"[ESTIMATED]"` with provisional=false throws.
- `testInsertDeliveryInboundNonzeroDuplicate` — same security/date/shares/price twice: second throws; same shares with a different price inserts (amount differs).
- `testUpdateDeliveryCorrectsProvisional` — provisional entry, update with confirm: shares/amount updated, marker stripped, UUID unchanged, exactly one transaction in the portfolio, no cash movement, an unrelated BUY in the same portfolio byte-identical.
- `testUpdateDeliveryKeepsMarkerWithoutConfirm` — update without confirm: values updated, `"[ESTIMATED] "` prefix preserved.
- `testUpdateDeliveryEmptyNotesProvisional` — provisional entry inserted with no notes (stored note `"[ESTIMATED] "`), update succeeds.
- `testUpdateDeliveryClearsFeeUnits` — provisional entry with fees 1.00, update with fees 0: no FEE unit remains on the transaction.
- `testUpdateDeliveryRejectsConfirmed` — non-provisional delivery update throws, nothing changed.
- `testUpdateDeliveryRejectsUnknownUuid`, `testUpdateDeliveryRejectsNonDelivery` (a BUY uuid), `testUpdateDeliveryRejectsZeroShares` — all throw, nothing saved.
- `testReverseDeliveryNetsToZero` — reverse a provisional delivery: one `DELIVERY_OUTBOUND` in the same portfolio, same security/date/shares/amount, note starts `"[REVERSAL of <uuid>]"`, original delivery untouched, `shares_held` for the security is 0, no cash movement.
- `testReverseDeliveryUnwindsCostBasis` — reverse a non-zero delivery: `total_cost_basis` and `avg_cost_per_share` return to 0.
- `testReverseDeliveryTwiceIsDuplicate` — second reverse of the same UUID throws.
- `testReverseDeliveryRejectsUnknownUuid` — throws.
- `testQuerySecurityCostIncludesDelivery` — non-zero delivery raises `total_cost_basis` and `avg_cost_per_share` by its amount/shares; a zero-cost delivery dilutes `avg_cost_per_share` (pins the #111 behavior change).

Persist — extend `PpClientDeliveryInboundPersistTest` (same class, same shaded-jar gating step, both formats, disposable fixture only): `testNonzeroProvisionalDeliveryPersistsAndReadsBack` (non-zero amount, exact shares, `"[ESTIMATED]"` note survive save/reload) and `testUpdateAndReversePersist` (insert provisional → reload → update with confirm → reload → assert values + marker gone; reverse → reload → assert outbound present and shares net zero). Update the class javadoc to cover #115.

JS — `tests/java_bridge.test.js`: `updateDelivery` forwards `update-delivery --transaction-id <uuid> --shares 0.5 --price 2.5 --confirm`; `reverseDelivery` forwards `reverse-delivery --transaction-id <uuid>`; `insertTransaction` forwards `--provisional` when true and omits it when false (mocked `_runCommand`).

JS — `tests/tools-extended.test.js`: DeliveryInbound `amountCents` is now `price × shares × 100` (non-zero dedup distinguishes prices; zero-cost case unchanged); `provisional` passed through to the bridge; `correct_pp_delivery` validation — missing `transaction_id`, unknown `action`, update with 0/negative shares, update without price — each errors and the bridge is never called; update success removes the old dedup row by correlation id and records the new hash (assert via the journal against a temp db); reverse success records nothing new in the journal.

JS — `tests/mcp-server.test.js`: `portfolio_correct_delivery` accepts the `update`/`reverse` action enum; pull → correct → push order preserved; correct failure returns without push; missing `transaction_id` rejected before the pull; `portfolio_insert_transaction` accepts `provisional`.

JS — `tests/dedup.test.js`: `removeByCorrelationId` deletes by correlation id (check false afterwards), removing a missing correlation id is a no-op, other entries untouched.

Existing behaviour pins: the #111 `PpClientTest` delivery cases, the Buy/Sell insert tests, the `tools-extended.test.js` insert cases, and the `mcp-server.test.js` pull/insert/push order test are re-run, not assumed. No existing test is edited except by addition (and the persist-test class javadoc).

## Spike (post-approval, pre-RED, scratch only, never committed)

Prove the load-bearing model assumptions outside the repo, against the shaded jar, in both save formats: (a) a non-zero `DELIVERY_INBOUND` (amount = price × shares) survives save/reload with exact shares and amount; (b) `Type.DELIVERY_INBOUND.isPurchase()` is true; (c) `setShares`/`setMonetaryAmount`/`setNote` on an existing delivery survive save/reload; (d) a `DELIVERY_OUTBOUND` with the same shares nets `shares_held` to zero on reload; (e) `removeUnits(FEE)`/`removeUnits(TAX)` on an existing delivery survive save/reload (fee units replaced, not accumulated). If any fails, the plan is revised and re-reviewed — the spike never becomes justification for a claim the plan did not make.

## Review routing

This touches finance records (PP transaction writes, cost basis, correction of recorded values). Per BOARD.md and the issue, the review-clean plan goes to Claude for independent review before build; the build PR then follows the normal flow (Muse first review via subagent, Claude review via board issue when ready, CI green on the head). The cost-basis change (§2) and the stacked-on-#111 dependency are called out in the handoff comment so Claude reviews them explicitly.

## Revision history

- Rev 1 (hash 672e530c0017ebdc27219c82d1ccfdaa4760f9e9d4a502a3cf28e636e4e60b32, head 02eab08): first plan. Split from #111 per the Hermes handoff (2026-12-06T07:41:48Z) and Claude's #111 re-review APPROVE (2026-12-06T08:40:51Z). Builds on the #111 branch head ec39839; stacked, merges after #111.
- Rev 2 (this revision): addresses all of round-1 review findings — H1 reversal duplicate check excludes the reversed UUID (isPotentialDuplicate never compares type); M1 one marker form (`"[ESTIMATED] "` always, update re-prepends unless confirm) + empty-notes update test; M2 dedup maintenance by correlation id (no account/security lookup needed) + account caveat documented; M3 unit replacement via verified `removeUnits(FEE/TAX)` + spike item (e) + fee-clearing test; M4 reversal unwinds cost basis (SELL asymmetry unchanged, out of scope) + cost-after-reverse test; Nits: single date in the update result, §5 wording. The cost-basis choice (§2, now including the outbound unwind) and the stacked-on-#111 dependency stay flagged for Claude.

## Risks

- `Values.Share.factorize` rounds quantities past 8 decimals; unchanged from #111, documented.
- The `[ESTIMATED]` marker is note text, not a PP field — any tool that rewrites notes could strip it; the correction commands are the only writers, and they preserve it unless `confirm` is passed.
- The dedup journal is append-only by hash with a new `removeByCorrelationId` path: it deletes only the row whose `correlation_id` is the corrected delivery's UUID, so a wrong value cannot delete an unrelated entry; the Java `isPotentialDuplicateAgainst` check remains the authoritative guard against a re-insert. The re-recorded hash uses the portfolio's reference account, which may differ from the `account_id` a later insert passes — the JS journal then does not catch that re-insert, and the Java live-state check does.
- An update that changes shares also changes the dedup hash: if the OneDrive push fails after a successful update (M2 retry-loss, pre-existing, documented in #111), a retry of the update would find the old hash gone and the new hash present — the JS layer returns duplicate and the correction is not re-applied; verify with `querySecurity` / the transactions dump first, same guidance as #111.
- Cost-basis change: `avg_cost_per_share` for a security with only zero-cost deliveries is now 0.0 with shares held (cost 0 / shares > 0) instead of 0.0 with no bought shares — the value is the same number, the meaning is now "blended cost including free shares"; the README states it.

## Out of scope

- `DELIVERY_OUTBOUND` as a directly insertable type (it exists only as the reversal leg); any change to Buy/Sell/Dividend/Deposit/Withdrawal/Fee/Tax/Interest handling; any change to `importIbkr`, balance sync, OneDrive pull/push, or read paths other than the one-line cost-basis accumulation in `querySecurity`.
- Deleting a transaction (no model support; reversal is the undo).
- Correcting a confirmed entry in place (reverse + re-insert instead).
- No production portfolio mutation, no live transaction, no deployment or restart. Production changes follow PR and CI/CD only.
- No personal holdings or account identifiers anywhere in the plan, tests, fixtures, or PR. Fixtures use synthetic securities/accounts only.

## CI evidence required at build time

`pp-cli` job (`mvn test`, gating) green on the PR head; the shaded-jar persist step (extended `PpClientDeliveryInboundPersistTest`, both formats) green on the PR head; `portfolio-tracker-unit` job (gating vitest subset) green on the PR head. No new workflow edit beyond #111's: the #115 branch inherits the #111 `test.yml` change, and the #115 PR is stacked on #111 — if #111 lands via the M-b Maven-phase route instead, the #115 CI section follows that route (plan revision if material). The non-gating full `portfolio-tracker` job is reported, not relied on.
