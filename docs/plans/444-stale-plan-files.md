# Plan: delete 2 stale plan files older than 7 days (friday #444)

QUESTIONS
q: The plan file move-runtime-to-laptop.md is referenced by live docs as the home of the rollback procedure — delete the references, or move the rollback? | a: Move the Rollback section (lines 83-89, including the trailing warning line) into docs/operations.md (the durable home for deploy/runbook material) and update the referencing spots (DEPLOY.md, README.md, docs/operations.md, the two test docstrings) to point there; then delete the plan file. The .github/workflows/migrate-hermes.yml header comment is NOT edited in the pushed commit — the friday-maintainer App cannot push workflow files, so that one-line edit goes out as a hand-apply patch for Darren (same route as the stale-plan-scan workflow itself). Verified: the rollback is 3 steps plus the warning, all still valid against the merged #343 work.
q: friday-persona #20 (transferred #220) is still OPEN — does deleting the 220 plan file strand it? | a: No. The plan file is the code-side plan for Phase 1-2 only; its work merged in PR #223 on 2026-11-13. #20 stays open for the broader auto-evolving-personality work, and the plan blob remains in git history so past approvals stay verifiable. The scan listed the file because friday #220 no longer resolves via the API after the transfer.
q: Does anything else read the two plan files at runtime or in CI? | a: No. Grep finds no code references. The only readers are prose: four doc/workflow spots plus two test-file docstrings (modules/tests/test_deploy_hermes_runner.py:1 and modules/tests/test_hermes_sync.py:1), all covered in Changes step 4. The stale-plan scan workflow only lists files, never deletes.
q: Scope — delete only the two files listed in #444? | a: Yes. The scan's exempt list (185, 695, hermes-deepseek-flash-routing, hermes-v0217-upgrade, litellm-account-pool-fallbacks, pr-654-transfer-fix-review-findings) and every other stale file are out of scope; do not touch the scan workflow itself (friday-persona #32 owns its move, pending Claude's return 11 Dec).

## Goal

Remove the two stale dev-loop plan files named in friday #444, both last
touched more than 7 days ago, without breaking the live references to one
of them. After this change `docs/plans/` no longer carries either file, the
Hermes-back-to-server rollback stays documented in a durable home, and the
only remaining pointer at a deleted path is the one-line workflow header
comment, handed to Darren as a hand-apply patch (step 6).

## Fact-checks (verified 2026-12-08 in the plan worktree at HEAD 480d8f7, origin/main)

