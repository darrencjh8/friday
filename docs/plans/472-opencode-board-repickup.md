NOTE: Orphan threshold changed 24h -> 6h on 2026-12-10, see friday PR #496. The decision text below is the historical record and is unchanged.

QUESTIONS
q: How is the "at most 2 automatic re-pickups" budget counted? | assumption: per withholding cycle, a re-pickup is a session started only because of follow-up activity — first withholding re-picks once, second re-picks a second time, third withholding posts the stop comment and starts nothing until a human (non-bridge AGENTS) comment resets the cycle
q: Which comment authors count as follow-up triggers? | a: REST logins are canonicalised `<slug>[bot]` → `app/<slug>` (the AGENTS GraphQL form; seed defaults already note `friday-hermes-agent[bot]`); withheld notices qualify only with prefix + bridge marker + canonical author exactly in AGENTS — no `app/*` glob — which covers both observed bridge posters (friday-hermes-agent[bot] on friday-persona#149, ambient owner). A stranger- or other-bot-forged withheld prefix never qualifies; marker-free AGENTS comments qualify as human follow-up; other marker-bearing bridge comments never trigger
q: Issues already stranded before deploy (no tracking entry, e.g. friday-persona#149)? | assumption: with no seen-id baseline, any qualifying comment in the fetched history triggers one fresh session with the latest follow-ups in the prompt; seen-id tracking starts from that session
q: How are comments fetched, and how are very long threads handled? | assumption: REST `GET issues/<n>/comments?per_page=100` via gh api (gh issue view can 403 under the bot token); first page only — a thread past 100 comments needs pagination, noted as a ponytail ceiling in code
q: What anchors the 24h orphan clock after this change? | assumption: per-issue tracking `last` (last delivery/session activity recorded by the bridge) when present, else the existing updatedAt fallback for pre-tracking issues; a fetched comment never moves the anchor

# Plan: opencode-board follow-up re-pickup (friday#472)

## Goal

An `agent:opencode` + `status:in-progress` issue with no live session mapping
gets a fresh opencode session on the next bridge run when follow-up work
exists — the bridge's own withheld-reply rephrase notice, or a marker-free
comment by the owner/Muse/another board agent since the last session — instead
of sitting untouched until the 24h orphan timer fires (and being pushed out
again by every nudge comment, since that timer keys on `updatedAt`). The fresh
session prompt carries the follow-up comments, capped. The 24h reaper remains
the backstop for issues with no new activity.

Revision note: plan round 1 was aborted unrecorded for a served-model
mismatch (reviewer served muse-ember, round reserved auto-thinking); its two
High findings — stop-state persistence not pinned, forged withheld prefix
bypassing the author gate — are folded into steps 2/3/5 and the test list
above. The re-review (recorded, auto-thinking) raised one more High: REST
bot logins (`<slug>[bot]`) never match the AGENTS `app/<slug>` form, so the
trusted-author gate as first written would dead-end the minted-token path
while GraphQL-shaped test fakes passed. Step 2 now canonicalises the login
and pins trust to exact AGENTS membership; verified against live REST
authors on friday-persona#149 (`friday-hermes-agent[bot]` posted the
withheld notice). The driver issue tracking the overlay defect behind the
repro workaround is codex-router#568, tracked on the persona board as
friday-persona#187.

## Current behaviour (grounded in the code)

- `main()` phases: replies loop (deliver finished sessions, clear mappings,
  stuck-watch) → orphan reaper (`orphan_numbers`, keyed on
  `issue["updatedAt"]`, 24h) → pickup loop (only `status:ready`, AGENTS-author
  gate). Nothing revisits an in-progress issue without a mapping except the
  reaper flipping it to ready.
- `deliver_reply()` on a personal-information-gate hit posts the withheld /
  rephrase comment and returns a "needs a rephrase" line; `main()` then
  deletes the mapping and adds the number to `handled`, leaving the issue
  `status:in-progress` with no session and no tracking.
- `session_task()` is title + body + prod-data bundle (+ review note). No
  function in the bridge reads issue comments; `hermes-board-gate.py` reads
  them via `gh issue view`, which the seed defaults warn can fail under the
  GitHub App token, while `pr_head_and_reviews()` here already uses `gh api`.
- State (`sessions.json`) maps issue number → live session entry
  (`session`/`started`/`alerted`); `entry_of()` migrates legacy string values,
  and the replies loop iterates numeric keys only by sorting `int(kv[0])`.
- `ORPHAN_SKIP_LABELS` (`blocked`, `needs-darren`, `status:in-review`,
  `open-by-design`) already guards the reaper; BLOCKED deliveries land on
  `needs-darren` + `status:in-review` and are never ready-picked either.

## Change (one production file: modules/hermes/scripts/opencode-board.py)

1. Tracking under a reserved state key `"_followup"`, per issue number:
   `{"seen": <last comment id handled at session start, or null>,
     "withholds": <consecutive withheld deliveries this cycle>,
     "stopped": <bool>, "last": <ISO time of last bridge delivery/start>}`.
   Live-mapping checks (`str(number) in state`) are untouched because the
   reserved key is not numeric; the migrate/replies loops skip non-numeric
   keys. Tracking is created only by a withheld delivery or a re-pickup start
   (ordinary ready pickups create none, preserving the existing state shape),
   updated at session start, and dropped on a successful done delivery.
2. Comment fetch + selection (pure helpers, unit-testable):
   - `issue_comments(run, number)`: `gh api repos/<REPO>/issues/<n>/comments?per_page=100`,
     normalised to `{id, body, author}` from REST `user.login` only, with
     the author canonicalised: a trailing `[bot]` becomes the `app/` prefix
     (`friday-hermes-agent[bot]` → `app/friday-hermes-agent`), matching the
     AGENTS login form. Without this the minted-token path never qualifies.
   - `followup_comments(comments, seen)`: comments after `seen` (all of them
     when `seen` is null) that are either (a) a withheld notice — prefix
     match, bridge marker present, and canonical author exactly in AGENTS,
     since the withheld body format is public in this code and a prefix
     alone is forgeable by any commenter — or (b) a marker-free comment by
     an AGENTS login. Other bridge comments (marker, no withheld prefix)
     and all stranger/other-bot comments never qualify, forged or not.
     ponytail: if a separately-slugged opencode bot token is ever configured
     for this bridge, add its canonical `app/<slug>` login to AGENTS then.
3. Re-pickup phase in `main()`, after replies and before the reaper, only
   when state was readable: for each open in-progress issue with AGENTS
   author, no skip label, no live mapping, and not handled this run, fetch
   comments and compute follow-ups.
   - No follow-ups: nothing (orphan backstop still applies).
   - Follow-ups and budget remains (`withholds <= 2`, not stopped): mutate
     the in-memory labels to `status:ready` and record the follow-ups as
     pending, so the existing pickup loop starts the session (reusing its
     AGENTS check, PR stand-down check, bundle fetch, pickup comment and
     relabel). No second start path to keep in sync.
   - Budget exhausted (`withholds > 2`) with no human comment in the
     follow-ups: post the stop comment ("needs the owner or Muse to edit the
     issue body ... stopping automatic retries until a human comments"),
     set `stopped`, advance `seen`, add a Dots line, and exclude from the
     reaper that run. Persist immediately: `save_state` right after the stop
     post succeeds (when persist) — there is no later save on a run whose
     only work is the stop, and without it the next run reloads the old
     `withholds`/`seen` and reposts the stop comment every 10 minutes. A
     later human follow-up comment resets the cycle
     (`withholds=0`, `stopped=False`) and re-picks.
   - `handled` gains every re-picked/stopped number so neither the reaper
     (stale in-memory snapshot) nor the pickup loop can double-start.
4. `session_task(issue, bundle, followups=())`: appends a
   "Follow-up since the last session:" section with the last 5 follow-up
   comments, each body capped at 1200 chars, section capped at 6000 chars.
   The withheld notice is included verbatim (it contains gate labels only,
   never the withheld text).
5. Replies-loop bookkeeping, applied before the existing delivery
   `save_state` so a withheld increment is never lost when the run ends
   right after delivery: a withheld delivery increments `withholds` and
   sets `last`; a successful done delivery drops the tracking entry;
   blocked/empty deliveries update `last` only when tracking already exists.
   The returned line's existing "needs a rephrase" wording is the withheld
   signal (single producer in `deliver_reply`).
6. `orphan_numbers()`: anchor = tracking `last` when present (unparseable
   never reaps), else `updatedAt` as today; stopped tracking is never
   reaped. Signature and all existing selections are otherwise unchanged.
7. Ready-pickup start applies pending tracking (`seen`, `last`, human-reset
   of the cycle) only after the session actually started, and saves state
   as today. A manual ready start with pre-existing tracking resets the
   cycle (deliberate re-ready already means "start fresh" in this code).

Unchanged deliberately: ready pickup, reply delivery and close-on-done, the
personal-information gate itself, BLOCKED handling, the 90-minute stuck
alert, skip labels, replies-first ordering, the AGENTS-author check on issue
authors, `persona-pii-gate.py` and `opencode_host.py` (no changes needed —
session calls already go through `Sessions.start`). No personal details are
added to any issue comment: the stop comment is static text.

ponytail: comments are one REST page of 100 (oldest first); a thread longer
than that needs `--paginate` handling. Upgrade path: paginate and take the
tail when a board issue actually passes 100 comments.

## Tests (RED first, modules/hermes/tests/test_opencode_board.py)

`FakeGh` gains REST-shaped comment rows per issue number. New `RepickupTest`:

- `test_withheld_reply_starts_followup_session_next_run_with_rephrase_in_prompt`
  — withheld delivery records tracking; next run starts a session whose
  prompt carries the rephrase notice and gate label.
- `test_legacy_withheld_without_tracking_starts_from_comments` — the live
  #149 shape (withheld + nudge, no tracking, fresh updatedAt): session
  starts same run with both comments in the prompt, no orphan comment.
- `test_nudge_comment_starts_session_and_does_not_delay_orphan_clock` —
  nudge after the seen-id starts a session immediately, and
  `orphan_numbers` still reads the issue stale from tracking `last` despite
  a 1h-old `updatedAt`.
- `test_no_new_activity_no_session_before_24h`; `test_stranger_comment_does_not_start_session`.
- `test_live_mapping_no_duplicate_session_on_followup_comment`.
- `test_second_repickup_withheld_stops_third_automatic_session` — full
  cycle: original + 2 re-pickups withheld, then one stop comment, no third
  automatic session, no repeated stop post; a human comment re-arms.
- `test_skip_label_issues_never_auto_started_on_followup` — blocked /
  needs-darren / status:in-review / open-by-design, subTests, also stale
  enough to reap if the guard were missing.
- `test_orphan_numbers_skips_stopped_tracking`;
  `test_followup_prompt_is_capped_to_last_comments` (last 5, section cap).
- `test_forged_withheld_prefix_by_stranger_does_not_start_session` — stranger
  and other-bot (`friday-evil[bot]`) forged withheld notices, plus a
  marker-bearing AGENTS comment, never start a session. All legit rows use
  REST-shaped authors (`friday-hermes-agent[bot]`, `friday-museai[bot]`),
  so the canonicalisation is exercised, not bypassed by GraphQL-shaped fakes.
- `test_stop_state_persists_across_runs` — persist path with a temp
  `STATE_PATH`: an exhausted issue posts the stop comment once, the reloaded
  file shows `stopped`/`seen` persisted, and a second run from disk posts
  no second stop and starts nothing. (The in-memory-dict tests above cannot
  see a missing `save_state`; this one can.)

## Verification

- Repro recorded before this plan (dev-loop): the legacy test fails at base
  `6ab1c7c`.
- Driver caveat (codex-router#568, open): `_overlay_new_tests` derives its
  suite dir from the first CI unittest command (`modules/tests`), so it
  never overlays `modules/hermes/tests/`. The recorded repro command stages
  the test file explicitly, and the tests-gate mutation command does
  `git checkout fix/opencode-board-repickup -- modules/hermes/tests/test_opencode_board.py`
  inside the throwaway base worktree (the pattern the driver's own
  mutation-worktree comment anticipates). This changes control staging
  only, not what is asserted: new tests fail on base production code and
  pass at HEAD.
- Local (only this file, per task): the recorded venv-bootstrap unittest
  command for `modules/hermes/tests/test_opencode_board.py`.
- One clean dev-loop code-review round on unchanged HEAD; PR to main;
  merge only after required CI checks. No merge and no host deploy from
  this run; CI/CD owns deployment after merge.
