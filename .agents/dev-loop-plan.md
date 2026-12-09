QUESTIONS
q: Can a manual-refresh pull clobber Friday writes not yet pushed to OneDrive? | a: No, provided all four guards land together: (1) mutating bridge wrappers await their Java command so the write lock is held until the write finishes, and dirty is set on every mutating command outcome (success, non-zero exit, timeout, spawn error — unknown file state means dirty); (2) bridge pull/push/getStatus take the same lock, dirty is module-level beside the lock, and pull skips while dirty; (3) every pull/push caller (REST tools, MCP server, sync-all) routes through the bridge when one is configured; (4) sync-all aborts on a skipped or errored pull instead of pushing the local file over OneDrive. Corruption-recovery pull inside _runCommand is the one deliberate exemption (local file already judged corrupt; see Approach 2).
q: Should background/stale rebuilds also pull from OneDrive? | assumption: No — manual refresh only. The daily 14:30 sync-all remains the safety net. Background rebuilds do gain serialization: _do_rebuild takes _fetch_lock for the whole fetch+build+swap, so a background rebuild can no longer overwrite a newer manual-refresh model (or regress last-fetch).
q: Does a pp-pull REST route already exist? | a: Yes — POST /tools/pp-pull (alias for pp-pull in portfolio-tracker index.js), already used by Friday chat workflows.

# Plan: net worth manual refresh pulls PP file before reading

## Problem (verified in production, 2026-12-09)

After updating quotes in Portfolio Performance desktop and saving (file syncs
via OneDrive), the net worth app still showed old prices:

- `pp-status` reads Friday's local PP XML copy and never pulls OneDrive first.
  Pull happens only in `pp-sync-all` (daily 14:30 cron, manual sync).
- A forced sync pulled the updated file at 20:38, but the net worth model
  built at 20:37 was still served from the 600s stale-while-revalidate cache.
- The frontend reload button already sends `?refresh=1`, but refresh only
  re-reads the same local file — it never pulls.

Result: after a desktop quote update, data can stay stale up to ~24h
(next daily pull) plus up to 10 min of cache.

## Goal

One tap on the existing net worth reload button = pull latest PP file from
OneDrive, then rebuild. No Friday chat sync needed after desktop updates.
Background rebuilds, Actual reads, and PP desktop are unchanged. The daily
sync-all is unchanged when the local file is clean, and fails closed (abort,
surfaced error, no push) when it is dirty — see H3 guard in Approach 3.

## Approach

### 1. Net worth server (`modules/hermes/scripts/networth-server.py`)

- New `PP_PULL_URL` from env `NETWORTH_PP_PULL_URL`, default
  `http://portfolio-tracker:8081/tools/pp-pull` (mirrors `PP_STATUS_URL`).
- New `pp_pull_fresh()` — the single containment layer for the pull call.
  It calls `_get_json(PP_PULL_URL, b"{}")` inside try/except and returns
  `None` (proceed fresh) or an error string:
  - dict with `status` in (`ok`, `skipped`) and no `error` key → `None`.
    `skipped` means the tracker skipped download because its local file has
    unpushed writes; the local file is the newer copy, so it is not an error.
  - exception, non-dict payload, missing/unknown `status`, `status: error`,
    or any `error` payload → error string (exception type / status / detail,
    truncated). Never raises.
- `_do_rebuild(now, raw=None, pull_pp=False)`: when `pull_pp` and `raw is
  None`, call `pp_pull_fresh()` BEFORE `fetch_sources`. Merge its error as
  `[pull_error] + fetch_errors` before BOTH gates: the merged list is what
  `_save_last_fetch` checks, what is stored as `raw[2]` in cache, and what
  `build_model` receives (so `complete` is False and no snapshot is recorded
  for a pull-failed build). Fail-open: the model still builds from the local
  file and the page shows the warning.
