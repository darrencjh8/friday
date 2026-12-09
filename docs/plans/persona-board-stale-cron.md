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
- `modules/hermes/50-seed-defaults`: new seeded cron job `persona-board-stale-check`, daily 09:15 Asia/Singapore. MANAGED carries only the prompt (migrated every boot, persona-reflection pattern); schedule/enabled/deliver:local sit in DEFAULTS (networth-mirror-review pattern, minted once, dashboard-preserved). Prompt-only, no new script.
- Reads use the REST API, never `gh issue view` (403 under the GitHub App token, hermes-board-listener precedent): `gh api repos/darrencjh8/friday-persona/issues?state=open --paginate` and per issue `gh api repos/darrencjh8/friday-persona/issues/<n>/comments --paginate`. Label edits use `gh issue edit`.
- The prompt tells the agent to apply these rules to each open issue, first match wins, one evidence comment per changed issue:
  1. Completion: positive completion evidence (a linked PR merged, or the body checklist/comments explicitly record done) and the latest agent comment asks the owner for no decision or action -> remove blocked/needs-darren/depends:darren, set status:in-review, comment the evidence. Never close (Muse/owner closes). A done-when date passing with no positive completion evidence is flag-comment only, no label removal (work may be unfinished).
  2. Contradiction: status:in-progress together with parked or blocked -> status:backlog (parked/blocked kept).
  3. Self-dependency: depends:<agent> naming the agent:<agent> owner -> remove that depends label; a parked issue with no depends label gets depends:nobody.
- No stale-pickup handling: the opencode/gemini board reapers already release stale pickups for their agents.
- Guardrails in the prompt: never close or reopen an issue; never change agent: labels; never add parked/blocked labels; skip open-by-design issues entirely; comment only when a label actually changes or a flag is raised (idempotent, no daily spam); reply exactly [SILENT] when nothing changes; FAILURE wording carries the exact marker phrases "first line of your reply exactly [CRON_FAILURE]", "comes after it", "Never reply [SILENT] after a failed step."

## Tests
`modules/tests/test_persona_board_stale_cron.py` (written first, RED at base; modules/tests is the discovered tree in test.yml): extracts the seeded PYEOF block, runs it twice against a temp jobs.json (idempotent, one job, correct name/schedule/deliver), runs it against a pre-existing job with dashboard-changed schedule/enabled/deliver (all preserved, prompt migrated), refuses a corrupt jobs file, and asserts the prompt carries the never-close rule, the ordered contradiction/completion rules, the gh-api read path, and the three exact failure-marker phrases. `modules/tests/test_cron_failure_marker.py`: register persona-board-stale-check in AGENT_PROMPTS.

## Not in scope
A deterministic checker script (prompt-only first; add a script only if agent runs prove unreliable), closing stale issues, touching code/PRs, any production edit (ship by PR; the CI deploy seeds the job).
