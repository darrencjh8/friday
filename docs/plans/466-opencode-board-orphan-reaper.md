NOTE: Threshold changed 24h -> 6h on 2026-12-10, see friday PR #496. The decision text below is the historical record and is unchanged.

QUESTIONS
q: Reap threshold (how untouched must an orphan be)? | a: 24h, env-tunable via OPENCODE_BOARD_ORPHAN_HOURS (Darren's daily bound, 2026-12-09)
q: Board comment on reap, or silent label flip? | assumption: one comment, mirroring the pickup comment — audit trail, and the comment itself bumps updatedAt, reinforcing the daily bound
q: Webhook alert on reap? | assumption: no — the stuck-session watcher already alerts wedges; a reap is routine recovery and the board comment is its record
q: Same-run pickup after reap, or wait for the next sweep? | assumption: same run — mutate the in-memory label set after relabelling so the pickup loop starts the session immediately
q: State file unreadable/corrupt while sessions may be live — reap or skip? | a: skip reaping that run; load_state distinguishes absent/valid-empty from unreadable (review M2)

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
  `in-progress` issue without a mapping. Note `deliver_reply` changes GitHub
  labels/comments (:470 blocked, :481 done) but never mutates the in-memory
  `issue["labels"]`/`updatedAt` snapshot fetched at :513 — the reaper must not
  act on that stale snapshot for issues handled this run (review H1).
- `relabel()` (:413) is the existing label-edit helper; the pickup comment
  (:582) is the existing audit-comment pattern. Blocked deliveries land on
  `needs-darren` + `status:in-review` (:470); `open-by-design` replies return
  before done/close (:479) leaving the issue open and `in-progress`. Neither
  may ever be auto-readied (review H2).
- `_stuck_after_minutes()` (:81) is the existing env-threshold pattern
  (`max(1, int(env))`, default on unset/garbage); `entry_age_minutes()` (:400)
  is the existing ISO-age parsing pattern (naive timestamps read as UTC).
- `load_state()` (:198) returns `{}` on any OSError/ValueError, so a lost or
  corrupt sessions.json is indistinguishable from a legitimately empty one;
  it has exactly one caller (:503) and no test usage (review M2).

## Change (one file of production code)

1. `open_issues()`: add `updatedAt` to the `--json` field list.
2. `_orphan_after_hours()`: env `OPENCODE_BOARD_ORPHAN_HOURS`, default 24,
   mirroring `_stuck_after_minutes` (`max(1, int(env))`, default on
   unset/garbage — so `0`/`-5` clamp to 1 rather than disabling).
3. `load_state()` returns `(state, readable)`: file absent or valid → readable
   (absent may be legitimately empty); OSError/ValueError → `({}, False)`.
   Single caller updated. Reaping runs only when readable.
4. Pure helper `orphan_numbers(issues, state, now, min_age_hours,
   handled=frozenset())` returning numbers that are: open `agent:opencode` +
   `status:in-progress`; absent from `state`; absent from `handled` (numbers
   delivered or stale-mapping-dropped earlier in this same run — the in-memory
   snapshot predates those deliveries, review H1); author login in `AGENTS`;
   carrying NONE of `blocked`, `needs-darren`, `status:in-review`,
   `open-by-design` (review H2); and `updatedAt` at least `min_age_hours`
   before `now` (age >= threshold reaps). Timestamps parse via
   `fromisoformat` with a trailing `Z` normalised to `+00:00` (GitHub format)
   and naive values read as UTC; unparseable values are skipped, never reaped
   on a guess.
5. In `main()`: the replies loop records every delivered or stale-dropped
   number in `handled`. Between the replies loop and the pickup loop, if
   state was readable, for each orphan: `relabel` remove
   `status:in-progress` add `status:ready`, post the audit comment
   (`Opencode bridge: recovered orphaned in-progress issue (no live session)
   back to ready.` + MARKER), and mutate the in-memory label set so the
   pickup loop starts a fresh session in the same run.

Skipped deliberately: a separate daily cron (the 24h age gate inside the
existing 10-minute sweep gives the same bound with no new moving parts) and a
webhook alert on reap (see QUESTIONS).

## Tests (RED first, in modules/hermes/tests/test_opencode_board.py)

Harness `issue()` gains an `updated_at` parameter that sets `updatedAt`.

- `test_orphan_numbers_selects_only_stale_unmapped_unblocked` — helper matrix:
  stale unmapped in-progress selected; skipped: fresh in-progress, mapped,
  `handled`, `blocked`, `needs-darren`, `status:in-review`, `open-by-design`,
  `status:ready`, non-AGENTS author, garbage `updatedAt`.
- `test_orphan_numbers_timestamp_edges` — `Z`-suffixed GitHub timestamp
  reaps when stale; naive timestamp read as UTC; exactly-at-threshold reaps;
  just-under-threshold does not.
- `test_orphan_after_hours_env_fallback` — unset → 24, garbage → 24,
  `0` → 1, `-5` → 1 (mirrors the stuck helper's clamp).
- `test_main_reaps_orphan_and_starts_session_same_run` — main() integration
  with the existing fake run/sessions harness: orphan relabelled ready,
  commented, session started same run.
- `test_main_does_not_reap_issue_delivered_this_run` — mapped session older
  than the orphan threshold delivers a done (and, in a second case, BLOCKED)
  reply in the same run; the issue is not reaped or restarted (review H1).

## Verification

- Exact CI command, locally via the worktree venv:
  `.venv/bin/python -m unittest modules/hermes/tests/test_opencode_board.py -v`
  (mirrors `.github/workflows/test.yml:279`). RED control fails at base
  (helper absent) and passes at HEAD.
- One clean dev-loop code-review round on unchanged HEAD; PR to main; merge
  only after required CI checks and one approval on the unchanged HEAD.
  Deployment stays with CI/CD (script sync), never by hand.
