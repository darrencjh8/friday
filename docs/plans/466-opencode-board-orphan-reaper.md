QUESTIONS
q: Reap threshold (how untouched must an orphan be)? | a: 24h, env-tunable via OPENCODE_BOARD_ORPHAN_HOURS (Darren's daily bound, 2026-12-09)
q: Board comment on reap, or silent label flip? | assumption: one comment, mirroring the pickup comment — audit trail, and the comment itself bumps updatedAt, reinforcing the daily bound
q: Webhook alert on reap? | assumption: no — the stuck-session watcher already alerts wedges; a reap is routine recovery and the board comment is its record
q: Same-run pickup after reap, or wait for the next sweep? | assumption: same run — mutate the in-memory label set after relabelling so the pickup loop starts the session immediately

# Plan: opencode-board orphan reaper (friday#466)

## Goal

An `agent:opencode` issue left in `status:in-progress` with no live bridge
session and no entry in the bridge session map (observed 2026-12-09: a session
ended with no reply, delivery cleared the mapping, the issue stayed
`in-progress` forever) is flipped back to `status:ready` so the existing
10-minute sweep starts it fresh. Retries are bounded to about one per day per
issue by the 24h untouched gate.

## Current behaviour (grounded in the code)

- `open_issues()` (opencode-board.py:187) lists open issues carrying the board
  label with `number,title,body,labels,author` — no `updatedAt`.
- `main()` phases: migrate state → replies loop (deliver finished sessions,
  clear mappings, stuck-watch alerts) → pickup loop (only `status:ready`,
  `AGENTS`-author gate at :555) → print lines. Nothing ever revisits an
  `in-progress` issue without a mapping.
- `relabel()` (:413) is the existing label-edit helper; the pickup comment
  (:582) is the existing audit-comment pattern. Blocked deliveries land on
  `needs-darren` + `status:in-review` (:470) and must never be auto-readied.
- `_stuck_after_minutes()` (:81) is the existing env-tunable threshold pattern;
  `entry_age_minutes()` (:400) is the existing ISO-age parsing pattern.

## Change (one file of production code)

1. `open_issues()`: add `updatedAt` to the `--json` field list.
2. `_orphan_after_hours()`: env `OPENCODE_BOARD_ORPHAN_HOURS`, default 24,
   invalid values fall back to 24 (mirrors `_stuck_after_minutes`).
3. Pure helper `orphan_numbers(issues, state, now, min_age_hours)` returning
   the set of issue numbers that are: open `agent:opencode` +
   `status:in-progress`, absent from `state`, author login in `AGENTS`, not
   `blocked` and not `needs-darren`, and `updatedAt` at least
   `min_age_hours` before `now` (unparseable timestamps are skipped, never
   reaped on a guess).
4. In `main()`, between the replies loop and the pickup loop: for each orphan,
   `relabel` remove `status:in-progress` add `status:ready`, post the audit
   comment (`Opencode bridge: recovered orphaned in-progress issue (no live
   session) back to ready.` + MARKER), and mutate the in-memory label set so
   the pickup loop starts a fresh session in the same run.

Skipped deliberately: a separate daily cron (the 24h age gate inside the
existing 10-minute sweep gives the same bound with no new moving parts) and a
webhook alert on reap (see QUESTIONS).

## Tests (RED first, in modules/hermes/tests/test_opencode_board.py)

- `test_orphan_numbers_selects_only_stale_unmapped_unblocked` — helper matrix:
  stale unmapped in-progress selected; fresh in-progress, mapped, blocked,
  needs-darren, ready, and non-AGENTS-author issues all skipped.
- `test_main_reaps_orphan_and_starts_session_same_run` — main() integration
  with the existing fake run/sessions harness: orphan relabelled ready,
  commented, and a session started in the same run.

## Verification

- Full `test_opencode_board` suite green; RED control fails at base (helper
  absent) and passes at HEAD.
- One clean dev-loop code-review round on unchanged HEAD; PR to main; merge
  only after required CI checks and one approval on the unchanged HEAD.
  Deployment stays with CI/CD (script sync), never by hand.
