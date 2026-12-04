# Plan: Hermes board-listener cron (friday-persona #54)

Issue: https://github.com/darrencjh8/friday-persona/issues/54
Repo: darrencjh8/friday (PUBLIC)
Base: main at daa753f (fix(hermes): upgrade to v0.23.6 and port the build patches to the persistence package (#381))
Change kind: feature

## QUESTIONS

q: Should the listener follow the muse-requests script pattern (small script, state file, print lines → Dots cards) as issue #54 suggests? | a: No. That pattern delivers to the owner, not to Hermes: muse-requests.py prints a line the Dots adapter turns into a Buy/Refuse card for the owner (modules/hermes/scripts/muse-requests.py, docstring). A card to the owner cannot make Hermes reply in the issue. The pattern that runs Hermes is the agent-prompt cron (wiki-finance-refresh, proactive-tick): the cron invokes the Hermes agent with a prompt, the agent acts, the result goes to Dots. The plan uses the agent-prompt pattern and records this deviation.
q: Does the new job use interval or cron-expr scheduling? | a: Interval, minutes 10. The cited template (muse-requests) is an interval job: schedule {"kind": "interval", "minutes": 10, "display": "every 10m"} (modules/hermes/50-seed-defaults:2217-2220). The issue's "schedule.expr" wording does not apply to this template; there is no expr to update.
q: What counts as a Hermes-addressed item (the trigger)? | a: An open issue in darrencjh8/friday-persona labelled agent:hermes. No agent:hermes label exists today (label list verified 2026-12-04: agent:claude, agent:friday, agent:gemini only). Muse creates the label in friday-persona as a follow-up (reversible, not security-sensitive) and documents it in BOARD.md; neither is in the friday PR. The `question` label was considered and rejected: it is generic and would misfire on questions addressed to other agents. Mention-detection (parsing comments for "Hermes") was considered and rejected as out of scope (YAGNI): the explicit label is precise and matches BOARD.md's "exactly one agent: label; move it when the ball moves".
q: How does the listener avoid replying twice (state/dedup)? | a: No state file and no job-notepad entry. Dedup is by live issue state: the agent replies only when the issue is labelled agent:hermes AND Hermes has not replied since the last non-Hermes comment; after replying it moves the agent: label to the next owner (usually agent:friday) + status:ready, or status:in-review if the reply is a final answer. The posted "Hermes reply:" comment is the record. A follow-up question asked after Hermes replied needs the issue re-labelled agent:hermes (by whoever picks it up, normally Muse) — that is the documented limitation, not a state file.
q: Does the scheduler accept an agent cron job with no `script` field? | assumption: Yes. The prompt is the work; no pre-run snapshot is needed (the agent reads live via gh). All existing agent jobs in the seed carry a script, so this is unverified; the build verifies against the live scheduler job schema, and if a script is required, adds the smallest one (a gh issue list pre-check printing candidate numbers) without duplicating the agent's work.
q: Which skills does the agent job need? | a: None. The agent uses the gh CLI (available in the cron environment, as muse-requests proves) and the prompt carries the board rules. skills [] and skill None, following memory-mnemosyne-forget (modules/hermes/50-seed-defaults:1079, MANAGED skills [], skill None).
q: What cadence? | a: Every 10 minutes (interval). Matches muse-requests and gemini-board, the existing Hermes-side board polls (BOARD.md). Tighter would multiply agent-run cost (each tick is one Hermes agent invocation); hourly would let a handoff sit up to an hour. Schedule is a DEFAULTS field (set once on first install; operator-changeable on the dashboard without a code change).
q: How is failure reported (the issue says "exit non-zero on gh failure")? | a: Translated to the agent-cron convention: the prompt requires first line [CRON_FAILURE] when a required step failed (gh unavailable, API error), and never [SILENT] after a failure; [SILENT] when nothing needs a reply. This is the established convention on proactive-tick and the wiki jobs. There is no script, so there is no exit code to set.

## Goal

Add a Hermes-side cron job that polls darrencjh8/friday-persona for issues labelled agent:hermes every 10 minutes, and has Hermes reply in the issue (starting exactly "Hermes reply:", per friday-persona #4). Seed it in modules/hermes/50-seed-defaults so it survives redeploy. The repo change is the seed block + a seed-test section only. The host running-job update and the friday-persona label/BOARD.md follow-ups are explicitly out of the PR (see below).

## Fact-check evidence

- modules/hermes/scripts/muse-requests.py: no_agent script; prints one line per new request:purchase issue; the Dots adapter turns the line into a Buy/Refuse card for the owner; "Nothing is bought until the owner taps Buy; the agent then reads the issue itself." Exits non-zero when gh fails. It only READS (gh issue list) and never writes.
- modules/hermes/50-seed-defaults:2217-2220 (muse-requests block): schedule {"kind": "interval", "minutes": 10, "display": "every 10m"}, schedule_display "every 10m", MANAGED {"script": "muse-requests.py", "no_agent": True, "deliver": "dots"}. Interval, not cron-expr.
- Agent-prompt cron pattern, modules/hermes/50-seed-defaults: wiki-finance-refresh (~1848) and proactive-tick (~2118): MANAGED {prompt: PROMPT, script, skills/skill, attach_to_session: True}, DEFAULTS {schedule: {kind: "cron", expr, display}, schedule_display, enabled: True, deliver: "dots"}. No no_agent field: the cron invokes the Hermes agent with the prompt; the agent acts. Prompt conventions: reply [SILENT] when nothing to say; first line [CRON_FAILURE] when a required step failed; never [SILENT] after failure. proactive-tick also shows the job-notepad mechanism (hermes cron notepad) — not needed here (dedup is by live issue state, see QUESTIONS).
- modules/hermes/skills/hermes-troubleshooting/references/openclaw-cron-seed-pattern.md: two-step rule — update BOTH the running job (host, cronjob action) AND the seed file (PR), or the change silently reverts on next deploy. Seed job definition includes schedule + schedule_display; both must be updated. (For this interval job: schedule.minutes/display and schedule_display.)
- BOARD.md (friday-persona): Hermes row — posts as friday-hermes-agent, picks up issues labelled "— (raise-only)", "How it finds work: muse-requests reads request:purchase every 10 minutes". This row becomes stale when the listener lands; updating it is a friday-persona follow-up, not in this PR.
- friday-persona #4 (Hermes prompt): raise-only; "If asked a question in an issue, reply in that SAME issue starting exactly 'Hermes reply:', report live facts verbatim, or say you cannot read them — do not guess." "Do not solve, merge, or close."
- friday-persona labels (verified live 2026-12-04): agent:claude, agent:friday, agent:gemini; no agent:hermes. A `question` label exists but is generic.
- modules/hermes/skills/: no github-issues skill exists in this repo (the wiki-repo-docs job references that name, but it is not under modules/hermes/skills/), so the new job names no skill; it uses the gh CLI like muse-requests does.
- modules/hermes/tests/test-50-seed-defaults.sh: two test styles exist — extract-the-real-seed-block (ops-github-token-refresh) and inline-snippet-copy (memory-backup, finance-portfolio-sync). The extract style has no copy to drift.

## Design (the change)

1. New seed block in modules/hermes/50-seed-defaults, immediately after the muse-requests block (board-related jobs together). Job name: hermes-board-listener.
   - MANAGED = {"prompt": PROMPT, "attach_to_session": True, "deliver": "dots", "skills": [], "skill": None}
   - DEFAULTS = {"schedule": {"kind": "interval", "minutes": 10, "display": "every 10m"}, "schedule_display": "every 10m", "enabled": True, "deliver": "dots"}
   - Seed-or-migrate logic following the wiki-finance-refresh block: append on first install; on re-seed, migrate MANAGED fields in place; never revert schedule/enabled/deliver set by the operator; a corrupt jobs file refuses the write (never rewrite it as empty), following the muse-requests block's JSONDecodeError guard.
   - No `script` field (see QUESTIONS assumption; build verifies against the live scheduler schema).
2. PROMPT (drafted by the build; the following rules must appear in it verbatim in substance):
   - List open issues labelled agent:hermes in darrencjh8/friday-persona via gh; read each issue and its comments.
   - Skip an issue when Hermes has already replied since the last non-Hermes comment.
   - Otherwise reply in the issue starting exactly "Hermes reply:", reporting live facts verbatim, or saying it cannot read them — never guess (per #4).
   - After replying, move the agent: label to the next owner (usually agent:friday) and set status:ready; set status:in-review instead when the reply is a final answer to a question.
   - Reply exactly [SILENT] when nothing needs a reply. When a required step failed (gh unavailable, API error), make the first line exactly [CRON_FAILURE] and report what failed; never reply [SILENT] after a failed step.
   - Raise-only limits: never fix code, open a PR, close an issue, or send email/messages to other people. No personal details in any comment — say "the owner".
3. Tests: new "hermes-board-listener" section in modules/hermes/tests/test-50-seed-defaults.sh, using the extract-the-real-seed-block style (like ops-github-token-refresh): extract the block by its marker, run it against a temp jobs.json, and assert: name is hermes-board-listener; schedule kind is interval; minutes is 10; display and schedule_display are "every 10m"; deliver is dots; attach_to_session is True; no_agent is ABSENT (agent job, not no_agent); script is ABSENT; prompt contains "Hermes reply:", "friday-persona", "agent:hermes", "[SILENT]", "[CRON_FAILURE]". Assert idempotency (re-running the block leaves exactly 1 job). No new Python unit test file: there is no script.
   - Note on the issue's "three occurrences" claim: the seed-pattern doc says the test file holds the cron expression in "both the seed snippet copy and the assertion" yet "all three occurrences" — the count is not fixed. Using the extract-real-block style means there is no snippet copy to drift; the schedule is asserted from the real seed block only.
4. No changes in this PR to modules/hermes/scripts/muse-requests.py, modules/hermes/tests/test_muse_requests.py, BOARD.md, or friday-persona #4.

## Out of scope / follow-ups (not in the PR)

- Host running-job update: after the PR merges and deploys, Claude (host-side, BOARD.md test 1) updates the running job via the cronjob action and verifies live. NOT part of the PR.
- friday-persona side: Muse creates the agent:hermes label (gh, reversible) and updates BOARD.md's Hermes row ("How it finds work" gains the board-listener; document agent:hermes). NOT in the friday PR (different repo).
- Live verification: after the host deploy, a test handoff (label a test issue agent:hermes + status:ready) must be picked up and answered with a "Hermes reply:" comment within ~10 minutes (one tick), and the label moved to agent:friday. Until that passes, #54 stays open.

## CI / PR / merge

- Branch feat/54-hermes-board-listener (never main). Worker git identity: git -c user.name="Friday" -c user.email="354272786+friday-muse-agent[bot]@users.noreply.github.com".
- TDD: write the seed-test section first (RED: it fails — no hermes-board-listener block in the seed), then the seed block (GREEN). Run only the targeted test section locally (bash modules/hermes/tests/test-50-seed-defaults.sh runs the file; never a full local suite — CI runs the suite).
- Do not present the PR until ALL CI checks on its head are green (state the exact green count). The PR needs Darren's merge (friday CODEOWNERS gate). Never merge. No personal data in the PR, the plan, or any file (friday is PUBLIC; say "the owner").
- Review: one clean code-review round on the exact base/HEAD before the PR is presented; Claude cross-reviews the PR via #54.

## Risks / limitations

- Each tick is one Hermes agent invocation (token cost); [SILENT] keeps it to one short turn when nothing is new. Cadence is operator-changeable on the dashboard without a code change (DEFAULTS field).
- A follow-up question asked after Hermes replied needs the issue re-labelled agent:hermes (see QUESTIONS).
- A silent edit to an issue body (no new comment) does not re-trigger a reply; the asker should comment to re-trigger.
- Assumption: the scheduler accepts an agent job with no `script` field (see QUESTIONS); the build verifies it.
