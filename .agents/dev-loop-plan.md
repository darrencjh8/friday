QUESTIONS
q: What currency does a zero-cost delivery carry, when its amount is 0? | assumption: the security's currency code. The caller still passes --currency / currency_code (interface stays uniform) and PpClient rejects it when it does not equal the security's currency, so a miscategorised call fails loudly instead of silently labelling the transaction.
q: Is account-id still required for a delivery, when there is no cash leg? | assumption: yes. It stays the portfolio-routing key — portfolioId first, then PP_OFFSET_MAP / reference-account match, then first portfolio, exactly the Buy selection — and no AccountTransaction is created. The parameter is a routing key, not a cash account, for this type.
q: Should DELIVERY_OUTBOUND be added in the same change? | assumption: no. The issue asks for inbound only; outbound is a separate change if ever needed. YAGNI.
q: What about a nonzero-cost inbound delivery (a real purchase price on a delivery)? | assumption: out of scope. price, fees and taxes must be 0 for DeliveryInbound and are rejected otherwise; a nonzero-cost delivery is a separate issue if ever needed.
q: Does PP accept a zero-amount DELIVERY_INBOUND through save/reload (amount 0, no cross-entry, no account leg)? | assumption: yes. Verified from the vendored 0.84.1 model jar: PortfolioTransaction(Type.DELIVERY_INBOUND) constructor exists, setters setDateTime/setSecurity/setShares/setMonetaryAmount/setCurrencyCode/setNote exist, Portfolio.addTransaction(PortfolioTransaction) exists, and the read paths already count DELIVERY_INBOUND (DumpWarchest.java:53, PpClient.java:362,697,859,912,1017). The post-approval spike plus the save/reload test prove it before implementation lands; if the spike fails the plan is revised, not the spike worked around.
q: Staking rewards often carry more than 8 decimals — what precision survives? | assumption: PP shares are 8-decimal fixed point (Values.Share.factorize, already used by the Buy path at PpClient.java:167). Quantities round to 8 decimals via that existing path; documented as a limitation, no custom precision handling.
q: Does the MCP tool keep the pull → insert → push flow for a delivery? | a: yes, unchanged. Insert failure returns without push (mcp-server.js:373-375), so a failed delivery never pushes a half-written file.
q: Where does duplicate protection live — JS journal, Java, or both? | a: both, each ~10 lines, because each layer is a supported entry point. The JS DedupJournal guards MCP/REST inserts; the Java isPotentialDuplicate check guards direct CLI inserts. Neither alone covers both callers.

## Intent

Record staking rewards as genuine Portfolio Performance `DELIVERY_INBOUND` transactions at zero cost — explicit security, portfolio, date, precise fractional quantity, zero acquisition cost, optional notes — through the same insert interfaces Buy uses today. No buy substitution, no fabricated acquisition cost, no cash movement, existing transaction behaviour preserved. Tracked by friday-persona #111.

## Current behaviour (measured at `1fccbb2`)

