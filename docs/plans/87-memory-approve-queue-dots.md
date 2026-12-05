QUESTIONS
q: Which of the candidate jobs are actually on origin/telegram/None in live jobs.json today? | assumption: unknown from here — the migration guard only fires on a legacy value, so the build applies the same guard to every candidate without a live read first; the boot log ("migrated: deliver") and the post-deploy jobs.json read report which jobs actually changed.
q: Does any candidate job depend on replying to its Telegram message, like skills-merge-proposals does? | a: no. The only reply-dependent job is skills-merge-proposals — its seed comment (line 2384) says approvals reply to the Telegram message and Dots keeps no reply context. Every other "reply" in the seed is the agent's reply text ([SILENT]/[CRON_FAILURE]/digest), not a reply to a message.
q: Who reads live jobs.json after deploy to confirm deliver: dots, since the build worker has no host access? | a: friday-claude reads it on the host (it did the read-only verification for the issue) and reports back; the PR's done-when names that read.

# Plan: memory-approve-queue (and other seeded jobs on origin) deliver to Dots, not Telegram

Issue: darrencjh8/friday-persona#87. Kind: bug. Base: a1c9ca7.
Reproduction (recorded by the driver): the memory-approve-queue seed block run
against a jobs.json with `deliver: "origin"` leaves it `origin`
(test `test_50_seed_defaults.memory_approve_queue_origin_migrates_to_dots`).

## Goal

The daily 08:00 memory triage digest reaches Dots. Today the live job
`memory-approve-queue` (id `e17896f4bd01`) has `deliver: "origin"`, which
resolves to the Telegram chat the job was first created from, so the digest
still lands in Telegram while the other memory jobs already deliver to Dots.

## Root cause (verified by reading the seed, not by the issue text alone)

1. `modules/hermes/50-seed-defaults`, memory-approve-queue block (lines
   1641-1800): `DEFAULTS` sets `"deliver": "dots"` (line 1753), but that
   applies only when the job is created. The existing-job branch
   (lines 1757-1796) migrates only the `MANAGED` fields
   (prompt/script/skills/skill) plus the one legacy 09:00 schedule — it never
   touches `deliver`. An existing job keeps whatever it was created with.
2. The one-time Telegram→Dots migration at the end of the same file
   (lines 2452-2475) rewrites only `deliver == "telegram"`. It skips `origin`
   and `None`, and it already ran on production (its marker file
   `.telegram-to-dots-migrated` is created on first boot after that code
   shipped), so it cannot fix this job now.
3. The pattern for the fix already exists in the same file: `ops-log-issues`
   (lines 1498-1500) migrates an existing job off `None`/`telegram`/`origin`
   while preserving an explicit operator route such as Slack.

## Change

### 1. `modules/hermes/50-seed-defaults` — migrate the existing job, per job

In the memory-approve-queue existing-job branch, after the legacy-schedule
block (after line 1791, before the `if changed:` print at line 1792), add the
ops-log-issues guard with the Dots target and a `deliver_extra` drop (the
issue requires the drop; the one-time migration at line 2467 already drops it
the same way):

```python
    # Older seeds used Telegram then origin, neither reliable without a source chat.
    # Preserve explicit operator routes such as Slack.
    if existing.get("deliver") in (None, "telegram", "origin"):
        existing["deliver"] = "dots"
        existing.pop("deliver_extra", None)
        changed.append("deliver")
```

Apply the identical guard, with the job's own target, to every other seeded
job that could still sit on a legacy value (table below). The guard is a
no-op for a job already on `dots` or on an explicit route, so no live read is
needed before the build, and the boot log (`migrated: deliver`) shows which
jobs actually moved.

Do NOT touch the one-time migration at lines 2452-2475: it already ran on
production, and on a fresh install the seeds already default to `dots`.
Do NOT refactor the guard into a shared helper: the file already repeats this
shape per job (ops-log-issues, finance-portfolio-sync, ops-github-token-refresh),
and a helper would be a bigger diff for no behaviour gain.

### 2. Seeded jobs still on `origin` — move / stay

Seed analysis at base a1c9ca7 (DEFAULTS target for new jobs; whether the
existing-job branch migrates `deliver`):

