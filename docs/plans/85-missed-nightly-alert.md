QUESTIONS
q: Where does the "Cron 'proactive-tick' failed" wrapper come from — a file/line in this repo, or upstream Hermes behaviour? | a: Upstream Hermes behaviour, triggered by this repo's prompt. No "Cron '...' failed" string exists in the repo. Chain: modules/hermes/scripts/proactive-tick.py:345 emits "ALERT: The nightly maintenance run did not reach Friday today"; modules/hermes/50-seed-defaults proactive-tick PROMPT step 1 tells the agent to reply with first line [CRON_FAILURE] for any ALERT line; Hermes records a cron run as failed only when the agent's reply starts with [CRON_FAILURE] (documented in modules/tests/test_cron_failure_marker.py) and delivers that failure to the owner as "Cron 'proactive-tick' failed".
q: Does the fix need any host or production step (re-seed, restart, deploy)? | a: No. The 50-seed-defaults MANAGED dict migrates changed prompt/script keys on the next seed run; the script ships through the normal PR/CI path. No deploy, restart, rebuild or pull on production, per the issue limits.
q: Is re-running the missed nightly part of this change? | a: No. The issue states re-running the nightly is a Claude scheduled task, out of scope.
q: What exact words does the owner receive? | a: The script emits a data line; the agent composes the message per the prompt. This plan pins the script line and a prompt instruction to relay it as one short plain message. The agent's final wording is not pinned.

# Plan: missed-nightly alert must not arrive as a proactive-tick failure

Issue: darrencjh8/friday-persona#85. Kind: bug. Base: 211daac.

## Goal

On 2026-12-05 the owner got "⚠️ Cron 'proactive-tick' failed: The nightly
maintenance run did not reach Friday today". proactive-tick itself did not
fail: its `nightly_source` correctly found no "Nightly maintenance" session
after 02:00 SGT and raised its alert, and the alert was then delivered as a
cron failure of proactive-tick, sending the owner to the wrong job. After
this change the missed nightly arrives as a plain heads-up, real source
failures still arrive as failures, and the once-a-day dedup is unchanged.

## Root cause (verified by reading the code, not by the issue text alone)

1. `modules/hermes/scripts/proactive-tick.py:345` — `nightly_source`
   returns `(key, "ALERT: The nightly maintenance run did not reach Friday
   today")` with key `nightly:missed`.
2. `modules/hermes/50-seed-defaults`, proactive-tick `PROMPT` step 1 —
   "1. Alerts: if the data has any line starting with ALERT, make the first
   line of your reply exactly [CRON_FAILURE], then relay each alert in one
   line." Every ALERT line, whatever its subject, becomes a job failure.
3. Upstream Hermes behaviour (no such string in this repo): a cron run is
   recorded failed only when the agent's reply starts with `[CRON_FAILURE]`
   — see the module docstring of `modules/tests/test_cron_failure_marker.py`
   — and a failed run is delivered to the owner wrapped as
   "Cron '<job name>' failed". Nothing in this repo can change that wrapper;
   the fix is to stop feeding this alert through it.

The underlying miss (Claude's "Friday nightlies" task hit `USAGE_LIMIT_REACHED`
on 2026-12-05) is Claude-side and already fixed on the host; it is not part
of this change.

## Change (shortest diff; ponytail)

Three files, no new sources, no new state keys, no dedup-logic change.

### 1. `modules/hermes/scripts/proactive-tick.py` — one line

In `nightly_source`, change the emitted text from

    ALERT: The nightly maintenance run did not reach Friday today

