# Portfolio Tracker

LLM-powered agent that synchronizes investment data across Portfolio Performance, IBKR, Actual Budget, and Google Sheets. It runs as a Node.js/ESM service inside the `modules/docker-compose.yml` stack and is driven by Hermes Agent.

## Architecture

```
Hermes Agent  (Telegram, Slack, cron, IMAP)
        │                                    │
        │ MCP — Streamable HTTP              │ REST
        ▼                                    ▼
  POST/GET/DELETE /mcp                 /tools/*  (22 endpoints)
        └────────────────┬───────────────────┘
                         ▼
        Portfolio Tracker (Node.js, port 8081)
          ├─ LLM orchestrator (router auto-thinking via Responses API, DeepSeek fallback) — PDF trade confirmations only
          ├─ Java CLI bridge → pp-cli.jar → Portfolio Performance XML
          ├─ OneDrive (Microsoft Graph OAuth) pull/push
          ├─ IBKR Flex Web Service
          └─ Actual Budget API / Google Sheets
```

Hermes registers the module in `modules/hermes/config.yaml` under `mcp_servers:` as `http://portfolio-tracker:8081/mcp`. The Streamable HTTP transport is created per session in `src/mcp-server.js` and mounted in `src/index.js`; REST `/tools/*` and the IMAP handler are preserved alongside it.

## Prerequisites

- Node.js 22+ (ESM project — `"type": "module"` in `package.json`; the image uses `node:22-slim`)
- Java 17+ JRE (`pp-cli` targets Java 17 bytecode; the Docker image copies Temurin 21)
- Maven (to build `pp-cli`)
- Tesseract OCR + Poppler + qpdf (PDF processing; installed in the Docker image)
- Portfolio Performance 0.84.1 model JAR (vendored at `pp-cli/lib/`, not on Maven Central)
- DeepSeek API key (fallback LLM for PDF trade confirmations) and, for the primary route, the codex-router `LLM_BASE_URL` / `LLM_MODEL` (default `auto-thinking`) / `LLM_API_KEY` / `LLM_REASONING_EFFORT`. The router serves `auto-thinking` on the Responses API only; DeepSeek stays on Chat Completions.
- Google Cloud service account (Sheets), with `sheetsmcp.googleapis.com` and `sheets.googleapis.com` enabled in its project
- OneDrive OAuth client ID (Microsoft Graph)

Telegram/Slack bot tokens are configured on Hermes Agent, not on this module.

## Setup

### 1. Build the Java CLI

The Portfolio Performance model JAR is not on Maven Central. It is vendored at `pp-cli/lib/name.abuchen.portfolio-0.84.1.jar`; install it into local Maven, then build the CLI:

```bash
cd modules/portfolio-tracker/pp-cli
mvn install:install-file \
  -Dfile=lib/name.abuchen.portfolio-0.84.1.jar \
  -DpomFile=lib/name.abuchen.portfolio-0.84.1.pom \
  -DgroupId=name.abuchen.portfolio \
  -DartifactId=name.abuchen.portfolio \
  -Dversion=0.84.1 -Dpackaging=jar
mvn clean package
```

This produces `pp-cli/target/pp-cli.jar` (Maven `finalName` is `pp-cli`). `modules/build.sh` runs exactly this before building the portfolio-tracker image, so a manual build is only needed outside Docker/CI.

### 2. Configure Environment

```bash
cp .env.example .env
```

`guardEnv()` in `src/index.js` refuses to start when any of these are unset:

`DEEPSEEK_API_KEY`, `ACTUAL_BUDGET_URL`, `ACTUAL_BUDGET_PASSWORD`, `ACTUAL_PRIMARY_BUDGET_FILE`, `ACTUAL_SECONDARY_BUDGET_FILE`, `ONEDRIVE_CLIENT_ID`, `IBKR_FLEX_TOKEN`, `IBKR_FLEX_QUERY_ID`, `IBKR_PP_SGD_ACCOUNT`, `IBKR_PP_USD_ACCOUNT`, `GOOGLE_SERVICE_ACCOUNT_JSON`, `GOOGLE_SHEET_ID`.

