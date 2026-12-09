QUESTIONS
q: Can a manual-refresh pull clobber Friday writes not yet pushed to OneDrive? | a: No — bridge dirty flag set by mutating pp-cli commands, cleared on successful push/pull; pull is skipped while dirty.
q: Should background/stale rebuilds also pull from OneDrive? | assumption: No — manual refresh only. The daily 14:30 sync-all remains the safety net, and pull-on-every-rebuild would add a Graph call to every rebuild and chat status check.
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
No change to background rebuilds, the daily sync, Actual reads, or PP desktop.

## Approach (smallest change that sits in the right place)

1. `modules/hermes/scripts/networth-server.py`
   - New `PP_PULL_URL` env `NETWORTH_PP_PULL_URL`, default
     `http://portfolio-tracker:8081/tools/pp-pull` (mirrors the existing
     `PP_STATUS_URL` pattern).
   - New `pp_pull_fresh()` helper: POST `{}` to the pull URL.
     - `status: ok` → fresh file downloaded, return None.
     - `status: skipped` (dirty guard) → local copy is newer, return None.
     - exception / `status: error` / error payload → return an error string;
       caller continues with the local file (fail-open) and the error is
       prepended to the model errors, so the page shows a warning and no
       snapshot/last-fetch is recorded for that build.
   - `_do_rebuild(now, raw=None, pull_pp=False)`; when `pull_pp` and no raw
     reuse, call `pp_pull_fresh()` before `fetch_sources`.
   - `current_model(refresh=True)` passes `pull_pp=True`. Background rebuild,
     warm start, and settings-change raw reuse pass False (unchanged).
2. `modules/portfolio-tracker/src/java_bridge.js`
   - `this._dirty = false` in constructor.
   - In `_runCommand`, after a successful mutating command
     (`insert`, `balance`, `update-delivery`, `reverse-delivery`, `import`)
     set `_dirty = true`. Read commands untouched.
   - `pull()`: take the existing write lock; if `_dirty`, return
     `{status: "skipped", detail: "local-dirty"}` without downloading;
     on successful download clear `_dirty`.
   - `push()`: clear `_dirty` on successful upload.
   - ponytail: dirty is in-memory; a tracker restart between a Friday write
     and its push resets the guard. Writes are pushed by the same workflow
     seconds later, and the daily sync-all pull has the same pre-existing
     window today, so this does not widen the risk class.
3. `modules/portfolio-tracker/src/tools.js`
   - `pp-pull` and `pp-push` cases route through the bridge when present
     (`this._ppBridge.pull()` / `.push()`) so the dirty guard applies to
     REST/MCP callers too; direct OneDrive fallback unchanged when no bridge.
   - Side effect: daily `pp-sync-all` also gets the guard — if Friday wrote
     locally and has not pushed, its pull leg now skips instead of
     clobbering, then sync proceeds on the local file and pushes at the end.

## Out of scope

- No change to `CACHE_SECONDS`, cron schedule, `pp-sync-all` steps, Actual
  reads, FX sources, or the frontend. The reload button already sends
  `?refresh=1`.
- No pull on background rebuilds or plain `pp-status` calls.
- No live quote fetching. Prices are still the stored prices in the PP file;
  desktop Update quotes + save remains the price source.

## Tests (RED first, named ids)

Python, `modules/tests/test_networth_server.py` (new class
`PpPullOnRefreshTests`, stubbing `_get_json` / `pp_pull_fresh`):

- `test_refresh_pulls_pp_before_status` — refresh path calls pull before
  `pp-status`; pull ok adds no error.
- `test_pull_failure_fails_open_with_local_status` — pull raises; status
  still read from local file; pull error present in model errors.
- `test_pull_skipped_dirty_is_not_an_error` — pull returns `skipped`;
  no error added.
- `test_background_rebuild_does_not_pull` — stale-cache background rebuild
  never calls `pp_pull_fresh`.

JS, `modules/portfolio-tracker/tests/java_bridge.test.js` (in `pull`/`push`
describes, existing mocks):

- `skips pull while local writes are unpushed` — after a successful
  `updateBalance`, `pull()` returns skipped and `pullFromOneDrive` is not
  called.
- `pulls again after push clears dirty` — after successful `push()`,
  `pull()` downloads.
- `successful pull clears dirty` — pull downloads and a second pull also
  downloads (dirty cleared, no skip).

Commands: stdlib unittest for the Python suite (no install needed in a fresh
worktree); vitest for `java_bridge.test.js` with a `node_modules` symlink
into the worktree first, per dev-loop worktree rules.

## Rollout / verification

- Ship via PR + CI only; CI/CD deploys. No manual production commands.
- After deploy, verify read-only (approved production check): tap reload in
  the app, confirm a `pp-pull` log line in portfolio-tracker, new
  `generated_at`, and PP price dates matching a fresh `pp-status`.
- Rollback: revert the PR (behavior returns to read-local-file-on-refresh).