- `PpClient.insertTransaction` (`modules/portfolio-tracker/pp-cli/src/main/java/name/abuchen/portfolio/cli/PpClient.java:146`) handles `Buy|Sell|Dividend|Deposit|Withdrawal|Fee|Tax|Interest` and throws `Unknown transaction type` for anything else. There is no delivery branch.
- The Buy path (`:158-221`) builds a `BuySellEntry`, which creates a cash-account leg via cross-entry. A delivery must not use it: a delivery has no account leg and no cash movement.
- `Main.java:39-57` (`insert` command) requires `--price` and `--currency`; `--shares` defaults to 0. Its help (`:176-180`) lists the 8 types.
- `src/java_bridge.js:205-260` `insertTransaction` is type-agnostic — it forwards `txnType` to the CLI unchanged. No change needed there except a pass-through test.
- `src/tools.js:165-214` `insert_pp_transaction` schema enums the 8 types; the handler (`:628-684`) computes `amountCents` per type for dedup and calls the bridge, then records the dedup entry. The `default` arm computes `price * 100` — for a zero-cost delivery that is 0, but the type needs an explicit arm, not a silent default.
- `src/dedup.js:13-17` `computeHash(date, amountCents, accountId, securityId, txnType)` has **no shares component**. Two different-quantity zero-cost deliveries for the same security on the same day hash identically, so the second would be wrongly rejected as a duplicate. This is the one latent defect the change must fix, not work around.
- `src/mcp-server.js:310-386` `portfolio_insert_transaction` z.enums the 8 types and runs pull → insert → push.
- Java-side duplicate logic exists but is not wired to insert: `isDuplicate` (`PpClient.java:1154`) is only used by `importIbkr` (`:1336`); `isPotentialDuplicate` (`:1170`) is the PP `DetectDuplicatesAction` comparison (same date, currency, amount, shares, security) and already fits a delivery, which is a bare `PortfolioTransaction`.
- Read paths already handle the type: `dumpTransactions` (`:1089-1132`) lists portfolio transactions with `type` = `DELIVERY_INBOUND`, amount 0, security, date, notes — but it exposes **no `shares` field**, so exact fractional read-back is asserted in the Java test post-reload, not via the `transactions` CLI dump.
- No open issue already covers this: friday-persona open-issue search for delivery/inbound/staking returns only #111 (#87 is an unrelated "delivers to Telegram" title).
- CI (`.github/workflows/test.yml`): `pp-cli` job runs `mvn test` (gating); `portfolio-tracker-unit` runs a pinned vitest subset (gating) — `tests/onedrive-legs.test.js tests/mcp-server.test.js tests/java_bridge.test.js tests/leg-coverage.test.js tests/shell-leg-coverage.test.js tests/ci-gating.test.js tests/taxonomy-export.test.js tests/loan-sync-147.test.js` — and `tests/ci-gating.test.js` pins that list in `RENDERER_TESTS`. `tests/tools-extended.test.js` and `tests/dedup.test.js` are NOT in the gating list; the full `portfolio-tracker` job is `continue-on-error: true`.

## Target design

One new type, `DeliveryInbound`, threaded through the existing insert path. No new tool, no new command, no new endpoint, no new storage.

### 1. Java CLI — `PpClient.insertTransaction`, new `"DeliveryInbound"` branch

```java
} else if ("DeliveryInbound".equals(type)) {
    if (security == null) throw new IOException("Security required for DeliveryInbound");
    if (!(shares > 0)) throw new IOException("Shares must be positive for DeliveryInbound");
    if (price != 0 || fees != 0 || taxes != 0)
        throw new IOException("DeliveryInbound must be zero-cost: price, fees and taxes must be 0");
    if (!currencyCode.equals(security.getCurrencyCode()))
        throw new IOException("Currency must match security currency for DeliveryInbound");
    PortfolioTransaction pt = new PortfolioTransaction(PortfolioTransaction.Type.DELIVERY_INBOUND);
    pt.setDateTime(dateTime);
    pt.setSecurity(security);
    pt.setShares(Values.Share.factorize(shares));
    pt.setMonetaryAmount(Money.of(security.getCurrencyCode(), 0));
    pt.setCurrencyCode(security.getCurrencyCode());
    if (notes != null && !notes.isEmpty()) pt.setNote(notes);
    Portfolio selected = selectPortfolio(client, accountId, portfolioId); // extracted from the Buy branch, reused
    if (isPotentialDuplicateAgainst(pt, selected)) throw new IOException("Duplicate delivery already recorded");
    selected.addTransaction(pt);
    transactionId = pt.getUUID();
}
```

- Portfolio selection: extract the existing Buy-branch selection (`:177-196`: portfolioId → reference-account match → first portfolio) into a private `selectPortfolio(client, accountId, portfolioId)` helper and call it from both branches. No behaviour change for Buy.
- Duplicate check: build the `PortfolioTransaction` first, then run the existing `isPotentialDuplicate` against the selected portfolio's transactions (same date, currency, amount 0, shares, security). Identical repeat → error; different quantity same day → allowed. No new comparison logic.
- No `BuySellEntry`, no `AccountTransaction`, no `offsetAccountId` use — the cash account is untouched. `save(client)` at the end of `insertTransaction` persists, unchanged.
- `Main.java`: add `DeliveryInbound` to the `insert` help type list. No arg-parsing change: `--price` stays required (caller passes `0`, explicit zero cost), `--shares` required > 0 is enforced in `PpClient`, `--currency` stays required and is validated against the security.

