QUESTIONS
q: Does removing the seed block delete or re-enable the existing paused Hermes opencode-board job? | a: No. The seed block (50-seed-defaults lines 2604-2648) only appends a job when missing and only migrates script/no_agent/deliver keys when present; it never touches enabled. Removing the block leaves the existing jobs.json entry exactly as-is: paused and inert.
q: Does the Paseo pickup path depend on the seed? | a: No. Pickup runs in the Paseo schedule friday-persona-opencode-listener, which runs the existing container script /opt/data/scripts/opencode-board.py via docker exec. The script file and its tests stay untouched.
q: What changes on a fresh Hermes volume after unseeding? | a: No opencode-board job is created. That is the goal: the Paseo schedule owns board pickup, so a fresh install must not resurrect a second poller that would double-pickup ready issues.

# Plan: unseed Hermes opencode-board cron

## Problem (verified)

- `modules/hermes/50-seed-defaults` lines 2604-2648 seed the `opencode-board`
  cron job (every 10m, `opencode-board.py`, `no_agent`, deliver `dots`) into
  `/opt/data/cron/jobs.json` on container start when absent, with
  `enabled: true`.
- Board pickup migrated to Paseo: schedule `friday-persona-opencode-listener`
  (`7d79c3c4`, every 5m) runs the same deterministic script and imports
  workers into Paseo; the Hermes cron `8449ae52c2ec` is paused.
- The paused state survives reseeds while the job exists (seed never touches
  `enabled` on existing jobs), but a fresh `jobs.json` (new volume, wiped
  state) would be reseeded enabled and race the Paseo listener.

## Goal

Fresh installs of Hermes never create the `opencode-board` cron job. Nothing
else changes: the pickup script stays (Paseo runs it), its tests stay, the
existing paused job stays paused and inert.

## Approach

1. RED first: append one test to
   `modules/hermes/tests/test-50-seed-defaults.sh` before the final Results
   block: prime an empty jobs.json, try extracting the
   `# Seed opencode-board:` block; a seeded `opencode-board` job is a
   failure, a missing block (extraction fails cleanly) with no such job is
   a pass. Also assert the string `"name": "opencode-board"` is absent from
   `50-seed-defaults`, so deleting only the marker comment cannot pass.
   At base this fails named; after the change it passes.
2. GREEN: delete only the seed comment + heredoc block (lines 2604-2648) from
   `modules/hermes/50-seed-defaults`. No other seed job touched. Docs drift
   follows the seed: remove the `opencode-board` row from `design.md`
   (section 6.4 cron table) and from `SETUP.md` (cron jobs table), and change
   the expected seeded-job count in `scripts/check-docs-drift.sh` check 5
   from 26 to 25.
3. Run the full seed test suite, `test_opencode_board.py`, and
   `bash scripts/check-docs-drift.sh`; all green. The script test proves the
   kept pickup script is unchanged in behavior.
4. Ship via PR through CI (dev-loop gates); CI deploy carries the seed
   change to the container entrypoint. No production commands by hand.

## Rollout / rollback

- Rollout: merge PR, CI green, deploy via Actions. Next container start
  simply never seeds opencode-board; existing paused job untouched.
- Rollback: revert the PR (restores the seed block). Safe only where the
  existing paused job is present: it stays paused until explicitly resumed.
  On a fresh volume the restored seed creates the job enabled, which would
  race the Paseo listener — after a revert on a fresh volume, pause or
  delete the newly seeded Hermes job immediately.

## Risks

- A fresh-volume Hermes deployment has no board pickup until the Paseo schedule runs —
  intended: Paseo owns pickup now, and it runs on the laptop host
  independent of the Hermes container lifecycle.
- Accidental deletion beyond the block would break other seeded jobs; the
  diff is bounded to the one block and the full seed suite guards it.
