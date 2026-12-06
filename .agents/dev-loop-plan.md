QUESTIONS
q: What currency does a zero-cost delivery carry, when its amount is 0? | assumption: the security's currency code. The caller still passes --currency / currency_code (interface stays uniform) and PpClient rejects it when it does not equal the security's currency, so a miscategorised call fails loudly instead of silently labelling the transaction.
q: Is account-id still required for a delivery, when there is no cash leg? | assumption: yes, but it is NOT a routing key for DeliveryInbound. It stays a required parameter (interface uniformity, dedup key component) and no AccountTransaction is created. Routing for DeliveryInbound is the explicit `portfolio_id` only (see H2 below); PP_OFFSET_MAP / reference-account match / first-portfolio fallback must NOT supply it.
q: Does the MCP/REST layer need a portfolio_id, or is account_id enough? | assumption: portfolio_id is required. `insert_pp_transaction` and MCP `portfolio_insert_transaction` gain an optional `portfolio_id` schema field that is REQUIRED when type is DeliveryInbound; the CLI already accepts `--portfolio-id` (Main.java:51) and PpClient already has `findPortfolio` (PpClient.java:1140, throws `Portfolio not found`). No new plumbing, only a required-when-DeliveryInbound validation in each layer.
q: Can the save/reload proof run under `mvn test`? | assumption: no — see H1. The vendored PP model jar is signed (META-INF/0XA196CA.SF) while pp-cli's own `HeadlessSave` (same package `name.abuchen.portfolio.model`) is unsigned, so a real `save()` under Surefire throws a signer-mismatch SecurityException. pom.xml already excludes real-save tests from Surefire (PpClientUpdateBalanceTest, PpClientUpdateBalanceEdgeTest, PpClientImportIbkrTest) with a comment documenting the shaded-jar JUnitCore route. The persist test therefore lives in a Surefire-excluded class and runs as a gating CI step against the shaded jar (see Tests).
q: Should DELIVERY_OUTBOUND be added in the same change? | assumption: no. The issue asks for inbound only; outbound is a separate change if ever needed. YAGNI.
q: What about a nonzero-cost inbound delivery (a real purchase price on a delivery)? | assumption: out of scope for #111. price, fees and taxes must be 0 for DeliveryInbound and are rejected otherwise; a nonzero-cost delivery plus a provisional/estimated marker and a correction/reversal workflow is a follow-up issue (see Out of scope). #111 stays zero-cost only.
q: Does PP accept a zero-amount DELIVERY_INBOUND through save/reload (amount 0, no cross-entry, no account leg)? | assumption: yes. Verified from the vendored 0.84.1 model jar: PortfolioTransaction(Type.DELIVERY_INBOUND) constructor exists, setters setDateTime/setSecurity/setShares/setMonetaryAmount/setCurrencyCode/setNote exist, Portfolio.addTransaction(PortfolioTransaction) exists, and the read paths already count DELIVERY_INBOUND (DumpWarchest.java:53, PpClient.java:362,697,859,912,1017). The post-approval spike plus the save/reload test prove it before implementation lands; if the spike fails the plan is revised, not the spike worked around. The proof runs against the shaded jar (see H1), never under `mvn test`.
q: Staking rewards often carry more than 8 decimals — what precision survives? | assumption: PP shares are 8-decimal fixed point (Values.Share.factorize, already used by the Buy path at PpClient.java:167). Quantities round to 8 decimals via that existing path; a quantity that factorizes to 0 shares is rejected, not saved (see M1); documented as a limitation, no custom precision handling.
q: Does the MCP tool keep the pull → insert → push flow for a delivery? | a: yes, unchanged. Insert failure returns without push (mcp-server.js:373-375), so a failed delivery never pushes a half-written file.
q: Where does duplicate protection live — JS journal, Java, or both? | a: both, each ~10 lines, because each layer is a supported entry point. The JS DedupJournal guards MCP/REST inserts; the Java isPotentialDuplicate check guards direct CLI inserts. Neither alone covers both callers.

