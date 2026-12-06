QUESTIONS
q: Does the fix build on the #111 branch, or on main? | a: the BUILD branches from origin/main AFTER #111 merges — never from fix/111-inbound-delivery and never from this plan branch. The plan itself is written against fix/111-inbound-delivery@ec39839 because the code it touches does not exist on main yet (see Dependency below). If #111 changes first (re-review revision, rebase onto newer main, or the push-route decision), the build re-verifies every cited file:line at build start; if the DeliveryInbound dedup surface changed materially (different key shape, different test files, different routing), the plan is revised and re-reviewed before build.
q: Which portfolio value goes in the key — raw args.portfolio_id or the resolved args._portfolio_id? | a: the resolved args._portfolio_id, the value actually passed to the bridge. For DeliveryInbound it equals the required args.portfolio_id (tools.js:644), validated non-empty before the dedup check, so the key can never silently fall back to an empty component.
q: 7th computeHash parameter, or fold the portfolio into the shares component? | a: a 7th optional parameter, appended only when non-empty — the same pattern #111 used for shares. Folding it into the shares component would be a 1-line diff but overloads the shares parameter's meaning inside a finance duplicate key; explicit beats clever here.
q: Does the Java layer need a change? | a: no. isPotentialDuplicateAgainst already iterates only the selected portfolio's transactions (PpClient.java:1212-1217); a direct CLI insert to a second portfolio already succeeds. The bug is JS-only.
q: Does the MCP layer (mcp-server.js) need a change? | a: no. portfolio_insert_transaction delegates to insert_pp_transaction and already sets args._portfolio_id for DeliveryInbound (mcp-server.js:342-345); the dedup check lives in tools.js alone.
q: Does the check_duplicate tool need portfolio/shares parameters? | assumption: no, out of scope. It is a read-only probe that already cannot match shares-keyed DeliveryInbound entries (it passes no shares component, tools.js:775); adding portfolio there would not change any guard behaviour. Documented as a limitation instead.
q: New test file, or the existing files? | a: the existing gating files (tests/tools-extended.test.js, tests/dedup.test.js) — they are already in the gating vitest list via #111, so this change needs no workflow edit and no new gating step. The RED-control tests are committed on this plan branch (d292c71) so the driver's reproduction can stage them at base.
q: Is any hash migration needed for pre-upgrade DeliveryInbound entries? | a: no. No pre-upgrade DeliveryInbound entries exist — #111 is unmerged, so no journal anywhere holds a DeliveryInbound hash. Other types keep byte-identical hashes because the portfolio component is appended only when non-empty.

## Intent

Scope the JS dedup key for `insert_pp_transaction` to the resolved portfolio for `DeliveryInbound` only, so an identical zero-cost delivery to a second portfolio inserts instead of being falsely rejected as a duplicate. Nothing else changes: same key, same guard, same duplicate rule within one portfolio. Tracked by friday-persona #118; follow-up to #111.

## Dependency — read first

- #111 (zero-cost PP DELIVERY_INBOUND) is NOT merged. Its build branch `fix/111-inbound-delivery` (head `ec39839f758c063df2541903fab32c6267abfbe4`) is unpushed — its push is blocked on a GitHub App workflows permission (see #111). All file:line citations below are against that head, read live from the `friday-persona-111-build-worktree`; this plan branch (`plan/118-delivery-dedup-portfolio`) is based on it for the same reason.
- The BUILD branch for #118 is created from `origin/main` AFTER #111 merges. It must NOT be based on `fix/111-inbound-delivery` or on this plan branch. At build start, re-verify every cited line against the post-merge tree; if the DeliveryInbound dedup surface changed materially, revise this plan and re-review before building. If #111 is reworked to avoid its workflow edit, the dedup code is orthogonal (this change touches no workflow file), so the build proceeds after re-verification.
- No workflow change is needed for #118: `tests/tools-extended.test.js` and `tests/dedup.test.js` are already in the gating `portfolio-tracker-unit` vitest list (`.github/workflows/test.yml:71`, via #111) and in `RENDERER_TESTS` (`tests/ci-gating.test.js`). No new test file, no new gating step.