Other variables from `.env.example`:

- Balance-sync mapping: `PORTFOLIO_SYNC_TARGETS_FILE` points at the private wiki page listing every target, and `WIKI_DIR` is the read-only wiki mount the daily cron reads. The page holds the account identifiers, so none live in this repository. A missing, unreadable, or invalid mapping is reported as a sync error instead of being skipped.
- `PP_XML_PATH` — default `/data/portfolio.xml`; compose sets `/data/onedrive/Portfolio/Portfolio.portfolio`
- `IMAP_HOST`, `IMAP_USERNAME`, `IMAP_PASSWORD` — PDF trade confirmations (leave empty to disable)
- `TAXONOMY_NAMES`, `TAXONOMY_SHEET_MAPPING`
- `IBKR_PP_PORTFOLIO_ACCOUNT` (optional routing account)
- `PP_PASSWORD` (encrypted PP files), `PORTFOLIO_MEMORY_PATH`, `TRANSFORMERS_CACHE`

### 3. Install Dependencies

```bash
npm install --production
```

### 4. Run

```bash
node src/index.js
```

Listens on `PORT` (default `8081`). MCP is served at `/mcp`, REST tool endpoints at `/tools/*`, and `/health` for the health check.

Or via Docker:

```bash
docker build -f docker/Dockerfile -t portfolio-tracker .
docker run -v $(pwd)/.env:/app/.env:ro \
           -v /path/to/portfolio.xml:/data/portfolio.xml \
           -v /path/to/google-service-account.json:/app/config/google-service-account.json \
           -p 8081:8081 \
           portfolio-tracker
```

OneDrive sync is handled by `pp-pull` and `pp-push` tools (Microsoft Graph API via `src/onedrive.js`), not a separate `onedrive-sync` container. These tools no longer require the Java bridge — the bridge lazy-initializes when the XML file is first downloaded.

`pp-push` uploads only over the version it downloaded. `pp-pull` stores a hash of that version in `Portfolio.portfolio.base`, and a push downloads the current OneDrive file and compares it first. If the file changed in between (for example, saved in Portfolio Performance during a sync), nothing is uploaded, the tracker's version is kept as `Portfolio.portfolio.conflict-<time>` in the same folder, and the push reports an error with `conflict: true`. The next pull takes the OneDrive version; the next sync imports the IBKR trades again, and anything entered by hand has to be entered again. This does not protect the other direction: Portfolio Performance does not notice changes on disk, so saving from a window opened before a sync still overwrites what the sync wrote.

## Telegram Commands

These commands are delivered by Hermes Agent, which calls this module's MCP tools; the module itself has no Telegram integration.

| Command | Action |
|---|---|
| `/ibkr` | Prompt to send IBKR flex query XML |
| `/sync` | Trigger Actual Budget → PP balance sync with auto OneDrive pull+push |
| `/sheet` | Trigger the taxonomy export; the sheet changes only after a tap in Dots |
| `/status` | Show recent activity |
| `/help` | Show commands |

PDF trade confirmations arrive by IMAP or Telegram upload. IBKR flex data is auto-pulled from the Flex Web Service during sync (`src/ibkr_flex.js`); a manual upload is a fallback only (`src/prompts.js`).

When the Flex query includes the `CashReport` section, each sync also compares IBKR's cash per currency with the recorded balance (`src/cash-checks.js`). A match counts as a checked balance in the net worth app; a gap is shown there and in the sync output. Without that section nothing is compared.

<!-- TODO(verify): confirm the live Hermes command set; module code exposes MCP tools and REST endpoints, not Telegram handlers. -->

## How It Works

1. **Inbound events** arrive via Hermes Agent (Telegram/Slack) or IMAP email
2. **LLM classifies** intent and extracts structured data via deterministic tools (OCR, XML parsing)
3. **Tools fetch live context** from PP (accounts, securities) and Actual Budget
4. **LLM matches** securities by ISIN/ticker, accounts by broker/currency
5. **Confirmation** is requested for multi-trade imports
6. **Java CLI** safely writes transactions to PP XML using PP's own model classes
7. **Memory** learns successful matches for future accuracy