### 2. Node bridge — no production change

`src/java_bridge.js:205-260` forwards `txnType` verbatim; a delivery flows through with `--type DeliveryInbound --shares <n> --price 0`. Test-only change (pass-through assertion).

### 3. Tool layer — `src/tools.js`, `insert_pp_transaction`

- Add `"DeliveryInbound"` to the schema enum (`:180-191`).
- Dedup amount: explicit arm in the switch — `case "DeliveryInbound": amountCents = 0;` — never the `default` arm.
- Validation before the dedup check (trust boundary): reject with `{ error: ... }` when `shares` is not a finite positive number, or `price`/`fees`/`taxes` is nonzero. Java re-validates authoritatively; the JS check gives the MCP caller a clear error without spawning the JVM.
- Dedup key fix (`src/dedup.js`): add an optional 6th `shares` parameter to `computeHash` (default `''`). Build the 5-field payload exactly as today and append `|${shares}` ONLY when shares is a non-empty string, so the payload — and therefore the sha256 — is byte-identical for every pre-upgrade entry. Thread shares through `DedupJournal.check(date, amountCents, accountId, securityId, txnType, shares='')` and `record(..., shares='')`; `bulkSeed` is unchanged (it calls `computeHash` without shares, so its hashes stay 5-field). In `tools.js`, pass `String(args.shares)` as the shares component only for `DeliveryInbound`, in both `check` and `record`. Two different-quantity same-day deliveries then hash differently; an identical repeat still collides and returns `{ status: "duplicate" }`.

### 4. MCP — `src/mcp-server.js`

- Add `"DeliveryInbound"` to the `portfolio_insert_transaction` z.enum (`:316-325`). Nothing else: pull → insert → push and the no-push-on-insert-failure behaviour are unchanged.

### 5. Docs — `modules/portfolio-tracker/README.md`

Short section under the existing tool docs: MCP tool + CLI examples for a zero-cost delivery, the zero-cost rule (nonzero price/fees/taxes rejected), the 8-decimal share ceiling, the duplicate rule (same security/date/quantity = duplicate; different quantity = separate delivery), and limitations (DELIVERY_OUTBOUND not added; nonzero-cost deliveries out of scope; currency must match the security).

## Tests (RED first, per the approved plan; names are the test ids)

Java — `pp-cli/src/test/java/name/abuchen/portfolio/cli/PpClientTest.java`, following the existing in-memory `Client` + overridden no-op `load()`/`save()` pattern (`:1377-1530`):

- `testInsertDeliveryInboundZeroCost` — 0.12345678 shares, price 0: portfolio gains one `DELIVERY_INBOUND`, `getShares()` is exactly `12345678` (8-decimal factor), amount 0, currency = security currency, note stored, `transaction_id` returned; both accounts have zero new `AccountTransaction`s (no cash movement).
- `testInsertDeliveryInboundGoesToSelectedPortfolio` — `portfolioId` routes to the named portfolio, the other stays empty (same shape as `testInsertTransactionUsesPortfolioIdForPortfolioSelection`).
- `testInsertDeliveryInboundRejectsNonzeroPrice` — price 0.01 throws; `testInsertDeliveryInboundRejectsFees` — fees 0.01 throws; `testInsertDeliveryInboundRequiresShares` — shares 0 throws; `testInsertDeliveryInboundRequiresSecurity` — null security throws.
- `testInsertDeliveryInboundDuplicateRejected` — same delivery twice: second call throws; same day/security with different shares inserts.
- `testInsertDeliveryInboundPersistsAndReadsBack` — real save/reload, not the no-op override: build the fixture `Client` in a temp file, insert via a real `PpClient(file)`, reload with a fresh `PpClient(file)`, assert the reloaded portfolio holds one `DELIVERY_INBOUND` with exact shares and amount 0, and `dumpTransactions()` lists a row with type `DELIVERY_INBOUND`, amount 0, correct security/date. Disposable fixture only; no production file touched.

