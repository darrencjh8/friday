QUESTIONS
q: How is PR #507 undone, given main moved on since its merge commit 662d987? | a: `git revert -m 1 662d987` in a fresh worktree from current origin/main. Dockerfile is untouched since the merge (diff 662d987..425807c is empty for it) and reverts cleanly; the only post-merge changes are four added lines in `.github/workflows/test.yml` (60d625a, 425807c), far from the #507 step, so any conflict is confined there and resolved by keeping the later lines.
q: Does the revert also cover the live gateway config change made during diagnosis? | assumption: No repo change needed — the live config edit (removing computer_use from agent.disabled_toolsets) was already restored from backup on the host before this change was approved. This plan covers the repository only.
q: Why keep a new guard test instead of a pure revert? | a: dev-loop requires a reproduction that fails at base and passes at HEAD; `test_cua_windows_pipe_absent.py` asserts the patch file, fixture, old test, Dockerfile wiring, and CI step are all absent. It stays as a small regression guard.

# Plan: revert PR #507 windows named-pipe cua backport (friday #504)

## Problem (verified live, 2026-12-11)

PR #507 merged and deployed, but live capture never reached the patched code:

- Fresh friday desktop sessions report `computer_use is not available in this
  execution context` at tool-describe time; a direct native call is refused the
  same way. The tool is absent from those sessions' tool lists.
- Removing `computer_use` from `agent.disabled_toolsets` in the live gateway
  config (approved live edit, 2026-12-11) did not restore it for desktop
  sessions: the local/desktop composite toolsets do not carry it, while
  cli/api_server do.
- The patched backend code itself is verified present in the deployed image,
  so the failure is session tool availability, upstream of the patch. Fixing
  that is a separate effort the owner declined to continue here; the owner
  chose a full undo in chat on 2026-12-11.

## Goal

Repository back to pre-#507 state for this change: no patch file, no fixture,
no old test, no Dockerfile wiring, no CI step, no plan doc from #507. The
image builds pristine pinned upstream again.

## Approach

1. `git revert -m 1 662d987` (the #507 merge commit) on a branch from current
   origin/main (`425807c`). Dockerfile reverts cleanly; any conflict is
   confined to `.github/workflows/test.yml`, resolved by keeping the four
   post-#507 lines (60d625a, 425807c) and removing only the #507 step.
2. Add `modules/hermes/tests/test_cua_windows_pipe_absent.py`: asserts patch
   file, old test, fixture, and the #507 plan doc are absent, the Dockerfile
   has no `patch-cua-device-windows-pipe` wiring, and CI has no
   `test_cua_device_windows_pipe_patch` step. RED at base recorded via dev-loop
   repro (exit 1 at `425807c`); green after the revert. In `test.yml`, replace
   the removed #507 step with a step running this guard test, so the guard
   actually executes in CI (hermes tests are individually enumerated there).
3. No other files change beyond that one CI step replacement. In particular the baked
   `modules/hermes/config.yaml` is untouched (its disabled_toolsets entry is
   long-standing operator intent, unrelated to #507).

## Verification

- Repro: guard test fails at base, passes at HEAD (dev-loop mutation command).
- Existing patch tests (stale-open-webhook, session-caps, slack fallback, mcp
  refresh, mnemosyne cron readonly) still pass; the reverted test file is gone.
- Image: `docker build modules/hermes` succeeds without the patch step.
- CI on the exact PR head: all checks green, then muse board review, merge.
- Deploy: existing CI deploy to friday-laptop. Post-deploy read-only check:
  `grep -n pipe /opt/hermes/tools/computer_use/cua_backend_device.py` returns
  no named-pipe branch, and live config still has computer_use under
  agent.disabled_toolsets (restored before this change).

## Rollback

Revert the revert commit (`git revert` of this change's merge) to restore the
#507 patch exactly as merged.

## Risks

- Revert conflicts where main moved (Dockerfile, test.yml): handled by hand,
  verified by docker build + full CI.
- A future pin bump containing upstream PR #166262 remains the real fix path;
  nothing here blocks it (this revert removes the interim patch only).
