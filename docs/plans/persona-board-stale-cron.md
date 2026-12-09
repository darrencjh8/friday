QUESTIONS
q: Does any Hermes cron already sweep the friday-persona board labels? | a: No. Checked the seed file (all job names in modules/hermes/50-seed-defaults) and the live jobs.json on production (6 jobs: memory-backup, portfolio-daily-sync, SC Bonus Saver check, memory-triage, log-issue-triage, github-app-auth-refresh). The 2026-12-09 label sweeps were interactive Muse sessions, not a cron.
q: Which cron shape and correction authority? | a: Owner decided 2026-12-10 in chat: a new dedicated daily cron job, corrections limited to labels plus an evidence comment, never close an issue (BOARD.md: Hermes never closes issues).
q: Can the Hermes agent run gh and edit labels? | a: Yes. The container has gh with the GitHub App token (github-app-auth-refresh job); other agent crons already instruct gh use, and the persona-board listener runs the same gh commands.
q: How is the job kept current after seeding? | a: Same MANAGED/DEFAULTS pattern as persona-reflection: the prompt is managed on every boot, schedule/enabled/deliver are minted once and left to the dashboard.

# Plan: daily Hermes cron correcting stale friday-persona board labels (#202)

Tracking issue: darrencjh8/friday-persona#202. Kind: feature.

## Root cause
Board labels go stale between human cleanups: #23 sat open with blocked/depends:darren/status:in-review after its fix merged (2026-12-04), and #13/#15/#122 carried contradictory label sets (status:in-progress + parked/blocked, depends:<agent> naming the owning agent). Nothing checks daily, so contradictions persist until someone audits by hand.

## Change
- `modules/hermes/50-seed-defaults`: new seeded cron job `persona-board-stale-check`, daily 09:15 Asia/Singapore, deliver local, following the persona-reflection MANAGED/DEFAULTS pattern (prompt managed every boot; schedule/enabled/deliver minted once). Prompt-only, no new script.
- The prompt tells the agent to list open darrencjh8/friday-persona issues and correct only label contradictions, one evidence comment per corrected issue:
  - status:in-progress with parked or blocked -> status:backlog (parked/blocked kept).
  - depends:<agent> naming the agent:<agent> owner -> remove that depends label; a parked issue with no depends label gets depends:nobody.
  - needs-darren/depends:darren/blocked on an issue whose last comment asks nothing of the owner and whose done-when is met or date-passed -> remove those labels, set status:in-review, comment the evidence; never close (Muse/owner closes).
  - A pickup with no reply for over 24 hours -> release per BOARD.md stale-pickup rule (comment + status:ready).
- Guardrails in the prompt: never close or reopen an issue; never change agent: labels; never add parked/blocked labels; skip open-by-design issues entirely; comment only when a label actually changes (idempotent, no daily spam); [SILENT] when nothing changes; [CRON_FAILURE] first line when a gh step fails.

## Tests
`modules/hermes/tests/test_persona_board_stale_cron.py` (written first, RED at base): extracts the seeded PYEOF block, runs it twice against a temp jobs.json (idempotent, one job, correct name/schedule/deliver), runs it against a pre-existing job with dashboard-changed schedule/enabled (preserved, prompt migrated), refuses a corrupt jobs file, and asserts the prompt carries the never-close and contradiction rules.

## Not in scope
A deterministic checker script (prompt-only first; add a script only if agent runs prove unreliable), closing stale issues, touching code/PRs, any production edit (ship by PR; the CI deploy seeds the job).