## Intent

Record staking rewards as genuine Portfolio Performance `DELIVERY_INBOUND` transactions at zero cost — explicit security, portfolio, date, precise fractional quantity, zero acquisition cost, optional notes — through the same insert interfaces Buy uses today. No buy substitution, no fabricated acquisition cost, no cash movement, existing transaction behaviour preserved. Tracked by friday-persona #111.

## Current behaviour (measured at `1fccbb2`)

- `PpClient.insertTransaction` (`modules/portfolio-tracker/pp-cli/src/main/java/name/abuchen/portfolio/cli/PpClient.java:146`) handles `Buy|Sell|Dividend|Deposit|Withdrawal|Fee|Tax|Interest` and throws `Unknown transaction type` for anything else. There is no delivery branch.
- The Buy path (`:158-221`) builds a `BuySellEntry`, which creates a cash-account leg via cross-entry. A delivery must not use it: a delivery has no account leg and no cash movement.
- `Main.java:39-57` (`insert` command) requires `--price` and `--currency`; `--shares` defaults to 0. Its help (`:176-180`) lists the 8 types. It already forwards `--portfolio-id` (`:51`) to `insertTransaction`; no arg-parsing change is needed for DeliveryInbound.
- Real save cannot run under Surefire (H1): the vendored model jar `lib/name.abuchen.portfolio-0.84.1.jar` is signed (`META-INF/0XA196CA.SF`), while pp-cli's own `HeadlessSave` (`src/main/java/name/abuchen/portfolio/model/HeadlessSave.java`, same package) is unsigned, so a real `save()` in a Surefire test throws a signer-mismatch SecurityException. `pom.xml:84-92` already excludes real-save tests from Surefire (PpClientUpdateBalanceTest, PpClientUpdateBalanceEdgeTest, PpClientImportIbkrTest) and documents the shaded-jar route (`mvn package` + `java -cp pp-cli.jar:test-classes:... org.junit.runner.JUnitCore ...`); the shade plugin strips `META-INF/*.SF/.DSA/.RSA` (`pom.xml:109-113`). Existing insert tests override `save(Client)` as a no-op, so they never prove persistence.
- Portfolio resolution (H2): the Buy path (`:177-201`) selects portfolioId → reference-account match → `getPortfolios().get(0)`; an unknown portfolioId falls through to the first portfolio. A separate `findPortfolio(client, portfolioId)` already exists (`PpClient.java:1140`, throws `Portfolio not found: <id>`) and is used by `importIbkr` (`:1285`). Neither `insert_pp_transaction` nor MCP `portfolio_insert_transaction` exposes a `portfolio_id` today; the only route is `PP_OFFSET_MAP[account_id]` (tools.js:633, mcp-server.js:339-343).
- Save format: `PpClient.save` calls `HeadlessSave.save(client, clientFile, password)` (`:105-106`); the password comes from `--password` / `PP_PASSWORD` (config.js:76, `PP_PASSWORD (encrypted PP files)` in the README). The production file may therefore be encrypted; the gating round-trip must use the same format production uses (see Tests).
- `querySecurity` cost basis is BUY-only: `PpClient.java:1028-1031` accumulates `acctCostCents`/`acctBoughtShares` only for `Type.BUY`, so a zero-cost delivery raises `shares_held` (DELIVERY_INBOUND is counted at `:362`, `:695`, `:1015`) but does not lower reported `avg_cost_per_share`.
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
    if (portfolioId == null || portfolioId.isEmpty())
        throw new IOException("portfolio_id is required for DeliveryInbound");
    if (Values.Share.factorize(shares) <= 0)
        throw new IOException("Shares must factorize to a positive share count for DeliveryInbound");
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
    Portfolio selected = findPortfolio(client, portfolioId); // existing PpClient.java:1140, throws "Portfolio not found"
    if (isPotentialDuplicateAgainst(pt, selected)) throw new IOException("Duplicate delivery already recorded");
    selected.addTransaction(pt);
    transactionId = pt.getUUID();
}
```

- Portfolio selection (H2): explicit `portfolio_id` only. Missing/empty → error before anything is written; unknown id → `findPortfolio` throws `Portfolio not found`. No PP_OFFSET_MAP lookup, no reference-account match, no first-portfolio fallback for this type — a delivery can never silently land in the wrong portfolio. The Buy branch keeps its existing selection untouched (no `selectPortfolio` extraction; YAGNI now that DeliveryInbound does not share it).
- Share validation (M1): `Values.Share.factorize(shares) > 0` replaces the old `shares > 0` check — a quantity such as 4e-9 passes `> 0` but factorizes to 0 shares, and must be rejected, not saved as a zero-share delivery.
- Duplicate check: build the `PortfolioTransaction` first, then run the existing `isPotentialDuplicate` against the selected portfolio's transactions (same date, currency, amount 0, shares, security). Identical repeat → error; different quantity same day → allowed. No new comparison logic.
- No `BuySellEntry`, no `AccountTransaction`, no `offsetAccountId` use — the cash account is untouched. `save(client)` at the end of `insertTransaction` persists, unchanged.
- `Main.java`: add `DeliveryInbound` to the `insert` help type list. No arg-parsing change: `--price` stays required (caller passes `0`, explicit zero cost), `--shares` required > 0 is enforced in `PpClient`, `--currency` stays required and is validated against the security, `--portfolio-id` is already forwarded (`:51`) and is required for this type.

### 2. Node bridge — no production change

`src/java_bridge.js:205-260` forwards `txnType` verbatim; a delivery flows through with `--type DeliveryInbound --shares <n> --price 0`. Test-only change (pass-through assertion).

### 3. Tool layer — `src/tools.js`, `insert_pp_transaction`

- Add `"DeliveryInbound"` to the schema enum (`:180-191`) and an optional `portfolio_id: { type: "string" }` schema field. For DeliveryInbound, `portfolio_id` is REQUIRED: reject with `{ error: ... }` before the dedup check when it is missing/empty, and never fall back to `PP_OFFSET_MAP[account_id]` for this type (the existing `PP_OFFSET_MAP` resolution at `:633` is skipped when `args.type === "DeliveryInbound"`). Pass it through as `args._portfolio_id` (already plumbed at `:675`); other types keep today's behaviour.
- Dedup amount: explicit arm in the switch — `case "DeliveryInbound": amountCents = 0;` — never the `default` arm.
- Validation before the dedup check (trust boundary): reject with `{ error: ... }` when `shares` is not a finite positive number, or `price`/`fees`/`taxes` is nonzero. Java re-validates authoritatively; the JS check gives the MCP caller a clear error without spawning the JVM. Share rounding check (M1): reject when `Math.round(shares * 1e8) <= 0` — the JS mirror of `Values.Share.factorize(shares) > 0` — so a quantity that rounds to zero shares never reaches the CLI.
- Dedup key fix (`src/dedup.js`): add an optional 6th `shares` parameter to `computeHash` (default `''`). Build the 5-field payload exactly as today and append `|${shares}` ONLY when shares is a non-empty string, so the payload — and therefore the sha256 — is byte-identical for every pre-upgrade entry. Thread shares through `DedupJournal.check(date, amountCents, accountId, securityId, txnType, shares='')` and `record(..., shares='')`; `bulkSeed` is unchanged (it calls `computeHash` without shares, so its hashes stay 5-field). In `tools.js`, pass the NORMALIZED shares component only for `DeliveryInbound`, in both `check` and `record`: the factorized integer (`String(Math.round(args.shares * 1e8))`, i.e. the exact value PP stores) — never raw `String(args.shares)`, so `0.123456789` and `0.12345679` hash identically, matching what Java stores. Two different-quantity same-day deliveries then hash differently; an identical repeat still collides and returns `{ status: "duplicate" }`.

### 4. MCP — `src/mcp-server.js`

- Add `"DeliveryInbound"` to the `portfolio_insert_transaction` z.enum (`:316-325`) and an optional `portfolio_id: z.string().optional()` field, required when `type` is `"DeliveryInbound"` (validate in the handler before the pull; `superRefine` or an explicit check — whichever is shorter). For DeliveryInbound, do NOT resolve `portfolio_id` from `PP_OFFSET_MAP` (`:339-343` skipped for this type); an explicit id is the only route. Nothing else changes: pull → insert → push and the no-push-on-insert-failure behaviour are unchanged.
- Duplicate skips the push (Nit, addressed not accepted-risk): when the insert result is `{ status: "duplicate" }` the file was never modified, so return `tx(result)` before step 3 instead of pushing the unchanged file to OneDrive. One-line guard in the handler plus a test; no behaviour change for successful inserts or errors.

### 5. Docs — `modules/portfolio-tracker/README.md`

Short section under the existing tool docs: MCP tool + CLI examples for a zero-cost delivery (including the required `--portfolio-id` / `portfolio_id`), the zero-cost rule (nonzero price/fees/taxes rejected), the 8-decimal share ceiling, the duplicate rule (same security/date/quantity = duplicate; different quantity = separate delivery), and limitations:
- `DELIVERY_OUTBOUND` not added; nonzero-cost deliveries out of scope — a nonzero acquisition value, provisional/estimated marker and correction/reversal workflow belong to a follow-up issue (see Out of scope), not #111.
- Currency must match the security.
- Two genuine same-day rewards with identical security and quantity are hard-rejected as duplicates with no override — re-record with a distinguishing note/date if they are genuinely distinct, or wait for the follow-up's correction workflow.
- `querySecurity` `avg_cost_per_share` is computed from BUY transactions only, so zero-cost deliveries raise `shares_held` but do not lower the reported average cost.
- Retry-loss case (M2, pre-existing, documented now, fix in a follow-up): the JS dedup entry is recorded after a successful insert but before the OneDrive push; if the push fails and a later pull overwrites the local file, a retry returns `{ status: "duplicate" }` and the delivery is lost. Do not retry blindly after a failed push — verify with `querySecurity` / the transactions dump first.

## Tests (RED first, per the approved plan; names are the test ids)

Java — `pp-cli/src/test/java/name/abuchen/portfolio/cli/PpClientTest.java`, following the existing in-memory `Client` + overridden no-op `load()`/`save()` pattern (`:1377-1530`):

- `testInsertDeliveryInboundZeroCost` — 0.12345678 shares, price 0: portfolio gains one `DELIVERY_INBOUND`, `getShares()` is exactly `12345678` (8-decimal factor), amount 0, currency = security currency, note stored, `transaction_id` returned; both accounts have zero new `AccountTransaction`s (no cash movement).
- `testInsertDeliveryInboundGoesToSelectedPortfolio` — explicit `portfolioId` routes to the named portfolio, the other stays empty (same shape as `testInsertTransactionUsesPortfolioIdForPortfolioSelection`).
- `testInsertDeliveryInboundRejectsMissingPortfolio` — null/empty `portfolioId` throws and nothing is saved; `testInsertDeliveryInboundRejectsUnknownPortfolio` — a UUID no portfolio carries throws `Portfolio not found` and nothing is saved.
- `testInsertDeliveryInboundRejectsNonzeroPrice` — price 0.01 throws; `testInsertDeliveryInboundRejectsFees` — fees 0.01 throws; `testInsertDeliveryInboundRequiresShares` — shares 0 throws; `testInsertDeliveryInboundRejectsTinyShares` (M1) — shares 4e-9 throws (`Values.Share.factorize` is 0), nothing saved; `testInsertDeliveryInboundRequiresSecurity` — null security throws.
- `testInsertDeliveryInboundDuplicateRejected` — same delivery twice: second call throws; same day/security with different shares inserts.
- `testInsertDeliveryInboundPersistsAndReadsBack` (H1) — real save/reload, NOT under `mvn test` and NOT the no-op override. New test class `PpClientDeliveryInboundPersistTest`, added to the Surefire `<excludes>` in `pom.xml` alongside the other real-save tests, and run as a gating CI step against the shaded jar: `mvn package` then `java -cp pp-cli.jar:test-classes:junit.jar:hamcrest-core.jar org.junit.runner.JUnitCore PpClientDeliveryInboundPersistTest` (the exact route the pom comment documents). The test builds a disposable fixture `Client` in a temp file, inserts via a real `PpClient(file)`, reloads with a fresh `PpClient(file)`, and asserts the reloaded portfolio holds one `DELIVERY_INBOUND` with exact shares and amount 0, and `dumpTransactions()` lists a row with type `DELIVERY_INBOUND`, amount 0, correct security/date. The round-trip runs in the SAME save format production uses: the test is parameterised by password — when the build-time check (see CI evidence) finds production uses a password (`PP_PASSWORD` set in the live config), the fixture is saved/loaded with a synthetic password (encrypted format); otherwise it runs unencrypted (default XML). It must never run only in default XML while production uses encryption. Disposable fixture only; no production file touched.

JS — `tests/java_bridge.test.js` (`describe("insertTransaction")`, `:430`): one case asserting a DeliveryInbound call forwards `--type DeliveryInbound --shares 0.12345678 --price 0 --portfolio-id <uuid>` to the CLI (mocked `_runCommand`).

JS — `tests/tools-extended.test.js` (`describe("insert_pp_transaction")`, `:376`): DeliveryInbound inserts with `amountCents` 0; an identical repeat returns `{ status: "duplicate" }`; a different-quantity same-day delivery inserts (dedup key includes the normalized shares component); nonzero price returns an error and the bridge is never called; missing `portfolio_id` returns an error and the bridge is never called; `portfolio_id` is passed through as `_portfolio_id` and `PP_OFFSET_MAP` is NOT consulted for DeliveryInbound; shares 4e-9 returns an error (M1, JS mirror). Backward-compat pin — `tests/dedup.test.js`: `computeHash('2026-06-01', 10000, 'acct', 'sec', 'Buy')` equals the sha256 of the literal 5-field payload `'2026-06-01|10000|acct|sec|Buy'` (pinned vector proving no trailing separator is appended), and `computeHash(..., '12345678')` differs and equals the 6-field hash; plus a tools-level case that `0.123456789` and `0.12345679` produce the same dedup hash (normalized to the factorized integer). These tests must run in CI: add `tests/tools-extended.test.js` and `tests/dedup.test.js` to the `portfolio-tracker-unit` vitest command in `.github/workflows/test.yml` and to `RENDERER_TESTS` in `tests/ci-gating.test.js` (the guard pins the list; update it in the same change). Before adding them, confirm both files are green on base (run the two files against the base commit first; if either is red on base, fix the base failure as its own issue and do NOT add a red file to the gating list).

JS — `tests/mcp-server.test.js` (`describe("MCP Server — portfolio_insert_transaction ...")`, `:86`): the enum accepts `DeliveryInbound`; pull → insert → push order preserved; insert failure returns without push; a `{ status: "duplicate" }` insert returns WITHOUT pushing to OneDrive; DeliveryInbound without `portfolio_id` is rejected before the pull.

Existing behaviour pins: the Buy/Sell insert tests in `PpClientTest.java` (`:1377-1530`), the `tools-extended.test.js` insert cases (`:376-527`), and the `mcp-server.test.js` pull/insert/push order test (`:179-194`) are re-run, not assumed. No existing test is edited except by addition.

## Spike (post-approval, pre-RED, scratch only, never committed)

Prove the one load-bearing model assumption outside the repo: build a disposable PP fixture (one account, one security, one portfolio), insert a zero-amount `DELIVERY_INBOUND` via the new branch shape, `save`, reload with a fresh `PpClient`, and read it back — using the shaded-jar route (`mvn package` + JUnitCore), never `mvn test`, and in the same save format production uses (synthetic password when production is encrypted). If save/reload rejects a zero amount or drops the cross-entry-less transaction, the plan is revised and re-reviewed — the spike never becomes justification for a claim the plan did not make.

## Review routing

This touches finance records (PP transaction writes). Per BOARD.md and the issue, the review-clean plan goes to Claude for independent review before build; the build PR then follows the normal flow (Muse first review via subagent, Claude review via board issue when ready, CI green on the head).

## Revision history

- Rev 1 (hash b0f33db4d55e15ebae276620b64a790712e1d7b8f59abd10facc728c7d9b00f5, head 5319874): first review-clean plan. Claude reviewed 2026-12-06 and returned REQUEST CHANGES (2 High, 2 Medium).
- Rev 2 (this revision): addresses all of Claude's must-change items — H1 gating shaded-jar save/reload round-trip in production's save format; H2 explicit `portfolio_id` required in all three layers with `findPortfolio`, no fallback; M1 factorized-share validation in Java and JS; Low items (normalized dedup key, no-override hard-reject note, BUY-only avg cost, base-green check before gating the JS test files) into the README limitations; Nit (duplicate still pushes unchanged file) addressed by skipping the push on duplicate; Hermes non-zero-basis/provisional-marker work split to a follow-up issue, #111 stays zero-cost only; M2 retry-loss case documented now, fix in a follow-up. Goes back to Claude for a short re-review; do not build until re-reviewed.

## Risks

- PP desktop may display a zero-cost delivery with a 0 purchase value and no cost basis — expected, that is what zero cost means; the README states it.
- `Values.Share.factorize` rounds quantities past 8 decimals; a staking reward of 0.123456789 becomes 0.12345679. Documented limitation, not silently fixed. A quantity that rounds to 0 shares is rejected (M1).
- The JS dedup journal is append-only by hash: the shares component is appended only when non-empty, so the payload — and the hash — of every pre-upgrade entry is byte-identical and keeps matching; no re-insert risk for existing transactions. The backward-compat test pins this.
- Retry-loss (M2, pre-existing): dedup `record` runs after insert but before the OneDrive push; if the push fails and a later pull overwrites the local file, a retry returns `{ status: "duplicate" }` and the delivery is lost. Documented in the README now; the fix (record only after a successful push, or re-check the file before returning duplicate) is a follow-up, not this change.

## Out of scope

- `DELIVERY_OUTBOUND`; nonzero-cost deliveries; any change to Buy/Sell/Dividend/Deposit/Withdrawal/Fee/Tax/Interest handling; any change to `importIbkr`, balance sync, OneDrive pull/push, or read paths (`dumpTransactions`, `getStatus`, holdings) — they already handle the type.
- Hermes extension (non-zero acquisition value, provisional/estimated marker, correction/reversal by UUID): split into a follow-up issue. #111 stays zero-cost only. The non-zero-value part alone is small (DELIVERY_INBOUND with amount > 0, still no cash leg), but the provisional marker plus update/reverse needs a new capability (no update/delete command exists today) with its own design, validation, tests and finance review — it is not folded into this change.
- M2 retry-loss fix (record dedup only after a successful push, or re-check before returning duplicate): follow-up; #111 documents the case only.
- No production portfolio mutation, no live transaction, no deployment or restart. Production changes follow PR and CI/CD only.
- No personal holdings or account identifiers anywhere in the plan, tests, fixtures, or PR. Fixtures use synthetic securities/accounts only.

## CI evidence required at build time

`pp-cli` job (`mvn test`, gating) green on the PR head; `portfolio-tracker-unit` job (gating vitest subset, now including `tests/tools-extended.test.js` and `tests/dedup.test.js`, confirmed green on base first) green on the PR head. NEW gating step in the `pp-cli` job: `mvn package` + JUnitCore run of `PpClientDeliveryInboundPersistTest` against the shaded jar (the H1 round-trip proof); the step fails the job when the round-trip fails. Before the build, the implementer checks the live production config for the save format (is `PP_PASSWORD` set — encrypted file or not) and the persist test runs in that same format. The non-gating full `portfolio-tracker` job is reported, not relied on.