## Inbound delivery (DeliveryInbound)

Record a staking reward, a funded purchase, or awarded shares as a genuine
Portfolio Performance `DELIVERY_INBOUND` transaction — explicit security,
portfolio, date, and fractional quantity, with no cash leg. A funded purchase
or awarded shares may carry a non-zero acquisition value and must not be
silently forced to zero cost.

MCP tool (`portfolio_insert_transaction`):

```json
{
  "account_id": "<account UUID>",
  "security_id": "<security UUID>",
  "type": "DeliveryInbound",
  "date": "2026-06-01",
  "shares": 0.12345678,
  "price": 0,
  "currency_code": "SGD",
  "portfolio_id": "<portfolio UUID>"
}
```

CLI (`pp-cli.jar insert`):

```bash
java -jar pp-cli.jar insert --file <path> --account-id <id> \
  --security-id <id> --type DeliveryInbound --date 2026-06-01 \
  --shares 0.12345678 --price 0 --currency SGD --portfolio-id <id>
```

Rules:

- `portfolio_id` is required — the delivery goes to that portfolio only.
  There is no `PP_OFFSET_MAP`, reference-account, or first-portfolio
  fallback for this type, so a delivery can never silently land in the
  wrong portfolio.
- Non-zero value is allowed: `price`, `fees`, and `taxes` are each
  non-negative, and the stored amount is `price × shares + fees + taxes`
  (PP desktop purchase semantics: gross = amount − fees − taxes =
  price × shares). A zero-cost delivery is the same formula with all
  three at 0. A fee-bearing delivery therefore stores a larger amount
  than an equivalent repo-Buy, which stores amount = price × shares —
  pre-existing Buy behaviour, out of scope.
- Currency must match the security's currency.
- Shares are PP 8-decimal fixed point: quantities round to 8 decimals, and
  a quantity that rounds to 0 shares is rejected.
- Duplicates: same security, date, and quantity is a duplicate and is
  rejected; a different quantity or a different price on the same day is a
  separate delivery. The duplicate scope is per portfolio for deliveries —
  the same delivery to a second portfolio inserts, while an identical
  repeat in the same portfolio is still rejected as a duplicate.
- `check_duplicate` takes no portfolio (or shares) and therefore cannot
  confirm or deny a DeliveryInbound duplicate — use the insert path's
  `{ status: "duplicate" }` result instead.

### Provisional (estimated) deliveries

A delivery whose units or value the broker has not confirmed yet is recorded
as provisional: pass `provisional: true` (MCP) or `--provisional` (CLI) and
the stored note is prefixed `[ESTIMATED] ` — the marker lives only in the
note, there is no new PP field. A provisional entry must not cause a second
cash deduction: like every delivery, it has no cash leg. Notes starting with
`[ESTIMATED]` are rejected unless the provisional flag is set, so a caller
cannot spoof the marker.

### Correction workflow

Once the broker confirms the actual units and value, correct the provisional
entry — never rewrite a confirmed one in place:

- **Update** a provisional delivery (`portfolio_correct_delivery` with
  `action: "update"`, or `pp-cli.jar update-delivery`): new shares/price/
  fees/taxes, optional new notes, and `--confirm` once the broker confirmed
  the values. Without `--confirm` the `[ESTIMATED]` marker is kept; with
  it the marker is dropped. Omitting `notes` keeps the existing note; a
  caller-supplied `[ESTIMATED]` prefix is stripped and re-applied once, so
  it never double-prefixes. The transaction UUID is unchanged.
- **Reverse** any delivery (`action: "reverse"`, or
  `pp-cli.jar reverse-delivery`): inserts a `DELIVERY_OUTBOUND` leg in the
  same portfolio with the same security, date, shares, and amount, noted
  `[REVERSAL of <uuid>]`. The original delivery is left untouched — both
  legs stay visible as the audit trail. A reversed delivery is closed: it
  cannot be updated or reversed again.
- Both commands require the expected security id (read it from
  `dumpTransactions` first), so a wrong entry cannot be corrected by
  mistake; `expected_shares` is an optional second check.

