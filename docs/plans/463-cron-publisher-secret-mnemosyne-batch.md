QUESTIONS
q: Does requiring a digit or an explicit separator after the account-keyword group weaken the secret filter for alpha-only space-separated identifiers such as "account ABCXYZ"? | assumption: accepted tradeoff — space plus a plain word is ordinary prose ("reference the", "account holder"), so that shape cannot be blocked without blocking normal sentences; digit-bearing and separator forms ("account 4605", "ref: ABCDEF", "acct_id=SG-4821") stay blocked, and every other secret pattern is unchanged.
q: What batch size and ordering for mnemosyne-forget candidates? | assumption: 40 per run, mirroring memory-approve-queue's oldest-40 precedent in 50-seed-defaults; rejected_proposal, then noise, then expired, then superseded, because apply re-verifies the first three deterministically in code and superseded needs the agent's semantic judgement.
q: Is a backlog beyond the shown batch a failed run? | assumption: no — the backlog drains one batch per weekly run; the seed prompt will say so, and mark_reviewed already only records candidates present in the candidates file, which after the cap is exactly the shown batch.

# Plan: unblock ops-log-issues publisher; bound mnemosyne-forget batches (#463)

## Evidence (live Hermes, 2026-12-09, via API)

Dots "Needs attention" listed 5 FAILED jobs. Three were operational and are
already fixed on the host (board-listener resumed and ok, gtasks-clear-completed
ok after Google quota reset, wiki-finance-refresh re-run ok). The remaining two
share this change:

1. `ops-log-issues` (streak 8): `_publish_cron_failure` returned `blocked` for
   the wiki-finance-refresh finding. Reproduced locally: `_SECRET_RE` matches
   `refresh` in `wiki-finance-refresh` — the account/ref alternative in
   `modules/hermes/plugins/log-issue-triage/__init__.py:57` has `\b` before the
   keyword (the hyphen supplies it) and then accepts any `[A-Z0-9]` value, so
   `ref` + `esh` matches. Same shape false-positives on accountant, membership,
   customer-facing, and "reference the".
2. `memory-mnemosyne-forget` (2026-12-06 run): the gate wrote every unreviewed
   candidate (399 then; 90 on 2026-12-09) to the candidates file, the agent must
   judge each in one run, it assessed only the mechanical rejected_proposal rows
   and self-reported partial. `cmd_apply`'s `mark_reviewed` records every shown
   candidate, so unassessed rows are silently recorded as reviewed.

## Changes

1. `modules/hermes/plugins/log-issue-triage/__init__.py` — segment 4 of
   `_SECRET_RE`: after the keyword group and its optional `number|no|id`
   suffix require `(?![A-Za-z])` (the whole label phrase is a word, not a
   prefix of one — placing the guard after the suffix keeps glued labels
   `accountNumber=`, `refId:`, `memberNo=` blocked while `refresh`,
   `accountant`, `membership` fail it), and before the value require a
   lookahead of `(?:[:=#-]\s*)?[A-Z0-9_-]*\d` (digit-bearing value) or
   `[:=#]\s*[A-Z0-9]` (explicit separator). Nothing else in the regex
   changes. All callers (`_run` redaction, `_cron_finding`, `_publish`,
   `_publish_cron_failure`, reproducer guard) share the one compiled
   pattern, so one fix covers all.
2. `modules/hermes/scripts/mnemosyne_forget.py` — `cmd_candidates`: sort
   unreviewed candidates by hint priority (rejected_proposal, noise, expired,
   superseded) then id, and write at most `CANDIDATE_LIMIT = 40`.
   `mark_reviewed` needs no change: it already records only the file's rows.
3. `modules/hermes/50-seed-defaults` — mnemosyne-forget prompt: state the file
   holds at most 40 candidates, mechanical kinds first, more may wait for the
   next run, and a remaining backlog is not a failed/partial run.

## Tests (first three RED-recorded before plan; ordering test added at implementation, RED by the tests-gate mutation control)

- `test_cron_publication_not_blocked_for_refresh_job_name` — end-to-end
  `_publish_cron_failure` for a wiki-finance-refresh finding verifies.
  Base: `blocked`.
- `test_secret_filter_ignores_ordinary_words_starting_with_keywords` — the
  five ordinary-word shapes pass; account/member/acct_id/ref blocked shapes
  still match, including glued labels `accountNumber=ABCDEF`, `refId: ABCDEF`,
  `memberNo=ABCDEF` (blocked at base too — preservation cases pinning the
  guard placement). Base: matches `refresh`.
- `test_candidate_hints_ordered_mechanical_first` — two rows per hint
  (rejected_proposal, noise, expired past one-off, superseded correction pair)
  written in id order that differs from hint order; assert the file lists
  rejected, noise, expired, superseded. Base: id order.
- `test_candidates_capped_mechanical_first_and_only_shown_marked_reviewed` —
  50 candidates yield a 40-row file, mechanical hints first; keeping all rows
  marks only those 40 reviewed, leaving 10 for the next run. Base: 50 rows.

## Rollout

Merge to main; existing CI deploys Hermes to the laptop (never by hand). Then
trigger `memory-mnemosyne-forget` once via the Hermes API (first capped batch,
mechanical rows) and `ops-log-issues` once scheduler health is clean; verify
both `last_status: ok` in jobs.json. Weekly runs drain the remaining backlog.

## Non-goals

No change to gtasks quota handling (retry already exists; Dec 1 was a daily
quota exhausted before the run), board-listener pause/resume logic, or
wiki-finance-refresh prompts — those three jobs are green on the host.