## Current behaviour (measured at `ec39839`)

- `src/dedup.js:17` `computeHash(date, amountCents, accountId, securityId = '', txnType = '', shares = '')` builds the payload `${date}|${amountCents}|${accountId}|${securityId}|${txnType}`, appending `|${shares}` only when shares is non-empty. No portfolio component exists anywhere in the key. `DedupJournal.check` (`:52`) and `record` (`:61`) thread the same 6 parameters; `bulkSeed` (`:84`) calls `computeHash` without shares.
- `src/tools.js:637-650` `insert_pp_transaction`: for `DeliveryInbound`, `portfolio_id` is required and stored as the resolved `args._portfolio_id = args.portfolio_id` (`:644`); the explicit-portfolio rule and the zero-cost / factorized-share validations run BEFORE the dedup check. `amountCents` is 0 for this type (`:672`).
- The dedup check (`:683-691`) and record (`:708-714`) pass a normalized shares component (`:681-682`, `String(Math.round(args.shares * 1e8))` — the factorized integer PP stores) for DeliveryInbound only, `""` for every other type. Neither call passes any portfolio value, although `args._portfolio_id` is resolved just above the check and is passed to the bridge (`:704`) as `portfolioId`.
- Java already scopes per portfolio: `PpClient.insertTransaction` builds the `PortfolioTransaction`, then `isPotentialDuplicateAgainst(pt, selected)` (`PpClient.java:308`) iterates only `selected.getTransactions()` (`:1212-1217`). A direct CLI insert of the same delivery into a second portfolio succeeds; only the JS layer rejects it.
- `src/mcp-server.js:342-345` sets `args._portfolio_id` for DeliveryInbound and delegates the insert (and its dedup check) to `insert_pp_transaction`; no dedup logic lives in the MCP layer.

## Reproduction (recorded, not asserted)

