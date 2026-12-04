# Plan: gate the hermes-board-listener agent run (friday-persona #61)

QUESTIONS
q: Does the scheduler run an agent job's `script` and skip the agent run on empty stdout, as it does for proactive-tick? | a: Yes. proactive-tick is an agent job with MANAGED prompt + script (modules/hermes/50-seed-defaults:2113), and its script docstring states "Empty stdout skips the agent run entirely" (modules/hermes/scripts/proactive-tick.py). Same field, same job kind; no scheduler change needed.
q: How is the bare script filename resolved? | a: Same as proactive-tick.py, muse-requests.py and gemini-board.py — bare filename in MANAGED `script`, resolved in modules/hermes/scripts by the scheduler. Every script job uses a bare name.
q: What counts as already answered (skip)? | a: The newest comment is authored by friday-hermes-agent AND its body starts exactly "Hermes reply:" — the same rule as listener prompt step 2 (friday #385). No comments at all means it needs a reply. A Hermes reply followed by a non-Hermes comment means it needs a reply again.
q: Does the gate need a state file? | a: No. Dedup is by live issue state; the posted "Hermes reply:" is the record (same decision as docs/plans/54-hermes-board-listener.md). Stateless: one `gh issue list` plus one `gh issue view` per issue, per tick.
q: What does the agent do with the printed lines? | a: The scheduler injects script stdout into the prompt as a data block (proactive-tick precedent: its prompt opens "The data block above lists what changed since the last tick"). The listener prompt is rewritten to work from those numbers instead of listing issues itself.
q: Does the prompt keep its own skip rule once the gate filters? | a: Yes. The gate is an optimization, not the authority: the agent re-reads live state and keeps the skip rule as a guard against a stale gate print (e.g. a reply landing between gate and agent run).
q: What happens on a gh failure mid-tick (list ok, one view fails)? | a: Fail closed — print nothing to stdout, report to stderr, exit 1. A partial list could hide an issue that needs a reply; the next tick retries. The issue requires exit non-zero on any gh failure, as muse-requests.py does.
q: Same --limit as the prompt's current list (20)? | a: Yes, `--limit 20`, so gate and agent see the same window.
q: Titles are untrusted text printed into the agent prompt — sanitize? | a: Yes, reuse the muse-requests.py approach (card_line): collapse runs of `/` and whitespace to one space, strip, truncate to 120 chars, one line, so a title cannot carry a command or a second line.
q: Sequencing vs friday #385 / friday-persona #54? | a: #385 is MERGED on main (4307af7) — no code blocker. #54 is still OPEN (status:in-review, needs-darren); its live verification has not passed yet. The gate's live verification (a test agent:hermes issue answered within ~10 min) is the same test, so it covers both; coordinate in #54 rather than running a second test.

Issue: https://github.com/darrencjh8/friday-persona/issues/61
Repo: darrencjh8/friday (PUBLIC)
Base: main at 4307af7 (Merge pull request #384 from darrencjh8/feat/gemini-board-bridge)
Change kind: feature

## Goal

Add a pre-run gate script to the `hermes-board-listener` cron so the Hermes agent runs only when an `agent:hermes` issue still needs a reply. Today the job invokes the agent every 10 minutes (~144 runs a day), almost all ending in `[SILENT]`. With the gate, a quiet tick costs one `gh` call and no tokens. The listener stays raise-only; nothing about what it may do changes.

## Fact-check evidence

- Listener on main: modules/hermes/50-seed-defaults:2237-2308 (seed block added by friday #385, merged). MANAGED = {prompt, attach_to_session: True, deliver: dots, skills: [], skill: None}; DEFAULTS = {schedule: {kind: interval, minutes: 10, display: "every 10m"}, schedule_display: "every 10m", enabled: True, deliver: dots}. No `script` field today; the prompt lists issues itself (`gh issue list ... --limit 20`, step 1) and skips already-answered ones (step 2).
- Gate precedent: proactive-tick, modules/hermes/50-seed-defaults:2064-2146. MANAGED = {prompt, script: "proactive-tick.py", attach_to_session: True, deliver: "dots"}. Its script (modules/hermes/scripts/proactive-tick.py, docstring): "Gathers what changed ... and prints it; the cron injects stdout into the job prompt ... Empty stdout skips the agent run entirely, so a tick with nothing new costs no tokens."
- Failure precedent: modules/hermes/scripts/muse-requests.py (docstring): "Prints nothing when there is no new request. Exits non-zero when gh fails, so the cron reports it." Structure: `open_requests(run=subprocess.run)` raises RuntimeError on non-zero gh exit; `main(run=..., state=...)`; `__main__` catches, prints to stderr, `sys.exit(1)`. Its `card_line` sanitizes titles (one line, no slashes, truncated).
- Comment-reading precedent: modules/hermes/scripts/gemini-board.py:82-88 — `gh(run, "issue", "list", ...)` helper raising RuntimeError on gh failure; `open_issues` parses `--json number,title,body,labels,author --limit 50`. `gh issue view <n> --json comments` returns comments with `author.login` and `body` (standard gh shape; the build confirms it against a live issue, no new dependency).
- Seed tests: modules/hermes/tests/test-50-seed-defaults.sh:211-365, hermes-board-listener section, extract-the-real-seed-block style. Currently asserts `script` is ABSENT ("script is absent (agent job, no pre-script)"), prompt contains "Hermes reply:", "friday-persona", "agent:hermes", "[SILENT]", "[CRON_FAILURE]", the load-bearing rules, and "--limit 20"; idempotency (exactly 1 job); migration (stale prompt migrates, 30m schedule preserved).
- Unit-test pattern: modules/hermes/tests/test_muse_requests.py — inject a fake `run`, `redirect_stdout`, assert printed lines and argv (`--repo`, `--label`, `--state`); gh failure raises and keeps state. No live `gh` in tests.
- CI wiring: .github/workflows/test.yml, `hermes-scripts` job — one named step per test file (e.g. "Test Hermes Muse purchase requests poller", line 257, runs `python -m unittest modules/hermes/tests/test_muse_requests.py -v`; "Test Hermes Gemini board bridge", line 259). The `hermes-image` job boots the image and checks the seed only when `modules/hermes/` changed — this change touches it, so the image smoke runs too.
- Docs drift: scripts/check-docs-drift.sh check 5 — seed must define exactly 23 cron jobs; design.md / SETUP.md tables must list the same names with matching expr/display (description text is not compared). This change adds no job, so the count stays 23. Job rows: design.md:381, SETUP.md:175 ("Poll friday-persona for agent:hermes issues and reply in the issue").

## Design (the change)

1. New script `modules/hermes/scripts/hermes-board-gate.py` (no model, no state file), following muse-requests.py structure (injectable `run=`, `main(run=...)`, `__main__` try/except → stderr + exit 1):
   - List: `gh issue list --repo darrencjh8/friday-persona --label agent:hermes --state open --json number,title --limit 20`.
   - For each issue: `gh issue view <n> --repo darrencjh8/friday-persona --json comments`; take the newest comment (last in the returned order). Skip the issue iff that comment exists AND `author.login == "friday-hermes-agent"` AND `body` starts with exactly `"Hermes reply:"`.
   - Print one line per remaining issue: `friday-persona#<n>: <sanitized title>`, title sanitized as in QUESTIONS (one line, no slashes, 120 chars). Print nothing when none remain.
   - Any `gh` failure (list or any view) → raise / exit 1 with nothing on stdout (fail closed, QUESTIONS q7). Non-integer `number` entries are skipped, as in muse-requests.py / gemini-board.py.
2. Seed: in modules/hermes/50-seed-defaults, hermes-board-listener block (line 2237):
   - MANAGED gains `"script": "hermes-board-gate.py"`. All other MANAGED fields unchanged; DEFAULTS unchanged (interval 10m, enabled, deliver dots). The existing migrate-on-re-seed logic picks the new field up; schedule/enabled set by the operator are preserved. Update the block's seed comment to mention the gate.
   - PROMPT rewrite (drafted by the build; these rules must appear in substance): step 1 becomes "The data block above lists the open agent:hermes issues that still need a reply (one line per issue: `friday-persona#<number>: <title>`). For each listed issue, read it and its comments" — the `gh issue list` step is deleted. Keep verbatim: the skip rule (newest comment already a "Hermes reply:" from friday-hermes-agent → skip), the "Hermes reply:" reply format, the label move after replying (usually agent:friday + status:ready; status:in-review for a final answer), reply exactly [SILENT] when nothing needs a reply, first line [CRON_FAILURE] when a required step failed and never [SILENT] after a failure, and the raise-only limits (never fix code, open a PR, close an issue, or send email/messages; no personal details — say "the owner").
3. Tests:
   - New `modules/hermes/tests/test_hermes_board_gate.py` (unittest, test_muse_requests.py pattern — fake `run`, `redirect_stdout`, no live gh): no open issues → silent; one unanswered issue (no comments) → prints its line; newest comment is a Hermes reply from friday-hermes-agent → silent; Hermes reply followed by a non-Hermes comment → prints; newest comment by friday-hermes-agent but not starting "Hermes reply:" → prints; multi-line/slash title → one sanitized line; list argv asserts repo `darrencjh8/friday-persona`, label `agent:hermes`, state `open`, `--limit 20`; gh list failure raises; gh view failure raises (and nothing is printed).
   - Update the hermes-board-listener section in modules/hermes/tests/test-50-seed-defaults.sh (extract-real-block style, no snippet copy): `script` assertion flips from ABSENT to `"hermes-board-gate.py"`; prompt assertions keep "Hermes reply:", "friday-persona", "agent:hermes", "[SILENT]", "[CRON_FAILURE]", the skip rule and "never fix code"; drop the "--limit 20" prompt assertion (the limit now lives in the gate script, asserted in its unit test); add a prompt assertion that it works from the printed data block (needle: "data block above"); migration section: also clear `script` on the stale job and assert it migrates back to `hermes-board-gate.py`, schedule still preserved.
   - `.github/workflows/test.yml`: add one step to the `hermes-scripts` job, after the muse-requests step: `python -m unittest modules.hermes.tests.test_hermes_board_gate -v`.
4. Docs: update the job's row in design.md:381 and SETUP.md:175 to say the agent runs only when the gate finds an issue needing a reply, e.g. "Poll friday-persona for agent:hermes issues and reply in the issue (gated: agent runs only when an issue needs a reply)". Job count stays 23; drift check 5 still passes (name + display unchanged).

## Out of scope / follow-ups (not in the PR)

- Host running-job update: after the PR merges and deploys, Claude (host-side, BOARD.md test 1) updates the running job via the cronjob action so it gains the `script` field, and verifies live. Until then the running job has no script and keeps invoking the agent every tick. NOT part of the PR (same split as #385).
- friday-persona side: nothing. No BOARD.md change (the Hermes row — "polls every 10m, replies in the issue" — stays true), no label change.
- Live verification: after the host deploy, a quiet tick shows no agent run in the cron history, and a test `agent:hermes` issue still gets a `Hermes reply:` within ~10 minutes. That test is the same one #54's done criteria need; coordinate it in #54, do not run a second test. Until it passes, #54 stays open.

## CI / PR / merge

- Branch feat/61-hermes-board-gate (never main). Worker git identity: git -c user.name="Friday" -c user.email="354272786+friday-muse-agent[bot]@users.noreply.github.com".
- TDD: gate unit test first (RED: no script yet), then the script (GREEN); seed-test section update first (RED: script assertion fails, prompt assertions fail), then the seed change (GREEN). Run only the targeted tests locally (the new unit test file + `bash modules/hermes/tests/test-50-seed-defaults.sh`); never a full local suite — CI runs the suite.
- Do not present the PR until ALL CI checks on its head are green (state the exact green count). The PR needs Darren's merge (friday CODEOWNERS gate). Never merge. No personal data in the PR, the plan, or any file (friday is PUBLIC; say "the owner").
- Review: one clean code-review round on the exact base/HEAD before the PR is presented. Routine change; no owner approval needed beyond the normal code-owner merge.

## Risks / limitations

- Gate/agent skip-rule drift: the gate and the prompt both encode "already answered". Mitigated by keeping the prompt's skip rule as a guard (the agent re-verifies live state) and by the gate unit test asserting the same rule the prompt states.
- Race between gate and agent run: a reply landing in between (only possible from a concurrent Hermes session — the listener is the only writer) is covered by the prompt's live re-read and skip rule; worst case is one redundant agent run, not a double reply.
- A silent edit to an issue body (no new comment) does not re-trigger a reply — pre-existing listener limitation (plan 54), unchanged by the gate.
- `gh` auth/rate failure on the host fails the tick (exit 1, cron reports it) instead of running the agent blind. That is the specified behaviour; a failed tick retries 10 minutes later.
- The gate adds one `gh issue view` call per open agent:hermes issue per tick (max 20, typically 0–2); negligible against the ~144 agent runs a day it removes.