- `docs/plans/220-persona-restore.md` exists on main; last touched
  2026-11-13 17:21 SGT by 9026c9f ("Drop persona/ from the friday-memory
  restore and backup") — 25 days stale. Its work merged as PR #223
  ("feat(hermes): restore persona files from friday-memory on a fresh
  volume (#220)", merged 2026-11-13 20:33 SGT). The shipped code is still
  live: `modules/hermes/scripts/memory-restore.sh` exists on main and
  carries the `x-access-token:` fix the plan specified. No file anywhere
  in the repo references the plan path. The matching friday issue #220 was
  transferred to friday-persona #20 ("Auto-evolving personality:
  friday-memory as source of truth", OPEN, status:in-progress) — that
  issue covers the broader personality work, not this code-side plan.
- `docs/plans/move-runtime-to-laptop.md` exists on main; last touched
  2026-11-24 09:07 SGT by 532bc25 ("Migrate Hermes in two rsync passes to
  cut the cutover downtime (#343)") — 14 days stale. Its work merged as
  friday #343 (state MERGED, closed 2026-11-24); the cutover happened and
  `HERMES_TARGET` defaults to `friday-laptop`. The file is a legacy plan
  (no number in its name, no matching friday issue) — the scan listed it
  on age alone, as #444 says to confirm before deleting.
- The plan file is still referenced by live prose in exactly six places,
  all pointing at it for the rollback procedure (verified by an
  unfiltered `grep -rn 'move-runtime-to-laptop'` over the whole tree):
  - `.github/workflows/migrate-hermes.yml:4` (header comment: "cutover in
    docs/plans/move-runtime-to-laptop.md (to-laptop) and its rollback")
  - `DEPLOY.md:60` ("See `docs/plans/move-runtime-to-laptop.md`.")
  - `README.md:200` ("See `docs/plans/move-runtime-to-laptop.md`.")
  - `docs/operations.md:26` ("To move hermes back to the server, follow
    Rollback in `docs/plans/move-runtime-to-laptop.md`.") and
    `docs/operations.md:35` ("See `docs/plans/move-runtime-to-laptop.md`.")
  - `modules/tests/test_deploy_hermes_runner.py:1` (module docstring:
    "deploy.yml can deploy hermes to its own runner
    (docs/plans/move-runtime-to-laptop.md)")
  - `modules/tests/test_hermes_sync.py:1` (module docstring:
    "hermes-sync: the server <-> laptop folder sync
    (move-runtime-to-laptop.md, change 4)")
  The workflow header comment is a workflow file, so the App cannot push
  an edit to it (see Changes step 6); the other five are fixed in the
  pushed commit.
  Deleting the file without moving the rollback would leave dead links
  and remove the only documented way back to the server.
- The scan's rule (`.github/workflows/stale-plan-scan.yml`, read only):
  last `git log` touch older than 7 days, minus a 6-file exempt list,
  minus numbered files whose matching friday issue is still open. Both
  files pass that rule on live main, which is why #444 lists exactly
  these two.
- Precedent: friday #243 (same title, Nov 16) closed within a day via PR
  #253 ("chore(plans): delete 58 stale plan files older than 7 days
  (fixes #243)", merged 2026-11-17). One commit, pure deletions, no
  reference fixes needed there.
- This plan file itself (`444-stale-plan-files.md`) is committed on the
  plan branch; a future scan will list it once it goes stale — the normal
  lifecycle, same as #243's plan file, which is no longer on main.

## Changes

1. Delete `docs/plans/220-persona-restore.md` (`git rm`). Nothing
   references it; its implementing PR is merged and the code is live.
2. Move the `## Rollback` section of
   `docs/plans/move-runtime-to-laptop.md` — lines 83-89, the three
   numbered steps plus the trailing warning line ("Skipping step 1 loses
   everything Friday did on the laptop since cutover.") — verbatim into
   `docs/operations.md`, under the existing Hermes deploy-target
   paragraph, as a `### Rollback: move Hermes back to the server`
   subsection. No wording changes — the steps are still valid against
   the merged #343 work.
3. Delete `docs/plans/move-runtime-to-laptop.md` (`git rm`).
4. Update the five referencing spots the pushed commit can touch:
   - `DEPLOY.md:60`: point at `docs/operations.md`.
   - `README.md:200`: point at `docs/operations.md`.
   - `docs/operations.md:26` and `:35`: point at the new subsection in
     the same file.
   - `modules/tests/test_deploy_hermes_runner.py:1`: repoint the
     docstring to the rollback subsection in `docs/operations.md`.
   - `modules/tests/test_hermes_sync.py:1`: drop the "(move-runtime-to-
     laptop.md, change 4)" parenthetical — it is a provenance pointer to
     a plan step, not needed by the test.
   The docstring edits are prose only; no test logic changes.
5. Commit as one commit: `chore(plans): delete 2 stale plan files older
   than 7 days (fixes #444)`. The commit touches no file under
   `.github/workflows/` — the App cannot push workflow files, so the
   workflow edit is deliberately out of this commit (step 6). PR body
   references #444; the PR is opened with Darren (darrencjh8) as
   requested reviewer.
6. Hand-apply handover for the workflow header comment (not pushed, not
   in the commit): the PR body carries a one-line patch for
   `.github/workflows/migrate-hermes.yml:4` — reword to "cutover (see
   Rollback in docs/operations.md) (to-laptop) and its rollback" — for
   Darren to apply by hand after the PR merges, the same route the
   stale-plan-scan workflow itself was applied by. Until he applies it,
   that one comment still names the deleted path; the PR body says so
   plainly.

## Verification (build phase)

- `git status --porcelain` shows only the two deletions, the
  operations.md addition, the DEPLOY.md / README.md edits, and the two
  test-docstring edits — no other files, and nothing under
  `.github/workflows/`.
- `grep -rn 'move-runtime-to-laptop' --exclude-dir=.git
  --exclude-dir=.agents .` returns exactly one line: the
  `.github/workflows/migrate-hermes.yml:4` header comment, which step 6
  hands to Darren to apply by hand. `grep -rn
  'docs/plans/220-persona-restore.md' --exclude-dir=.git
  --exclude-dir=.agents .` returns nothing.
- The moved rollback text in `docs/operations.md` matches the plan
  file's `## Rollback` section lines 83-89 verbatim (diff the two
  blocks, warning line included).
- Run the two touched test files (`modules/tests/
  test_deploy_hermes_runner.py`, `modules/tests/test_hermes_sync.py`);
  both must pass unchanged — the docstring edits change no test logic.
- Docs-only change: no production behaviour changes, so no RED control
  is owed (prose-only exception in the dev-loop skill) — the gate is a
  green check on the PR head, and the PR is presented only once all CI
  checks on its head are green.

## Out of scope

- The stale-plan scan workflow itself (friday-persona #32 owns its move
  to the friday GHA; pending Claude's return 11 Dec).
- The 6 exempt plan files and every other file under `docs/plans/`,
  however stale.
- friday-persona #20 (stays open; the broader personality work is not
  this change).
- Any change to the migrate-hermes or deploy workflows beyond the header
  comment wording.
- The `444-stale-plan-files.md` plan file itself: it ships on the plan
  branch and is cleaned by a future scan like any other plan.

## Risks

- Low: a reference to either deleted path is missed. Mitigated by the
  grep verification step above, which must return empty before the PR
  is presented.
- Low: the rollback steps have drifted since the cutover. Mitigated by
  moving them verbatim and noting in the PR that they are unchanged
  from the merged #343 plan; re-validating the rollback itself is a
  separate, host-side job, not this change.