- The driver-recorded run (`loop.py repro` at base `4e36ae7`, origin/main) exited 1 (`1 failed | 96 skipped`) but did NOT demonstrate the duplicate: the local default node is v24.22.1 (NODE_MODULE_VERSION 137) while the vendored `better-sqlite3` binding in the #111 build worktree's `node_modules` was compiled for node 22 (127), so `new DedupJournal` threw in its constructor before any insert ran. The first draft of this plan misdescribed that run as a duplicate failure; review round 1 caught the error (finding M2).
- The same control re-run manually under node 22 (`PATH=/home/hatch/workspace/node22/bin:$PATH` — the node CI uses, and the node the #111 build ran its JS tests with) fails for the right reason: the second insert returns `{status: "duplicate", reason: "Duplicate transaction already recorded"}` instead of `{status: "inserted"}` (`tools-extended.test.js:584`). Output: `1 failed | 96 skipped`. The two inserts differ ONLY in `portfolio_id`, so this proves the key does not distinguish portfolios. The build's tests-gate mutation control MUST run under node 22 (same PATH prefix the #111 build used) or the RED half errors on the native module instead of failing on the duplicate.
- The same defect was observed in the #111 review round 1 (finding M1): same security, account, date and shares into portfolio A (succeeds, dedup recorded), then portfolio B — `tools.js` returns `{status: "duplicate"}` without calling the bridge, though a direct CLI insert would succeed. No override exists: notes do not affect the hash.

## Target design

### 1. `src/dedup.js` — optional 7th `portfolioId` parameter

```js
export function computeHash(date, amountCents, accountId, securityId = '', txnType = '', shares = '', portfolioId = '') {
  let payload = `${date}|${amountCents}|${accountId}|${securityId || ''}|${txnType}`;
  if (shares !== '') payload += `|${shares}`;
  if (portfolioId !== '') payload += `|${portfolioId}`;
  return createHash('sha256').update(payload).digest('hex');
}
```

- Thread `portfolioId = ''` through `DedupJournal.check(..., shares = '', portfolioId = '')` and `record(..., shares = '', portfolioId = '')`, passing it to `computeHash`. `bulkSeed` is unchanged — it seeds pre-upgrade records and never carries a portfolio; it keeps calling `computeHash` without the new parameter.
- Payload shape for a DeliveryInbound entry becomes `date|0|accountId|securityId|DeliveryInbound|<factorizedShares>|<portfolioId>`. Portfolio ids are PP UUIDs, which contain no `|`, so no payload ambiguity. Every other type passes `''`, so its payload — and hash — is byte-identical to today; the existing 5-field and 6-field pins keep passing unchanged.

### 2. `src/tools.js` — pass the resolved portfolio id for DeliveryInbound only

- In the `insert_pp_transaction` handler, compute one portfolio component next to `sharesComponent` (`:681-682`): `const portfolioComponent = args.type === "DeliveryInbound" ? (args._portfolio_id || "") : "";` and pass it as the 7th argument in BOTH the `check` (`:683`) and the `record` (`:708`) calls. One variable, two call sites — the check and the record can never disagree.
- Use `args._portfolio_id`, not raw `args.portfolio_id`: it is the resolved value actually handed to the bridge, and for DeliveryInbound it is validated non-empty before the dedup check (`:641-645`), so an empty component can only mean "not a delivery".
- No other `tools.js` change: no schema change (`portfolio_id` is already required for DeliveryInbound), no amount change (still 0), no validation change, no `check_duplicate` change (see Questions — documented limitation).

### 3. No Java, MCP, schema, or workflow change

- Java: `isPotentialDuplicateAgainst` already scopes per portfolio. MCP: delegates to `insert_pp_transaction`. Schema: `portfolio_id` already exists and is already required for this type. Workflow: the touched test files are already gating (see Dependency).

### 4. Docs — `modules/portfolio-tracker/README.md`

One short addition to the existing DeliveryInbound section: the duplicate scope is per portfolio for deliveries — the same delivery to a second portfolio inserts; an identical repeat in the same portfolio is still rejected as a duplicate. Plus one line noting `check_duplicate` does not take a portfolio (or shares) and therefore cannot confirm or deny a DeliveryInbound duplicate — use the insert path's `{status: "duplicate"}` result instead.

## Tests (RED first, per the approved plan; names are the test ids)

The tools-level case is already written as the RED control (commit `d292c71` on this plan branch); the journal-level cases are written at build time, before the production change, and must fail the same way at base.

JS — `tests/tools-extended.test.js` (`describe("insert_pp_transaction")`, DeliveryInbound block at `:523`):

- `inserts the same delivery into two portfolios` — insert `deliveryArgs()` (portfolio-uuid-1), then `deliveryArgs({ portfolio_id: "portfolio-uuid-2" })`; expect `{status: "inserted"}` and the bridge called twice. (Already committed as the RED control; fails at base with `{status: "duplicate"}`.)
- No new same-portfolio test is needed: `rejects an identical repeat as duplicate` (`:540`) already pins that an identical repeat in the same portfolio is rejected and the bridge is called once. It is re-run, not assumed.

JS — `tests/dedup.test.js`:

- `computeHash > appends the portfolio component only when non-empty` — `computeHash(..., "12345678", "portfolio-uuid-1")` differs from the 6-field hash and equals the sha256 of the literal 7-field payload `'2026-06-01|0|acct|sec|DeliveryInbound|12345678|portfolio-uuid-1'`; empty portfolio keeps the 6-field hash exactly. (Committed on this plan branch alongside the RED control.)
- `DedupJournal > check > distinguishes same-day deliveries by portfolio` — record with portfolio-uuid-1, check with portfolio-uuid-1 is true, with portfolio-uuid-2 is false, with no portfolio is false. (Committed on this plan branch alongside the RED control.)

Existing behaviour pins (re-run, not assumed): the `computeHash` 5-field backward-compat pin and the shares-component pin in `dedup.test.js`; the DeliveryInbound cases in `tools-extended.test.js:523-640` (zero-cost insert, identical repeat duplicate, different-quantity inserts, 0.123456789/0.12345679 same, nonzero price/fees rejected, missing portfolio_id rejected, PP_OFFSET_MAP not consulted); the `mcp-server.test.js` pull → insert → push order test. No existing test is edited except by addition.

## CI evidence required at build time

`portfolio-tracker-unit` job (gating vitest subset, already including `tests/tools-extended.test.js` and `tests/dedup.test.js`) green on the PR head. The `pp-cli` job (`mvn test`, gating) is unaffected by this change (no Java touched) and is still reported green on the head as a sanity check. No workflow edit, no new gating step. The non-gating full `portfolio-tracker` job is reported, not relied on. The JS mutation control at build time runs under node 22 (`PATH=/home/hatch/workspace/node22/bin:$PATH`, as the #111 build did) — the default local node (v24) cannot load the vendored `better-sqlite3` binding (see Reproduction).

## Review routing

This touches finance-record duplicate protection, and Claude reviewed the dedup design in #111 — so per BOARD.md and the issue, the review-clean plan goes to Claude for a short independent re-review before build; the build PR then follows the normal flow (Muse first review via subagent, Claude review via board issue when ready, CI green on the head).

## Revision history

- Rev 1 (hash `72a3c6094bc8c93e382b492e80ebddb12ed7ab68f6896dc9cadf1ae5cf94c618`, head `d9919e0`): first review-clean plan. Review round 1: APPROVE, 0 Critical/High, 2 Medium (M1, M2).
- Rev 2 (this revision): corrects the Reproduction paragraph per round-1 finding M2 — the driver-recorded run errored on the `better-sqlite3` native module under node 24 and never demonstrated the duplicate; the duplicate outcome is now evidenced by a manual re-run of the same control under node 22, plus the node-22 requirement for the build's mutation control. M1 (Target design §2 "7th argument in BOTH" — record takes portfolioId 8th) is NOT edited per the standing Medium rule; it stays accepted-risk onto #118 with the correction in its resolution note, and §1 threading is authoritative. Goes back for a fresh review round; do not build until re-reviewed.

## Risks

- The dedup journal is append-only by hash: the portfolio component is appended only when non-empty, so the payload — and the hash — of every pre-upgrade entry is byte-identical and keeps matching. No re-insert risk for existing transactions; the 5-field and 6-field pins prove it.
- No pre-upgrade DeliveryInbound entries exist (#111 unmerged), so adding a 7th component to the DeliveryInbound key migrates nothing and orphans nothing.
- A second portfolio receiving the same delivery is now a distinct journal entry, which is the intended behaviour — the Java layer already treats it as distinct. An identical repeat within one portfolio still collides and is still rejected; the existing test pins that.

## Out of scope

- Any change to the zero-cost rule, the explicit-`portfolio_id` requirement, or the Java duplicate scope.
- `DELIVERY_OUTBOUND`; nonzero-cost deliveries; any change to Buy/Sell/Dividend/Deposit/Withdrawal/Fee/Tax/Interest handling; any change to `importIbkr`, balance sync, OneDrive pull/push, or read paths.
- The M2 retry-loss case (dedup `record` runs after insert but before the OneDrive push): pre-existing, documented in #111, fix in a follow-up, not this change.
- `check_duplicate` extension (see Questions): documented as a limitation, not built.
- Hermes non-zero-basis / provisional-marker / correction work: separate follow-up issue, not this change.
- No production portfolio mutation, no live transaction, no deployment or restart. Production changes follow PR and CI/CD only.
- No personal holdings or account identifiers anywhere in the plan, tests, fixtures, or PR. Fixtures use synthetic securities/accounts/portfolios only.
