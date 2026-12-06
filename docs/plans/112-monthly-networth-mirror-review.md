QUESTIONS
q: Is `0 9 1 * *` evaluated in Asia/Singapore? | a: yes — existing seeds use SGT display strings ("1st of the month 9am", "last weekday of the month 8pm") and SETUP.md/design.md document schedules in SGT; the plan keeps the same convention.
q: Are `networth-mirrors` and `llm-wiki` available to the job at runtime? | a: yes — networth-mirrors is baked from modules/hermes/skills/ into /opt/data/skills by 50-seed-defaults:175-180; llm-wiki is a codex-router-owned skill synced by modules/hermes/scripts/sync-codex-router-skills.sh from /opt/data/.codex-router-skills, and the wiki-repo-docs / wiki-finance-refresh seeds already name it in MANAGED skills. The prompt still carries the [CRON_FAILURE] convention if a listed skill is not found at runtime.
q: What is the job name? | a: `networth-mirror-review` — no schedule in the name (50-seed-defaults:570 rename note: names say what the job does, so a schedule change never makes a name wrong).
q: Who verifies the seeded job live after deploy, since the build worker has no host access? | a: friday-claude reads live /opt/data/cron/jobs.json on the host and reports back (precedent: docs/plans/87-memory-approve-queue-dots.md Q&A line 4); the PR's done-when names that read.
q: Does the sgd-myr-monthly legacy migration (`0 9 1 * *` → last-weekday) touch the new job? | a: no — that migration matches only the job named `sgd-myr-monthly` (50-seed-defaults:1409); the new job's default `0 9 1 * *` is its own, and the new seed block must not include a legacy-schedule rewrite.
q: How does the run tell an SGD-copy-of-MYR exchange-rate gap (sgd-myr-monthly's job) from a real mirror gap? | a: the networth-mirrors skill already says so — an exchange-rate gap on an SGD copy of ringgit money is left to the monthly SGD→MYR job; the prompt repeats that rule and the run only asks about non-FX gaps.
q: What is the Dots delivery channel, exactly? | a: `deliver: "dots"` in jobs.json (the approved channel; SETUP.md/design.md cron tables list sgd-myr-monthly and the other monthly jobs on dots). No guessed destination; the prompt sends one Dots message only when action is needed, [SILENT] otherwise, [CRON_FAILURE] first line on failure — the conventions the wiki-repo-docs seed already uses.
q: How does the monthly run find its own Job id for the notepad write, with no script to print one? | a: it reads `/opt/data/cron/jobs.json` for the job named `networth-mirror-review` — the seed assigns each job an `id` (uuid hex, sgd-myr-monthly block), the same lookup `proactive-tick.py` `own_job_id()` does; the scheduler injects the notepad into every run (`proactive-tick.py:35`).

## Intent

Seed one monthly Hermes scheduled job, `networth-mirror-review`, that proactively reviews net worth account mirrors at 09:00 Asia/Singapore on the 1st of each month and brings the owner one concise, evidence-based message only when action is needed. Tracked by friday-persona #112 (raised by Hermes, agent:friday).

## Current behaviour (measured at `1fccbb2`)

- Mirror mismatches are only reviewed when the owner sends the net worth app's "Ask Friday to fix" message. `modules/hermes/skills/networth-mirrors/SKILL.md` describes that reactive flow: read `GET http://127.0.0.1:8301/api/networth` (or `?refresh=1`), read the wiki page `entities/accounts/networth-mirrors.md` first, ask for evidence in one message, propose one table, write nothing until the owner approves.
- No monthly job touches mirrors. The closest jobs: `sgd-myr-monthly` (`0 20 25-31 * *`, last weekday 20:00) proposes the SGD→MYR transfer allocation and forex revaluation and explicitly owns exchange-rate gaps on SGD copies of ringgit money; `wiki-finance-refresh` (Mondays 04:00) refreshes wiki finance facts and sends the weekly report; `finance-portfolio-sync` (daily 14:30, no_agent) imports IBKR trades into PP; `gtasks-clear-completed`, `notion-monthly-bills-reset` and `actual-backup` run on the 1st at 07:00 / 00:00 / 00:00 and do not touch mirrors.
- The seeded-job mechanism is `modules/hermes/50-seed-defaults`, run on every boot: each job is a `python3 <<'PYEOF'` block that reads `/opt/data/cron/jobs.json`, appends the job when absent, migrates only the MANAGED fields (prompt/skills/skill/script) on an existing job, preserves a dashboard-edited schedule/enabled/deliver, writes atomically (tmp file + `os.replace`), and refuses a corrupt jobs file instead of treating it as empty. MANAGED vs DEFAULTS split is the sgd-myr-monthly block at `50-seed-defaults:1338-1455`.

## Target design

One new seed block in `modules/hermes/50-seed-defaults`, placed directly after the sgd-myr-monthly block (the other finance seed), copying that block's shape line for line and changing only the job-specific values:

- Job name `networth-mirror-review`. MANAGED: `prompt` (below), `skills: ["networth-mirrors", "llm-wiki"]`, `skill: "networth-mirrors"`, `attach_to_session: True`. No `script`, no `no_agent` — this is an agent job like sgd-myr-monthly.
- DEFAULTS (new jobs only; an existing job keeps its dashboard schedule/enabled/deliver): schedule `{"kind": "cron", "expr": "0 9 1 * *", "display": "1st of the month 9am"}`, `schedule_display` the same, `enabled: True`, `deliver: "dots"`. No legacy-schedule migration: the only legacy value ever rewritten is sgd-myr-monthly's own `0 9 1 * *` (its old default), matched by job name, so it cannot touch this job. The deliver migration follows the sgd-myr-monthly pattern: only `None`/`telegram`/`origin` move to `dots`; an explicit operator route (e.g. Slack) is preserved.
- The prompt (verbatim in the seed, same shape as sgd-myr-monthly's):

  > Monthly net worth mirror review. Follow the networth-mirrors skill and the llm-wiki skill.
  >
  > 1. Refresh the net worth app from its sources: `GET http://127.0.0.1:8301/api/networth?refresh=1` from the hermes container, and read `rows` (mirrors: `mirror.of/why/currency/value/target/diff/ok`; counted accounts: `mirrored_by`) and `checks` (one "Mirror: …" check per mirror). Treat currency-specific Actual balances and PP investment holdings as the relevant source types.
  > 2. Read the wiki first: `entities/accounts/networth-mirrors.md` and the related account pages under `entities/accounts/` (llm-wiki skill, wiki SCHEMA.md). Note which mismatches the wiki already settles, which open reconciliation work exists (including friday-persona #111, zero-cost inbound delivery — a separate issue, do not take it over), and whether the monthly SGD→MYR job already owns the gap (an exchange-rate gap on an SGD copy of ringgit money is left to that run).
  > 3. For each mismatch the wiki does not settle, judge only what the evidence settles: never infer truth, cause, settlement or transactions from a discrepancy alone; never assert equal balances are proof of underlying reconciliation. Distinguish stale, pending and missing source data using each account's last reconciled date, last transaction date and price date from the refresh. Note freshness: a figure whose sources are unreachable or older than the last check is reported as unverified, not as a mismatch.
  > 4. Consolidate every statement/figure request and unresolved blocker into ONE short Dots message, one line per account, with dated amounts, following the skill's "What to ask for" table. Do not repeat a request for evidence already provided. If all checks pass, reply exactly [SILENT] so no message is sent.
  > 5. Do not write anything to Actual Budget or Portfolio Performance in this run. No booking, deletion, revaluation, reconciliation, portfolio mutation, money movement, or message to a third party. Writes happen only after the owner approves a proposal in the session, following the skill's proposal table and fix steps exactly as approved.
  >
  > 6. Notepad: this job keeps a notepad across runs (shown as `## Job notepad` once it has entries). Keep a `reported` key: what you already asked for. In step 4, never repeat an item listed there unless something about it changed. After you send a message, set it to one `YYYY-MM-DD: <item>` entry per item you asked for, separated by `; `, keeping only the last 7 days. Write it only with `/opt/hermes/bin/hermes cron notepad <Job id> set reported "<value>"`, using this job's id from `/opt/data/cron/jobs.json` (the job named `networth-mirror-review`).
  >
  > FAILURE: when a required step failed (a tool or script error, a listed skill not found, the net worth app or a source unreachable), make the first line of your reply exactly [CRON_FAILURE], then report what failed. Never reply [SILENT] after a failed step.

- No new script, no new skill, no new gate script: the 1st-of-month 09:00 fire needs no last-weekday gate, and the prompt's own steps are the whole job. (Ponytail: the sgd-myr-monthly block plus one prompt is the entire change; a helper script would be a second place to maintain the same logic.)
- No change to `modules/hermes/skills/networth-mirrors/SKILL.md`: the monthly run follows the skill as written. If the build finds the skill cannot express a monthly-run step, that is a review finding, not a silent skill edit — the skill is shared with the reactive flow.

## Files to change

| File | Change |
|---|---|
| `modules/hermes/50-seed-defaults` | One seed block after the sgd-myr-monthly block (~120 lines: prompt + MANAGED/DEFAULTS + seed/migrate + atomic write), copying that block's shape. |
| `modules/tests/test_networth_mirror_review_seed.py` (new) | Python unittest mirroring `modules/tests/test_sgd_myr_monthly_seed.py`: extracts the real seed block from the seed file (never a copy), runs it against a temp jobs.json. Tests: `test_seeds_review_job_and_keeps_dashboard_edits`, `test_second_run_is_idempotent`, `test_corrupt_jobs_file_refused`, `test_no_duplicate_job_on_reboot` (seed twice, still one job). |
| `modules/hermes/tests/test-50-seed-defaults.sh` | Add the new job's marker to the origin→dots migration loop (`networth-mirror-review|# Seed networth-mirror-review`), reusing `extract_seed_block` / `prime_job` / `job_deliver_state`. |
| `scripts/check-docs-drift.sh` | Bump the seeded-job count in check 5 from 23 to 24 (the new job is the 24th seed job; the same check also cross-checks the new SETUP.md/design.md rows the plan already adds). |
| `SETUP.md`, `design.md` | One row each in the cron-jobs table, next to sgd-myr-monthly: name, `0 9 1 * *` 1st of the month 09:00, "Monthly net worth mirror review (networth-mirrors skill; proposal only, writes only after approval)". |

## Tests

CI already runs both suites: `python -m unittest discover -s modules/tests -p 'test_*.py'` (`.github/workflows/test.yml:148`, picks up the new file with no workflow change) and `bash modules/hermes/tests/test-50-seed-defaults.sh` (`test.yml:171`).

Named test ids (TDD, RED first against the base commit, then GREEN):

- `test_networth_mirror_review_seed.NetworthMirrorReviewSeedTest.test_seeds_review_job_and_keeps_dashboard_edits` — fresh jobs.json seeds exactly one job named `networth-mirror-review` with schedule `0 9 1 * *`, deliver `dots`, skills `["networth-mirrors", "llm-wiki"]`, `attach_to_session` True, no `no_agent`; prompt contains "Do not write anything" and "[CRON_FAILURE]"; then a dashboard edit (enabled False, schedule `0 10 1 * *`, stale prompt) survives a re-seed except the prompt, which refreshes to the managed text.
- `test_networth_mirror_review_seed.NetworthMirrorReviewSeedTest.test_second_run_is_idempotent` — seeding twice leaves exactly one job with the same id.
- `test_networth_mirror_review_seed.NetworthMirrorReviewSeedTest.test_corrupt_jobs_file_refused` — a jobs.json that is not valid JSON exits non-zero and the file bytes are unchanged (the seed must never wipe every cron job).
- `test_networth_mirror_review_seed.NetworthMirrorReviewSeedTest.test_no_duplicate_job_on_reboot` — same as idempotence but with a pre-existing job carrying a dashboard-chosen schedule; the schedule is preserved and no second job appears.
- `test-50-seed-defaults.sh` — `networth-mirror-review origin migrates to dots` (via the shared loop) and the existing `skills-merge-proposals keeps telegram` assertion still passes (the deliver migration must not leak to other jobs).

No live Hermes, Actual, PP or Dots call is made by any test: the seed block is executed against a temp file, exactly like `test_sgd_myr_monthly_seed.py`. A test whose only named files are documentation is not a test; these name the seed file and the temp jobs file.

## Verification (build stage, not plan stage)

1. `python -m unittest discover -s modules/tests -p 'test_*.py'` green; `bash modules/hermes/tests/test-50-seed-defaults.sh` green; `bash scripts/check-docs-drift.sh` green; `bash -n modules/hermes/50-seed-defaults` (shell syntax) and the PII scan clean (no account numbers, balances or secrets anywhere — the prompt and tests use only generic account keys like `actual:<budget>:<account>`).
2. Schedule/timezone: the seeded expr is `0 9 1 * *` with display `1st of the month 9am`, the same convention as the other SGT monthly jobs; confirm no other monthly 1st-of-month job fires at 09:00 on the 1st (the 1st-of-month jobs are 00:00 actual-backup / notion-monthly-bills-reset and 07:00 gtasks-clear-completed). Accepted overlaps at 09:00 on the 1st: proactive-tick (hourly `0 8-21 * * *`, fires 09:00 daily) and proactive-tick-volume (Sundays `0 9 * * 0`, fires 09:00 when the 1st is a Sunday) — different cadence and purpose, no collision.
3. Boot idempotence is proved by the tests above (seed twice, one job). Live-existing migration is proved by the dashboard-edits test (existing job keeps its schedule/enabled, managed prompt refreshes).
4. No-op / no-alert behaviour: the prompt's [SILENT] path is the only no-message path and it is unreachable after a failed step (the FAILURE line forbids it); the build re-reads the prompt text to confirm both lines are present.
5. Post-deploy live check (done-when, not build): after the PR merges and deploys through normal CI/CD, friday-claude reads live `/opt/data/cron/jobs.json` on the host and confirms one `networth-mirror-review` job with expr `0 9 1 * *`, deliver `dots`, skills `["networth-mirrors", "llm-wiki"]`, and reports back in friday-persona #112. No manual restart, no manual production edit. The first live fire is 1 Jan 2027 09:00 SGT (or the next 1st after deploy); the run does not fake a fire to prove it.
6. Missing/unreachable sources, source freshness, approval gate, repeat bound and safe delivery are prompt behaviours, verified at build only by reading the prompt against the skill (steps 3–6 above) — they cannot be executed without live sources, and the plan does not ask for a live fire. The [CRON_FAILURE] line is the observable failure signal.

## Finance / workflow safety (for independent Claude review)

- **Proposal only, approval-gated writes.** The job's prompt forbids every financial write in the run ("Do not write anything to Actual Budget or Portfolio Performance in this run") and the skill forbids writing until the owner approves a proposal table in the session. The seed carries no `no_agent` script that could write on its own; the only code the change adds is the seed block, which writes jobs.json, never a finance record.
- **No inference from a discrepancy.** The prompt repeats the skill's never-guess rule verbatim in scope: no truth, cause, settlement or transaction is inferred from a gap, and equal balances are never asserted as proof of reconciliation. The run asks for evidence; it does not settle anything itself.
- **No money movement, no third parties.** The prompt forbids booking, deletion, revaluation, reconciliation, portfolio mutations, money movement and messages to third parties. The only outbound message is one Dots message to the owner, only when action is needed.
- **No private data in the repo.** The change adds no fixtures, logs or docs containing account numbers, balances or secrets. The PII scan (`scripts/check-no-pii.py`, CI `pii-scan.yml`) runs on the PR. The prompt uses only generic key shapes from the skill.
- **Seed safety (workflow).** The block refuses a corrupt jobs file (exits, file untouched) instead of treating it as empty — the failure mode that would wipe every cron job. It writes atomically (tmp + `os.replace`). It migrates only its own job by name; MANAGED fields refresh the prompt/skills, DEFAULTS never overwrite a dashboard-edited schedule/enabled/deliver. A second boot run is a no-op (proved by test). No legacy-schedule rewrite is included, so the sgd-myr-monthly `0 9 1 * *` migration cannot fire on this job.
- **Dedup, not duplication.** The prompt defers exchange-rate gaps to sgd-myr-monthly, notes open work (#111) without taking it over, and does not repeat the wiki-finance-refresh weekly report (that job sends the weekly report; this job sends one message a month, only when action is needed). If both a wiki-finance-refresh report and this review land in the same week, they cover different facts (weekly finance facts vs mirror mismatches) and the review still consolidates into one message.
- **Failure visibility.** A failed step reports `[CRON_FAILURE]` as the first line instead of going silent, so a missing skill, an unreachable net worth app, or an unreachable source is visible rather than looking like "all checks pass".
- **What this change does NOT do.** It does not implement DELIVERY_INBOUND or any PP transaction support (#111, agent:claude, untouched). It does not change the net worth app, the networth-mirrors skill, any existing job's schedule, or any deployment config. It does not touch credentials, workflows, deploy scripts or auth. It is a seed-only change: the job fires first on the next 1st of the month after deploy.

## Risks / non-goals

- The first live fire cannot be observed before merge (next 1st after deploy); the plan accepts the seed tests + post-deploy live read as the verification, and a bad prompt would surface as a [CRON_FAILURE] message, not a silent wrong write — the prompt cannot write.
- Cron expr timezone is a convention (SGT), not a schema-validated field; if the scheduler ever evaluated exprs in UTC, the job would fire at 01:00 UTC = 09:00 SGT only by the current convention. The build checks the convention against the other monthly jobs rather than re-proving the scheduler.
- `llm-wiki` is named in MANAGED skills; if the skill were ever retired from codex-router, the sync script would prune it and the job would fail loudly with [CRON_FAILURE] rather than silently skipping the wiki read.
- Out of scope: implementing #111, changing the net worth app or its refresh, changing sgd-myr-monthly, adding a gate script, touching the Dots delivery implementation.

## Done-when mapping (friday-persona #112)

| Done-when item | Plan coverage |
|---|---|
| Monthly agent-prompt job, loads networth-mirrors + llm-wiki, refreshes app, inspects mismatch/missing-data/freshness/open work/wiki facts | Prompt steps 1–2; seed MANAGED skills |
| Deduplicate with monthly FX reconciliation and other jobs | Prompt step 2 defers FX gaps to sgd-myr-monthly; dedup section; no other monthly 1st-of-month job at 09:00 |
| Currency-specific Actual balances + PP holdings as source types; never infer truth/cause/settlement/transactions; equal balances ≠ proof | Prompt steps 1, 3; safety section |
| One owner message with dated amounts only when action needed; no repeated requests; stale/pending/missing distinguished; approved Dots channel; silent when all pass | Prompt steps 4 and 6 (notepad `reported` key bounds repeats across months), [SILENT]; deliver dots |
| Gather evidence, combined proposal, wait for approval before financial writes; no auto book/delete/revalue/reconcile/mutate/move money/message third parties; no private data in repo | Prompt step 5; safety section; PII scan |
| Established seeded-job mechanism; no duplicate jobs on reboot/deploy; preserve user-edited schedule/delivery; managed vs seed defaults distinguished | Seed block copies sgd-myr-monthly pattern; tests |
| Test schedule, timezone, boot idempotence, live-existing migration, no-op/no-alert, missing/unreachable sources, freshness, approval gate, safe delivery | Tests + verification 1–6 |
| PR + CI verified; check seeded job after normal deployment without manual restart | Verification 5 (friday-claude live read) |
| Claude independently reviews finance/workflow safety | Safety section above, written for that review |