| Job | New-job target | Existing-job deliver migration today | Action in this PR |
|---|---|---|---|
| memory-approve-queue | dots | none — **confirmed live on `origin`** | move to dots (the fix) |
| persona-reflection | dots | none | move to dots |
| memory-mnemosyne-forget | dots | none | move to dots |
| memory-compact | dots | none | move to dots |
| wiki-finance-refresh | dots | none | move to dots |
| wiki-repo-docs | dots | none | move to dots |
| wiki-due-reminders | dots | none | move to dots |
| proactive-tick | dots | none | move to dots |
| gtasks-clear-completed | dots | none | move to dots |
| sgd-myr-monthly | dots | none | move to dots |
| hermes-board-listener | dots | none | move to dots |
| proactive-tick-volume | dots | forced via MANAGED `deliver: dots` | none — already forced |
| muse-requests | dots | forced via MANAGED `deliver: dots` | none — already forced |
| gemini-board | dots | forced via MANAGED `deliver: dots` | none — already forced |
| ops-log-issues | local | already migrates legacy → local | none |
| finance-portfolio-sync | local | already forces local | none |
| ops-github-token-refresh | local | already forces local | none |
| memory-backup, persona-sync, memory-mnemosyne-vacuum | local | n/a — local never reaches Telegram | none |
| skills-merge-proposals | telegram | n/a | **stays on Telegram on purpose** — approvals reply to the Telegram message; Dots keeps no reply context (seed line 2384) |

The PR reports back the final list: which of the ten "move" jobs actually
changed (boot log + post-deploy jobs.json read), as the issue asks.

### 3. `modules/hermes/tests/test-50-seed-defaults.sh` — test the migration

Extend the existing file using its own `extract_seed_block` /
`run_seed_python` helpers (same shape as the hermes-board-listener migration
section). New section "memory-approve-queue deliver migration":

- Prime jobs.json with `memory-approve-queue` on `origin` (with
  `deliver_extra` set), run the real seed block, assert `deliver` is `dots`
  and `deliver_extra` is gone. Test id:
  `test_50_seed_defaults.memory_approve_queue_origin_migrates_to_dots`.
- Same for `telegram` and for a missing `deliver` (`None`): both become `dots`.
- An explicit other route (e.g. `deliver: "slack"`) is preserved, and a job
  already on `dots` is untouched.
- Second run is idempotent: still one job, still `dots`.
- One assertion per other moved job (same harness, that job's seed-block
  marker): an `origin` job becomes `dots`. `skills-merge-proposals` keeps
  `telegram` — assert it is NOT moved.

No other test file changes. No production code besides the seed guards.

## How the seed change reaches live jobs.json (deploy path)

`modules/hermes/50-seed-defaults` is copied into the hermes image at
`/etc/cont-init.d/50-seed-defaults` (`modules/hermes/Dockerfile:120-121`) and
runs at container boot. Merging the PR triggers `.github/workflows/deploy.yml`
(`deploy-hermes`; a change under `modules/hermes/` selects the hermes
component), which rebuilds the image and restarts the container through the
normal deploy; on boot the seed migrates the existing jobs in
`/opt/data/cron/jobs.json` in place. No hand edits to jobs.json, no restart,
rebuild or pull on production by the worker — the deploy does it.

## Verification (done-when, for the build/PR)

1. CI green on the PR head, including `test-50-seed-defaults.sh`.
2. After the deploy, read `/opt/data/cron/jobs.json` on the host
   (friday-claude; the build worker has no host access): `memory-approve-queue`
   shows `deliver: "dots"` with no `deliver_extra`; each other moved job
   shows `dots`; `skills-merge-proposals` still shows `telegram`.
3. The next 08:00 run's digest arrives in Dots (or the run is `[SILENT]` on
   an empty queue — either way nothing lands in Telegram).
4. The PR reports the list of jobs that were on `origin` and what happened to
   each, as the issue asks.

## Risks and limits

- A job an operator deliberately pointed at Telegram for a reason other than
  a reply would be moved to Dots by the guard. Only `skills-merge-proposals`
  is documented as reply-dependent, and it is excluded; the guard preserves
  any explicit non-legacy route (e.g. Slack), so only the three legacy values
  move.
- The migration runs on every boot but only fires on the legacy values, so a
  later dashboard change to a legacy value would be re-moved on the next boot
  — the same one-way property the ops-log-issues guard already has.
- Out of scope: the one-time migration block, the deploy itself, any host
  read/write by the build worker, and re-running the triage job.

## Test command (build phase)

Run only the targeted file locally:
`modules/hermes/tests/test-50-seed-defaults.sh`. No full suite locally; CI
runs the rest.
