QUESTIONS
q: Is narrowing the digit-run branch acceptable, given it exists to catch account/phone numbers? | a: Assumption: yes. Standalone digit runs (spaces/punctuation/end bounded) still match, including the existing "+1-202-555-0123" and "2025550123" cases. Only digit runs glued to letters/digits (hex job IDs, finding-ID hashes, SHAs) stop matching; those IDs are already published verbatim in verified scheduler issues (#227-#230), so they are not the secrets this filter protects.
q: Must ops-log-issues be excluded from its own health check to break the self-failure loop? | a: No. During a run the latest execution row for ops-log-issues is its own current claimed/running row, which _cron_health already handles via the active-execution branch (covered by test_cron_health_ignores_previous_status_of_active_execution). The previous-failed-row self-finding only appears when _cron_health is evaluated outside a run. Once publication is no longer blocked, a run completes and the loop ends without a name-based exclusion.
q: How does the fix reach the running Hermes container? | a: Assumption: normal path only — merge to main, GitHub Actions CI/CD owns image build/deploy. No manual container edit, rebuild, or restart in this change.

# Plan: secret filter must not match digit runs inside hex IDs

## Problem (verified live, 2026-12-11)

`ops-log-issues` failed Dec 10 18:30 and Dec 11 00:40 with
`incomplete: scheduler publish blocked for 1 finding; scheduler health degraded`.

- Laptop reboot Dec 10 09:26 SGT made five morning jobs `invocation_late`; all
  completed in the 09:27 catch-up burst. Issues #227-#230 were published and
  closed as transient.
- `wiki-repo-docs` (job_id `8962846c8370`) never published: its body trips
  `_SECRET_RE` in `modules/hermes/plugins/log-issue-triage/__init__.py`. The
  digit-run branch matches the leading `8962846` of the job ID. Reconstructed
  body tested against the live plugin: only wiki-repo-docs matches.
- Blocked publish → `[CRON_FAILURE]` → execution row `failed` → repeat every
  run while the finding persists. The finding identifier is deterministic
  (`fd431cec89e7abb6e3cd06510423a287`), so it blocks identically every run.

## Goal

Scheduler findings publish (or dedupe) regardless of digit runs embedded in
hex job/finding IDs, while standalone phone/account digit runs stay blocked.
No change to prompts, tools, or health semantics.

## Approach

### 1. Shared filter (`modules/hermes/plugins/log-issue-triage/__init__.py`)

One definition of `_SECRET_RE` feeds every caller (`_publish`,
`_publish_cron_failure`, `_reproduce`, `_run` redaction, `_cron_finding`
detail sanitization) — fix it once there. In the digit-run branch only:

- Leading guard `(?<!\d)` → `(?<![A-Za-z0-9])`.
- Trailing guards `(?!\d)` → `(?![A-Za-z0-9])` on both the
  `(?:\d{3,4}(?:[\s./-]\d{2,4}){1,3}|\d{7,12})` group and the `\d{10,15}`
  alternative.

Standalone digit runs bounded by non-alphanumerics still match. Digit runs
glued into an alphanumeric token (hex IDs, hashes) no longer do. The
spaced-digit branch and all keyword/token branches are unchanged.

### 2. Regression test (RED already recorded)

New `modules/hermes/tests/test_log_issue_triage_secret_ids.py`:

- `test_cron_publication_allows_hex_job_id`: publishes the exact
  wiki-repo-docs finding (job `8962846c8370`, finding
  `fd431cec89e7abb6e3cd06510423a287`) with a fake `gh`; expects `verified`.
  Fails at base with `blocked` (recorded via `loop.py repro`).
- `test_secret_re_still_blocks_standalone_digit_runs`: standalone phone forms
  still match; the hex job-ID line does not.

## Verification

- `.venv/bin/python -m unittest discover -s modules/hermes/tests -p 'test_log_issue_triage_*.py' -v`
- Existing `test_publication_blocks_phone_and_short_account_identifiers`
  must stay green (standalone runs still blocked).
- Post-merge: next `ops-log-issues` run publishes/dedupes without a blocked
  finding and completes; no manual deploy steps from this change.

## Out of scope

- No ops-log-issues self-exclusion (see QUESTIONS).
- No prompt, seed, or collector changes.
- No change to `_cron_finding` identity or dedupe semantics.