- Serialization (M3): `_do_rebuild` acquires `_fetch_lock` for the whole
  fetch+build+cache-swap whenever it runs (raw given or not, lock is cheap).
  Remove the outer `with _fetch_lock` in `current_model`'s cold path (it
  would deadlock against the inner lock). To preserve the cold-path
  single-flight contract (`test_cold_requests_share_one_fetch`, unmodified):
  `_do_rebuild` gains `reuse_cached=False`; the cold path calls
  `_do_rebuild(now, reuse_cached=True)`, and after acquiring `_fetch_lock`
  `_do_rebuild` rechecks `_cache["body"]` under `_lock` and returns it
  without fetching when set. Refresh/background pass False. Raw-reuse
  callers (settings POST, warm start): after acquiring the lock,
  `_do_rebuild` re-reads `_cache["raw"]`; when the caller-supplied raw is
  not the current cached raw object, it uses the current one, so a settings
  build captured before an in-flight refresh cannot regress the cache.
  Background thread and manual refresh serialize: whichever runs second
  re-fetches after the first finishes, so a pre-pull background model can
  never overwrite a post-pull refresh model, and `last-fetch` cannot regress.
- `current_model(refresh=True)` passes `pull_pp=True`. Background rebuild,
  warm start, and settings-change raw reuse pass False (unchanged).

### 2. Bridge (`modules/portfolio-tracker/src/java_bridge.js`, `src/onedrive.js`)

- Dirty flag is module-level (`let ppDirty = false`) beside the module-level
  `writeLock`, not per-instance, so any bridge instance in the process
  shares the guard with the lock that serializes file access.
- Lock lifetime fix (H2): the four mutating wrappers (`insertTransaction`,
  `updateDelivery`, `reverseDelivery`, `updateBalance`) change
  `return this._runCommand(...)` to `return await this._runCommand(...)` so
  the existing write lock is actually held until the Java process finishes.
  `importIbkr` already awaits.
- Dirty marking inside `_runCommand`: command names `insert`, `balance`,
  `update-delivery`, `reverse-delivery`, `import` are mutating. For a
  mutating command set `ppDirty = true` on EVERY close outcome (success,
  non-zero exit, timeout kill — the file may already have been written) and
  on spawn `error`; only a successful pull, push, or recovery download
  clears it. Because wrappers now await, dirty is set before lock release
  on the success path and before the rejection propagates on failure paths.
- Corruption recovery (`_syncFromOneDrive`, called from inside `_runCommand`
  retry): deliberate exemption from the dirty guard — it only runs after the
  local file failed to parse/decrypt, so the local copy is already unusable.
  It does not take the write lock (callers may already hold it; the lock is
  non-reentrant). On successful recovery download it clears `ppDirty`; a
  mutating retry then sets it again on its close outcome.
- `pull()`: acquire the write lock; if `ppDirty`, return
  `{status: "skipped", detail: "local-dirty"}` without downloading;
  on successful download clear `ppDirty`. Release in finally.
- `push()`: acquire the write lock; clear `ppDirty` only on successful
  upload — a failed push leaves dirty set so a later pull still skips.
- `getStatus()`: acquire the write lock for the status run, so a status read
  cannot race a pull/write/push on the same bridge instance.
- `onedrive.js` `pullFromOneDrive`: write to `${ppXmlPath}.tmp` in the same
  directory then `renameSync` over the destination (renameSync already
  imported), so even a reader outside the bridge lock never sees a partial
  file.
- ponytail: dirty is in-memory; a tracker restart between a Friday write and
  its push resets the guard. Writes are pushed by the same workflow seconds
  later. Ceiling accepted and commented in code.

### 3. Tracker callers (`src/tools.js`, `src/mcp-server.js`)

- REST `pp-pull` / `pp-push` cases: when `this._ppBridge` exists, call
  `bridge.pull()` / `bridge.push()` and return their `{status, detail}`
  verbatim (including `skipped`). Direct `pullFromOneDrive()` /
  `pushToOneDrive()` only as the no-bridge fallback, mapping
  `{success, error}` to `{status, detail}` as today.
