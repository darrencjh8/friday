QUESTIONS
q: Does any Hermes cron already sweep the friday-persona board labels? | a: No. Checked the seed file (all job names in modules/hermes/50-seed-defaults) and the live jobs.json on production (6 jobs: memory-backup, portfolio-daily-sync, SC Bonus Saver check, memory-triage, log-issue-triage, github-app-auth-refresh). The 2026-12-09 label sweeps were interactive Muse sessions, not a cron.
q: Which cron shape and correction authority? | a: Owner decided 2026-12-10 in chat: a new dedicated daily cron job, corrections limited to labels plus an evidence comment, never close an issue (BOARD.md: Hermes never closes issues).
q: Can the Hermes agent run gh and edit labels? | a: Yes. The container has gh with the GitHub App token (github-app-auth-refresh job); other agent crons already instruct gh use, and the persona-board listener runs the same gh commands.
q: How is the job kept current after seeding? | a: Same MANAGED/DEFAULTS pattern as persona-reflection: the prompt is managed on every boot, schedule/enabled/deliver are minted once and left to the dashboard.
q: Who releases stale gemini pickups? | a: Nobody today: gemini-board.py sets status:in-progress at pickup and has no orphan reaper (verified by grep; the opencode board script has one). This cron flags a stale gemini pickup once but does not release it, because release semantics live in gemini-board's mirror state; recorded as an accepted gap for manual cleanup or a future gemini-board reaper.

# Plan: daily Hermes cron correcting stale friday-persona board labels (#202)

Tracking issue: darrencjh8/friday-persona#202. Kind: feature.

## Root cause
Board labels go stale between human cleanups: #23 sat open with blocked/depends:darren/status:in-review after its fix merged (2026-12-04), and #13/#15/#122 carried contradictory label sets (status:in-progress + parked/blocked, depends:<agent> naming the owning agent). Nothing checks daily, so contradictions persist until someone audits by hand.

## Change
- `modules/hermes/50-seed-defaults`: new seeded cron job `persona-board-stale-check`, daily 09:15 Asia/Singapore. MANAGED carries only the prompt (migrated every boot, persona-reflection pattern); schedule/enabled/deliver:local sit in DEFAULTS (networth-mirror-review pattern, minted once, dashboard-preserved). Prompt-only, no new script.
- Reads use the REST API, never `gh issue view` (403 under the GitHub App token, hermes-board-listener precedent): `gh api repos/darrencjh8/friday-persona/issues?state=open --paginate`, skipping any item with a `pull_request` key (the issues endpoint also returns PRs); per issue `gh api repos/darrencjh8/friday-persona/issues/<n>/comments --paginate`. Label edits use `gh issue edit`.
- The prompt tells the agent to evaluate these rules per issue in this order, in the same run. A rule acts only when it actually changes labels; when its conditions hold but the labels are already as the rule would leave them, it changes nothing and the agent falls through to the next rule in the same run (no first-match stop). One evidence comment per issue per run covers every change made:
  1. Completion (label-changing): positive completion evidence and the latest agent comment asks the owner for no decision or action -> remove blocked/needs-darren/depends:darren, set status:in-review. Evidence is a linked PR verified merged (`gh api repos/<owner>/<repo>/pulls/<n>` with non-null `merged_at`; a link alone is never sufficient), or the body checklist/comments explicitly recording done. Never close (Muse/owner closes).
  2. Contradiction: status:in-progress together with parked or blocked -> status:backlog (parked/blocked kept).
  3. Self-dependency: depends:<agent> naming the agent:<agent> owner -> remove that depends label; a parked issue with no depends label gets depends:nobody.
  4. Flags (comment only, no label changes, always last): the done-when date has passed with no positive completion evidence (work may be unfinished), or an agent:gemini issue has sat in status:in-progress for over 24 hours since its latest comment (or creation when there is none) with no completion. A flag is posted at most once per stretch of inactivity: skip it when an earlier "Friday stale-check:" flag comment already appears after the most recent comment by anyone else.
- Stale-pickup release stays with the opencode board reaper for agent:opencode; gemini has no reaper (see QUESTIONS), so this cron flags gemini staleness under rule 4 instead of releasing it.
- Guardrails in the prompt: never close or reopen an issue; never change agent: labels; never add parked/blocked labels; skip open-by-design issues entirely; comment only when labels actually change or a flag is raised under rule 4 (idempotent, no daily spam); reply exactly [SILENT] when nothing changes; FAILURE wording carries the exact marker phrases "first line of your reply exactly [CRON_FAILURE]", "comes after it", "Never reply [SILENT] after a failed step."

## Tests
`modules/tests/test_persona_board_stale_cron.py` (written first, RED at base; modules/tests is the discovered tree in test.yml): extracts the seeded PYEOF block, runs it twice against a temp jobs.json (idempotent, one job, correct name/schedule/deliver), runs it against a pre-existing job with dashboard-changed schedule/enabled/deliver (all preserved, prompt migrated), refuses a corrupt jobs file, and asserts the prompt carries the never-close rule, the gh-api read path with the pull_request skip, the pulls merged_at verification, the four rules in order by position, the fall-through and flag-dedup predicates, the gemini flag, and the three exact failure-marker phrases. `modules/tests/test_cron_failure_marker.py`: register persona-board-stale-check in AGENT_PROMPTS.

## Not in scope
A deterministic checker script (prompt-only first; add a script only if agent runs prove unreliable), closing stale issues, touching code/PRs, any production edit (ship by PR; the CI deploy seeds the job).
