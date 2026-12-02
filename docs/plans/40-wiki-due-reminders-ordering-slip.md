QUESTIONS
q: Was the 2026-12-02 task created via the step-6 helper or a direct `gtasks add` call? | assumption: not provable from the repo; the gate below covers both paths (it precedes any creation and names step 6 the only creation path). Build confirms from the host run output `/opt/data/cron/output/b3c34ce5335e/2026-12-02_08-*.md`; if the task came from outside this job, stop and re-plan.
q: Does the live laptop job prompt match the repo seed, so a repo fix reaches the host? | a: yes — Claude verified 2026-12-02 the live job carries step 4a and the gmail-readonly/gcal-readonly skills (friday-persona#13, Claude reply 2026-12-02T02:09:47Z); the MANAGED seed migrates prompt/skills on boot.
q: Is the fix repo-side or host-side? | a: repo — the prompt and helper live in darrencjh8/friday (`modules/hermes/50-seed-defaults`, `modules/hermes/scripts/wiki-reminder-tasks.py`); the host job definition is seeded from that file, so no host edit is needed.
q: Which item was the mistimed task about? | assumption: a Microsoft 365 claim/collect item (per #40); the exact item needs the host log and the fix does not depend on it.

# Plan: gate wiki-due-reminders task creation on the step 4a checks

Issue: darrencjh8/friday-persona#40 — 2026-12-02 08:15 SGT run (job
b3c34ce5335e) ended `[CRON_FAILURE]` because a task was created BEFORE its
required Gmail and Calendar checks (step 4a ordering slip). The #303 fix
itself held (gmail list/read + gcal events calls happened, wiki read-only,
no wiki writes).

## Context

- friday#303 (merged 2026-11-21, PR `fix/reminder-verify-notes`) added step
  4a to the wiki-due-reminders prompt: before creating a task for a due
  non-habit item, check Gmail (`gmail list` / `gmail read`) and the calendar
  (`gcal events`), write only what those show into the task note, create no
  task when a confirmation shows the action is already done.
- The prompt lives in the repo, `modules/hermes/50-seed-defaults`, as a
  MANAGED prompt. The seed runs on every container boot
  (`/etc/cont-init.d/50-seed-defaults`) and migrates prompt/skills on
  existing installs, so a repo change reaches the host job on the next
  deploy/boot. No host edit is needed.
- The helper, `modules/hermes/scripts/wiki-reminder-tasks.py`, creates
  exactly the candidates it is given. It has no Gmail/Calendar access and
  cannot check status itself.

## Root cause

Step 4a states the check rule, but nothing gates step 6 on it. Step 6 is a
single bulk helper call over all candidates, so the agent can run it before
completing the per-item 4a checks — which is what happened on 2026-12-02.
The rule is advisory prose with no checkpoint, no per-item record, and no
enforcement at the creation boundary. The defect is in the repo prompt, not
in the helper and not in the host job definition.

## Fix (repo-side, prompt only)

In `modules/hermes/50-seed-defaults`, wiki-due-reminders PROMPT, smallest
change that closes the ordering hole. No renumbering (the #13 thread and the
tests refer to "step 4a").

1. Turn 4a into a checkpoint: after the 4a paragraph, require a check table
   in the run output before any task is created — one line per due non-habit
   item: item, Gmail query and result, calendar window and result,
   decision (`create` / `no task`). Exact gate sentences to add:
   - "Do not run step 6 until the 4a check table above is complete for
     every due non-habit item."
   - "A due non-habit item with no 4a check line is not a candidate: do
     not pass it to the helper, report it as a problem instead."
   - "Step 6 is the only way a task is created in this run; never create
     a task with `gtasks add` yourself."
2. Leave steps 0–5, 7 and the FAILURE section untouched, and leave the
   helper untouched.

What this is not: no helper change (it has no Gmail/Calendar access;
growing it into a mail client is the opposite of the fix); no new job, no
schedule change, no helper-side attestation field (the agent could
fabricate it, so it enforces nothing).

## Tests

- New test `test_wiki_reminder_tasks.WikiReminderTaskTests.test_step6_gated_on_step4a_checks`
  in `modules/tests/test_wiki_reminder_tasks.py`, next to the #303 test
  `test_status_is_checked_live_not_copied_from_the_wiki`. It asserts the
  due prompt contains the three gate sentences above (same extraction the
  #303 test uses: split on `"name": "wiki-due-reminders"` / `PROMPT = `).
  RED: fails at base (no gate sentences). GREEN: passes at HEAD.
- Existing tests: `test_wiki_reminder_tasks.py` module and the seed shell
  test `modules/hermes/tests/test-50-seed-defaults.sh` (wiki-due-reminders
  block) must stay green. If the shell test pins step-6 wording, update
  the pinned text mechanically.
- Test command (repo root): `python3 -m unittest modules.tests.test_wiki_reminder_tasks`
  — or `python -m unittest discover -s modules/tests -p 'test_*.py'` in CI.
  Full suite runs in CI, not locally.

## Verification

- RED control: the new test fails at base, passes at HEAD.
- `git diff` shows only the prompt gate sentences plus the one new test.
- Deploy follows the normal path: merge, CI builds/deploys the Hermes
  image, container boot re-seeds the MANAGED prompt.
- Post-fix re-check (already assigned in #40, host-side, by Claude): the
  next 08:15 SGT runs must show the 4a check table in the run output
  before any task creation, and no `[CRON_FAILURE]` on ordering.

## Risks

- The gate is prompt wording, and the slip was the model not following
  prompt wording. The checkpoint makes the order auditable in the run
  output (checks logged before the helper call), so a repeat is visible
  in the next re-check instead of silent; a deterministic guard would
  need the helper to do the Gmail/Calendar checks itself, which is a
  larger change and out of scope here.
- If the build-phase host-log check shows the task was created outside
  this job, stop and re-plan instead of landing this fix.

## Rollback

Revert the prompt change; the seed migrates the prompt back on the next
boot. No data migration, no state to unwind.