- MCP server (H1): add local `pullPP()` / `pushPP()` helpers —
  `registry._ppBridge ? bridge.pull()/push() : direct OneDrive call`,
  normalizing both to `{status, detail}`. Route through them:
  `portfolio_onedrive_pull`, `portfolio_onedrive_push`,
  `portfolio_insert_transaction` (pull leg + push leg), and
  `portfolio_correct_delivery` (pull leg + push leg).
  Skipped handling in the workflows: a `skipped` pull proceeds — insert/
  correct runs on the local dirty file, then the bridge push clears dirty.
  The duplicate-insert early return still skips push (file unmodified by
  that insert; any earlier dirty write remains pending and visible via the
  `pull: skipped` record in the result).
- Sync-all dirty abort (H3): in `_computeSyncAll`, if the pull leg returns
  `status: "skipped"` (dirty) OR `status: "error"` (download failed —
  replacing the old continue-on-local behavior, which could push a stale
  local file over a newer OneDrive save), abort immediately — before IBKR
  flex pull/import, balance updates, taxonomy export, and push. Return the
  same early-error shape as the sync-targets failure: top-level `error`
  naming the cause, `pull: {status: "error", detail: ...}` (skipped:
  "pull skipped: local PP file has unpushed Friday writes (dirty); sync
  aborted, nothing pushed"; error: the pull error detail with "; sync
  aborted, nothing pushed"), remaining legs null/empty. Existing surfaces
  then fail loud with no script change: `portfolio-sync.sh` FAILED grep
  matches `pull: error (`, MCP `formatSyncResult` warns on
  `status: error`. The local file is left untouched for an
  operator/Friday to push or inspect. Clean-path daily sync (pull ok) is
  unchanged.
- REST `pp-pull`/`pp-push` cases log `{event: "pp-pull"|"pp-push", result}`
  mirroring sync-all, so the rollout verification log line exists.

## Out of scope

- No change to `CACHE_SECONDS`, cron schedule (daily sync stays; it aborts
  only on skipped/errored pull), Actual reads, FX sources, or the frontend. The reload
  button already sends `?refresh=1`.
- No pull on background rebuilds or plain `pp-status` calls.
- No live quote fetching. Prices are still the stored prices in the PP file;
  desktop Update quotes + save remains the price source.
- Bridge read methods other than `getStatus` (`getAccounts`, `querySecurity`,
  etc.) do not take the lock; the atomic download rename covers partial-file
  reads for them.

## Tests (RED first, named ids)

Exact CI commands (`.github/workflows/test.yml`): line 71 vitest list
(includes `java_bridge.test.js`, `tools-extended.test.js`, `mcp-server.test.js`,
`onedrive.test.js`) and line 163 `python -m unittest discover -s modules/tests`.
Locally, the throwaway-worktree mutation command needs a `node_modules`
symlink into `modules/portfolio-tracker/` before vitest (dev-loop rule);
the Python suite is stdlib-only.

Python, `modules/tests/test_networth_server.py`, new class
`PpPullOnRefreshTests` (temp HISTORY/LAST_FETCH like existing SWR tests):

- Helper layer, stubbing `_get_json` only: `test_pull_fresh_ok_and_skipped`
  (both return None), `test_pull_fresh_error_status` /
  `test_pull_fresh_error_payload`, `test_pull_fresh_exception_fails_open`,
  `test_pull_fresh_malformed_payloads` (non-dict, `{}`, unknown status →
  error string, never raises).
- Wiring layer, stubbing `pp_pull_fresh`: `test_refresh_pulls_pp_before_status`
  (call order pull→status via shared recorder; pull ok adds no error),
  `test_pull_failure_marks_build_incomplete` (pull error → model
  `complete is False`, HISTORY bytes unchanged, LAST_FETCH unchanged, local
  PP status still in model), `test_pull_skipped_dirty_is_not_an_error`,
  `test_background_rebuild_does_not_pull`.
- Interleaving (M3): `test_refresh_not_overwritten_by_background` — first
  `fetch_sources` call blocks on an event; start background rebuild, then
  refresh in a thread, release; final cache body/raw is the refresh build
  (pull called once, total from the second fetch).
- Existing `SWRTests.setUp` stubs `pp_pull_fresh` to a no-op recorder so
  refresh tests stay hermetic (no network).
  `test_cold_requests_share_one_fetch` must pass unmodified (the
  `reuse_cached` recheck preserves single-flight).

JS, `modules/portfolio-tracker/tests/java_bridge.test.js`:

- `skips pull while local writes are unpushed` — successful `updateBalance`
  (mock spawn resolves) → `pull()` returns skipped,
  `pullFromOneDrive` not called.
- `in-flight mutation blocks pull until write completes` — delayed-spawn
  mutation pending → `pull()` does not call `pullFromOneDrive` until the
  mutation resolves, then returns skipped.
- `pulls again after push clears dirty` — mutation → `push()` ok →
  `pull()` downloads.
- `skipped pull does not clear dirty` — two consecutive pulls while dirty
  both skip (replaces the previous vacuous pull-clears-dirty case).
- `rejected mutation still marks dirty` — mutating command spawn exits
  non-zero (or times out) → `pull()` returns skipped, direct download not
  called.
- `getStatus waits for in-flight mutation` — delayed-spawn mutation
  pending → `getStatus()` does not spawn its Java process until the
  mutation resolves.
- `failed push keeps dirty` — mutation → `push()` reports error → `pull()`
  still skipped.

JS, `modules/portfolio-tracker/tests/tools-extended.test.js` (update existing
`pp-pull`/`pp-push` describes at :261-313 for bridge routing):

- bridge present: `pp-pull` returns bridge result verbatim incl. `skipped`,
  direct `pullFromOneDrive` not called; bridge error maps to
  `{status: "error", detail}`.
- bridge present: `pp-push` calls `bridge.push`, direct not called.
- no bridge: existing direct fallback tests retained unchanged.
- sync-all dirty abort: mock bridge `pull()` → `{status: "skipped"}` →
  `pp-sync-all` result has top-level `error`, `pull.status === "error"`,
  and flex import / balance update / push mocks were never called.
- sync-all pull-error abort: mock bridge `pull()` → `{status: "error"}` →
  same abort shape, flex/balance/push mocks never called.

JS, `modules/portfolio-tracker/tests/mcp-server.test.js`: new
handler-capture harness — wrap `server.tool` to capture callbacks by name,
invoke the real handlers from `createMcpServer` against a stub registry
(mock `executeTool` + mock `_ppBridge`). Existing inline-simulation tests
stay as-is; the new tests must reach production handlers so they fail at
base:

- `portfolio_onedrive_pull` with bridge present calls `bridge.pull`
  (direct mock not called), result shape `{status: "ok", detail}` pinned;
  without bridge falls back to direct with the same normalized shape.
- `portfolio_onedrive_push` routing: bridge `push` called when present,
  direct fallback otherwise, normalized shape pinned.
- `portfolio_insert_transaction` with bridge pull `skipped` still inserts
  and pushes via bridge (result records pull skipped, push ok).
- `portfolio_insert_transaction` pull-error abort: bridge pull
  `{status: "error"}` → handler returns error, `executeTool` insert never
  called.
- `portfolio_correct_delivery` with bridge pull `skipped` still corrects
  and pushes via bridge.

JS, `modules/portfolio-tracker/tests/onedrive.test.js`: update/add assertion
for atomic write (tmp path written, `renameSync` tmp→destination).

## Rollout / verification

- Ship via PR + CI only; CI/CD deploys. No manual production commands.
- After deploy, verify read-only (approved production check): tap reload in
  the app, confirm a `pp-pull` log line in portfolio-tracker, new
  `generated_at`, and PP price dates matching a fresh `pp-status`.
- Rollback: revert the PR (behavior returns to read-local-file-on-refresh).