to

    HEADS-UP: The nightly maintenance run did not reach Friday today (most likely the nightly run failed or hit a usage limit; Claude's side tracks it)

Nothing else in `nightly_source` changes: same key (`nightly:missed`),
same 07:00 gate (`NIGHTLY_HOUR`), same 02:00 session check
(`NIGHTLY_SINCE_HOUR`, `NIGHTLY_MARKER`), same once-a-day dedup, same
silent-when-missing-`state.db`, same raise-on-unreadable-DB behaviour.
No other source changes: `patch_source` and the `main()` error path keep
emitting `ALERT:` lines for real failures.

### 2. `modules/hermes/50-seed-defaults` — one carve-out sentence in the proactive-tick prompt

In `PROMPT` step 1, immediately after the Alerts sentence, add:

    A line starting with HEADS-UP is not an alert: relay it as one short plain message under step 8, never a [CRON_FAILURE].

The ALERT → `[CRON_FAILURE]` sentence stays byte-identical otherwise, and
the FAILURE paragraph at the end of the prompt is untouched. The seed's
MANAGED dict migrates the changed prompt on the next seed run; no manual
host step.

### 3. Tests

- `modules/tests/test_issue_85.py` (new; already in the worktree as the
  recorded RED evidence — see "Reproduction" below). It asserts the missed
  item is not an `ALERT`, is the exact HEADS-UP line, is still deduped
  once a day, and that the prompt carries the HEADS-UP carve-out while
  still marking ALERT lines as `[CRON_FAILURE]`.
- `modules/tests/test_issue_280.py` — update only the `ALERT` module
  constant to the new HEADS-UP line. All 16 timing/dedup/session cases
  stay; they cover the detection logic, which does not change. Do not
  delete coverage, do not rename the test class.
- No change to `modules/tests/test_cron_failure_marker.py`: its rules still
  hold (the prompt still declares `[CRON_FAILURE]` for ALERT lines; the
  expired-Google-token carve-out is untouched).
- Scope item 3 (real source failures stay failures) is already covered by
  `modules/hermes/tests/test_mnemosyne_cron_readonly_patch.py:333-334`
  (`ALERT: source mail failed`, `ALERT: source calendar failed`); no new
  test is needed for it, and the build must keep those tests green.

## Reproduction (recorded, RED at base 211daac)

`loop.py repro` recorded, phase REPRODUCED:

- Command: `python3 -m unittest modules.tests.test_issue_85.TestMissedNightlyHeadsUp.test_missed_nightly_item_is_not_an_alert -v`
- Repro test: `modules.tests.test_issue_85.TestMissedNightlyHeadsUp.test_missed_nightly_item_is_not_an_alert`
- It fails at base because `nightly_source` returns a line starting with
  `ALERT`. The tests gate replays it at HEAD; it must pass there.

## Test ids the build must make green

- `modules.tests.test_issue_85.TestMissedNightlyHeadsUp.test_missed_nightly_item_is_not_an_alert` (repro)
- `modules.tests.test_issue_85.TestMissedNightlyHeadsUp.test_missed_nightly_item_is_a_heads_up`
- `modules.tests.test_issue_85.TestMissedNightlyHeadsUp.test_missed_nightly_heads_up_still_deduped_once_a_day`
- `modules.tests.test_issue_85.TestProactiveTickPrompt.test_prompt_relays_heads_up_as_plain_message`
- `modules.tests.test_issue_85.TestProactiveTickPrompt.test_prompt_still_marks_alerts_as_cron_failure`
- Existing guards, all green: `modules.tests.test_issue_280`,
  `modules.tests.test_cron_failure_marker`,
  `modules.hermes.tests.test_mnemosyne_cron_readonly_patch`,
  `bash modules/hermes/tests/test-50-seed-defaults.sh` (prompt needles,
  including `[CRON_FAILURE]`, are unchanged by this edit).

## Test commands (targeted only; full suites run in CI)

    python3 -m unittest modules.tests.test_issue_85 modules.tests.test_issue_280 modules.tests.test_cron_failure_marker
    python3 -m unittest modules.hermes.tests.test_mnemosyne_cron_readonly_patch
    bash modules/hermes/tests/test-50-seed-defaults.sh

Per the repo's testing rule, no full local suites; CI runs
`python -m unittest discover -s modules/tests -p 'test_*.py'` and the
hermes-scripts job (`.github/workflows/test.yml`).

## TDD order

RED (recorded above) → GREEN (the two one-line edits plus the
`test_issue_280.py` constant update) → REFACTOR (none expected; if the
review asks for a wording tweak, it is a test-constant + script-line change
in the same commit, re-verified by the same commands).

## Risks

- The agent ignores a HEADS-UP line with no prompt guidance. Mitigated by
  the prompt carve-out sentence, which explicitly routes it to step 8 as a
  plain message; covered by
  `test_prompt_relays_heads_up_as_plain_message`.
- The prompt edit accidentally weakens the ALERT rule. Mitigated by
  keeping the Alerts sentence byte-identical and by
  `test_prompt_still_marks_alerts_as_cron_failure` plus the unchanged
  `test_cron_failure_marker.py`.
- Seed migration timing: the prompt change takes effect on the next seed
  run, so one tick may still use the old prompt. Accepted: the script-side
  change alone stops the `[CRON_FAILURE]` (the old prompt only fires on
  `ALERT` lines), so the failure wrapper is gone from the first deployed
  tick; the prompt sentence only adds the relay instruction.

## Out of scope

Re-running the missed nightly (Claude scheduled task); the Claude-side
listener fix (done on the host); any Hermes upstream change; any deploy,
restart, rebuild or pull on production; any change to other proactive-tick
sources or to the notify preferences.