JS — `tests/java_bridge.test.js` (`describe("insertTransaction")`, `:430`): one case asserting a DeliveryInbound call forwards `--type DeliveryInbound --shares 0.12345678 --price 0` to the CLI (mocked `_runCommand`).

JS — `tests/tools-extended.test.js` (`describe("insert_pp_transaction")`, `:376`): DeliveryInbound inserts with `amountCents` 0; an identical repeat returns `{ status: "duplicate" }`; a different-quantity same-day delivery inserts (dedup key includes shares); nonzero price returns an error and the bridge is never called. Backward-compat pin — `tests/dedup.test.js`: `computeHash('2026-06-01', 10000, 'acct', 'sec', 'Buy')` equals the sha256 of the literal 5-field payload `'2026-06-01|10000|acct|sec|Buy'` (pinned vector proving no trailing separator is appended), and `computeHash(..., '0.5')` differs and equals the 6-field hash. These tests must run in CI: add `tests/tools-extended.test.js` and `tests/dedup.test.js` to the `portfolio-tracker-unit` vitest command in `.github/workflows/test.yml` and to `RENDERER_TESTS` in `tests/ci-gating.test.js` (the guard pins the list; update it in the same change).

JS — `tests/mcp-server.test.js` (`describe("MCP Server — portfolio_insert_transaction ...")`, `:86`): the enum accepts `DeliveryInbound`; pull → insert → push order preserved; insert failure returns without push.

Existing behaviour pins: the Buy/Sell insert tests in `PpClientTest.java` (`:1377-1530`), the `tools-extended.test.js` insert cases (`:376-527`), and the `mcp-server.test.js` pull/insert/push order test (`:179-194`) are re-run, not assumed. No existing test is edited except by addition.

## Spike (post-approval, pre-RED, scratch only, never committed)

Prove the one load-bearing model assumption outside the repo: build a disposable PP fixture (one account, one security, one portfolio), insert a zero-amount `DELIVERY_INBOUND` via the new branch shape, `save`, reload with a fresh `PpClient`, and read it back. If save/reload rejects a zero amount or drops the cross-entry-less transaction, the plan is revised and re-reviewed — the spike never becomes justification for a claim the plan did not make.

## Review routing

This touches finance records (PP transaction writes). Per BOARD.md and the issue, the review-clean plan goes to Claude for independent review before build; the build PR then follows the normal flow (Muse first review via subagent, Claude review via board issue when ready, CI green on the head).

## Risks

- PP desktop may display a zero-cost delivery with a 0 purchase value and no cost basis — expected, that is what zero cost means; the README states it.
- `Values.Share.factorize` rounds quantities past 8 decimals; a staking reward of 0.123456789 becomes 0.12345679. Documented limitation, not silently fixed.
- The JS dedup journal is append-only by hash: the shares component is appended only when non-empty, so the payload — and the hash — of every pre-upgrade entry is byte-identical and keeps matching; no re-insert risk for existing transactions. The backward-compat test pins this.

## Out of scope

- `DELIVERY_OUTBOUND`; nonzero-cost deliveries; any change to Buy/Sell/Dividend/Deposit/Withdrawal/Fee/Tax/Interest handling; any change to `importIbkr`, balance sync, OneDrive pull/push, or read paths (`dumpTransactions`, `getStatus`, holdings) — they already handle the type.
- No production portfolio mutation, no live transaction, no deployment or restart. Production changes follow PR and CI/CD only.
- No personal holdings or account identifiers anywhere in the plan, tests, fixtures, or PR. Fixtures use synthetic securities/accounts only.

## CI evidence required at build time

`pp-cli` job (`mvn test`, gating) green on the PR head; `portfolio-tracker-unit` job (gating vitest subset, now including `tests/tools-extended.test.js` and `tests/dedup.test.js`) green on the PR head. The non-gating full `portfolio-tracker` job is reported, not relied on.