`querySecurity` cost basis blends deliveries with buys (PP semantics): a
delivery's amount and shares count toward `total_cost_basis` and
`avg_cost_per_share`; a zero-cost delivery dilutes the reported average
cost. Only a reversal leg unwinds the cost its inbound added — a real
outbound delivery never moves cost basis, exactly like SELL.

Limitations:

- A confirmed (non-provisional) delivery can only be undone by reversal,
  never by in-place update.
- A reversed delivery is closed: it cannot be updated or reversed again.
- Update and reverse require the expected security id (from
  `dumpTransactions`) so a wrong entry cannot be corrected by mistake;
  expected shares is an optional second check.
- Two genuine same-day deliveries with identical security/date/quantity/
  amount are still hard-rejected as duplicates with no override.
- `avg_cost_per_share` now blends deliveries with buys (PP semantics); a
  zero-cost delivery dilutes the reported average cost; a real outbound
  delivery never moves cost basis — only a reversal leg unwinds the cost
  it added.
- A fee-bearing delivery's stored amount includes its fees/taxes (PP
  desktop semantics, gross = price × shares); the repo's Buy path stores
  amount = price × shares, so the same fee-bearing purchase recorded as a
  Buy shows a lower amount and cost basis — pre-existing Buy behaviour,
  out of scope.
- The provisional marker is a note prefix, not a PP field — PP desktop
  shows it as note text. The reversal-pair cost unwind also reads the
  outbound note (`"[REVERSAL of <uuid>]"`); if that note is edited in PP
  desktop, the pair stops unwinding (shares still net to zero; cost stays).
- Retry loss (pre-existing): the JS dedup entry is recorded after a
  successful insert but before the OneDrive push; if the push fails and a
  later pull overwrites the local file, a retry returns
  `{ status: "duplicate" }` and the delivery is lost. Do not retry blindly
  after a failed push — verify with `querySecurity` / the transactions dump
  first. A push refused with `conflict: true` is the exception: its inserts
  are taken out of the journal, unless the tracker restarted in between.
  The same applies to a correction: a retried update re-applies its
  values (no duplicate pre-check), so verify first.

## Testing

```bash
npx vitest run     # or: npm test
```

The `package.json` test script is `vitest run`. The last run of `npx vitest run` in this worktree printed:

```
Test Files  22 passed | 1 skipped (23)
     Tests  404 passed | 3 skipped (407)
```

Java CLI tests (from `modules/portfolio-tracker/pp-cli`):

```bash
mvn test
```

`maven-surefire-plugin` in `pp-cli/pom.xml` excludes `PpClientUpdateBalanceTest`, `PpClientUpdateBalanceEdgeTest`, `PpClientImportIbkrTest`, and `PpClientDeliveryInboundPersistTest` due to a JAR signing conflict; the pom documents running those manually against the shaded `pp-cli.jar`. The persist test runs in both save formats (plain XML and encrypted with a synthetic password) via the `pp-cli` CI job's shaded-jar step.

## Feature Specifications

There is no `.speckit/` directory. Specifications live under `specs/` with numbered directories. The portfolio-relevant ones:

| Spec directory | Real status |
|---|---|
| `specs/003-portfolio-tracker/` | MCP server implemented. `src/mcp-server.js` implements the Streamable HTTP transport (stateful, per-session), registered at `POST/GET/DELETE /mcp` in `src/index.js`; `src/ibkr_flex.js` and `src/onedrive_oauth.js` are present. The doc headers lag: `spec.md` still reads `Status: Specified` and `tasks.md` `Status: In Progress`. |
| `specs/006-portfolio-cpf-sync/` | Specified, not implemented. `spec.md` reads `Status: NOT YET IMPLEMENTED`; no CPF parser exists in `src/`. |
| `specs/008-portfolio-poems-sync/` | Specified, not implemented. `spec.md` reads `Status: NOT YET IMPLEMENTED`; no POEMS statement parser exists in `src/` (POEMS appears only as an example string in tool descriptions). |

## Balance Formula

Balance sync formula matches PP official UI: uses `isDebit`/`isCredit` semantics and excludes portfolio accounts from double-counting.
