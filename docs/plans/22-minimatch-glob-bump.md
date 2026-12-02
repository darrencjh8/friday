# Plan: bump minimatch + glob in modules/actual-api to close the last 2 Dependabot alerts

Issue: darrencjh8/friday-persona#22 — "friday: Dependabot alerts for hono (15) and minimatch (1)"
Repo: darrencjh8/friday, main HEAD `4be3f3f788400cae9dccfb9e49036ba86e68f803` (PR #379 merge commit)
Scope: the two remaining medium Dependabot alerts — minimatch and glob in
`modules/actual-api/package-lock.json`. Hono (15 alerts) already cleared by PR #340;
cross-spawn (4 critical) cleared by PR #379. The issue's done criterion is
https://github.com/darrencjh8/friday/security/dependabot showing 0 open alerts —
see Impact: a GHSA-qxr8 alert on glob 13.0.7 is expected on rescan, so this change
alone may not reach zero.

## QUESTIONS

q: Which Dependabot alerts are still open? | a: Two medium alerts, minimatch and glob in
modules/actual-api, per friday-claude's handover comment on #22 (2026-12-02 09:59 SGT,
re-fetched live this run). The alerts API is not readable with available auth (App token:
403 "Resource not accessible by integration"; gh default auth: 401; web page: 404
unauthenticated), so the build worker re-verifies the exact alert numbers on the
Dependabot page before opening the PR.
q: Do the alerts cover the nested minimatch 9.0.9 / glob 10.5.0 instances too? |
assumption: Yes — transitive deps are flagged (the hono alerts in this same issue were
transitive). The fix clears every vulnerable instance in the lockfile regardless: each
of the three targets moves by an override range its locked version does NOT satisfy
(`npm install` preserves locked versions that still satisfy their range, so glob needs
its own override — plan review round 1).
q: Is GHSA-qxr8 (glob `ignore` braceExpandMax, fixed in 14.0.6) one of the open alerts? |
a: Unknown — and it matters. The handover counts exactly two medium alerts but names no
advisory IDs, and the count is single-source (alerts API unreadable: App token 403).
GHSA-qxr8 is GitHub-reviewed MODERATE, published 2026-12-01, range glob >= 13.0.5
< 14.0.6, so the plan's glob 13.0.7 target is still inside its affected range: this
change does NOT close a GHSA-qxr8 alert, and one is expected to open on rescan.
GHSA-c859 (minimatch escape, GitHub-reviewed 2026-12-01, fixed in 11.0.8) IS covered
by the minimatch 11.0.10 target. Pre-PR check (Change step 0): verify the open alerts'
advisory IDs on the Dependabot page — expect minimatch GHSA-g3hv and glob GHSA-3g3m,
count two. If the open glob alert is GHSA-qxr8 instead, or the count is not two, STOP
and report; do not open the PR on a stale assumption.
q: Can the fix avoid npm overrides? | a: No. jest latest is 30.5.2 (installed) and
babel-plugin-istanbul latest is 8.0.2 (installed); both pin the old ranges. The issue body
already anticipated this: "the fixed 11.x is outside the ^10 range glob requires, so it
needs a major override."

## Context

`modules/actual-api` is dev-only test tooling (jest). Its lockfile at HEAD holds four
vulnerable instances, all dev-only, none in the production server path:

- `node_modules/glob` 13.0.6 — required by jest 30.x packages (`glob: ^13.0.6`).
  Affected by GHSA-3g3m-2fjr-6pw4 (AbortSignal cancellation bypass, fixed in 13.0.7).
- `node_modules/minimatch` 10.2.6 — required by glob 13.0.6 and test-exclude 7.0.2
  (`minimatch: ^10.2.2`). Affected by GHSA-g3hv-75wg-m249 (DoS via globparts
  amplification, fixed in 11.0.1) and GHSA-c859-jr93-m5j4 (`escape()` output bug,
  fixed in 11.0.8).
- `node_modules/test-exclude/node_modules/glob` 10.5.0 — required by test-exclude 7.0.2
  (`glob: ^10.4.1`). Affected by GHSA-3g3m-2fjr-6pw4 (range 9.0.0–<13.0.7).
- `node_modules/test-exclude/node_modules/glob/node_modules/minimatch` 9.0.9 — required
  by glob 10.5.0 (`minimatch: ^9.0.4`). Affected by both minimatch advisories.

Chain: babel-plugin-istanbul 8.0.2 (jest 30's coverage plugin) requires
`test-exclude: ^7.0.1`. No newer parent exists — jest latest is 30.5.2 and
babel-plugin-istanbul latest is 8.0.2 — so the nested glob 10.x / minimatch 9.x cannot
be moved by a parent bump. npm `overrides` is the only path. No `overrides` entry exists
anywhere in the repo's modules today; this is its first use.

## Reason (why it matters / why now)

Two medium alerts are the last open Dependabot alerts in friday; everything else from
#22 is already merged. Clearing them takes the Dependabot page to zero, which is the
issue's stated done-criterion. The vulnerable code is dev-only test tooling (no production
exposure), so the risk is the open-alert count and the stale-dependency drift, not an
exploitable service — but the fix is small and the longer the overrides wait, the more
the jest tree drifts from what the overrides will have to force.

## Impact

- After merge + GitHub rescan: the two named alerts close (minimatch GHSA-g3hv,
  glob GHSA-3g3m). A GHSA-qxr8 alert on glob 13.0.7 is expected to open on rescan —
  file it as follow-up (see Out of scope). #22's 0-alert criterion is therefore NOT
  met by this change alone: #22 closes only if the rescan shows 0 open alerts, and
  if GHSA-qxr8 opens, the close decision is Darren's (close #22 with the follow-up
  tracked, or keep it open).
- Files changed: `modules/actual-api/package.json` (one `overrides` block) and
  `modules/actual-api/package-lock.json` (regenerated). No production code, no other
  module, no workflow change.
- Runtime risk is confined to `npm test` (jest): minimatch 11 and test-exclude 8 both run
  one major above what their parents declare. Guarded by the validation below; if the
  suite or the coverage run fails, the plan is wrong and the build stops (no fallback
  bump — see Risks).

## Change

Branch `fix/actual-api-minimatch-glob` from main (repo rule: `fix/...` branches, never
commit to main).

0. Before opening the PR, verify the open alerts on the Dependabot page (human /
   Claude-visible — the App token cannot list alerts via API, 403 verified 2026-12-02).
   Expect exactly two open alerts: minimatch GHSA-g3hv-75wg-m249 and glob
   GHSA-3g3m-2fjr-6pw4, both in modules/actual-api. If the open glob alert is
   GHSA-qxr8-q827-836c instead, or the open count is not two, STOP and report — the
   plan's targets are wrong and the PR must not open on a stale assumption.

1. `modules/actual-api/package.json` — add one block (no other edit; do NOT add glob or
   minimatch as direct dependencies):
   ```json
   "overrides": {
     "minimatch": "^11.0.10",
     "glob": "^13.0.7",
     "test-exclude": "^8.0.0"
   }
   ```
   - `minimatch: ^11.0.10` (latest 11.x, 2026-12-02) forces both minimatch instances
     (10.2.6 top-level, 9.0.9 nested) to 11.x, fixing GHSA-g3hv (needs >= 11.0.1)
     and GHSA-c859 (needs >= 11.0.8). Caret stays inside 11.x, matching repo style.
   - `glob: ^13.0.7` forces glob 13.0.6 to 13.0.7 (fixes GHSA-3g3m). This override is
     required, not belt-and-braces: `npm install` preserves a locked version that
     still satisfies its range, and 13.0.6 satisfies every in-tree glob range
     (`^13.0.6` from jest 30 and from test-exclude 8.0.0), so without it the lockfile
     keeps 13.0.6 and the glob alert stays open (plan review round 1).
   - `test-exclude: ^8.0.0` forces test-exclude 7.0.2 to 8.0.0, which natively requires
     `glob: ^13.0.6` and `minimatch: ^10.2.2`, so the nested glob 10.5.0 leaves the
     10.x line and dedupes with the top-level glob.
2. Regenerate the lockfile with `npm install` (Node 22, to match CI) in
   `modules/actual-api`. No hand-editing of the lockfile. Expected result:
   `glob` 13.0.7, `minimatch` 11.0.10, `test-exclude` 8.0.0, and no nested
   `test-exclude/node_modules/glob` entry left. Each target moves because its locked
   version does not satisfy the new override range.
   Note: glob 13.0.7 itself still declares `minimatch: ^10.2.2` — the minimatch move
   comes from the override, not the glob bump.
3. Verify the regenerated lockfile's INSTALLED versions (declared ranges stay old by
   design — glob 13.0.7 and test-exclude 8.0.0 still declare `"minimatch": "^10.2.2"`,
   so a naive grep for `minimatch` false-positives): run
   `npm ls minimatch glob test-exclude --all` and confirm no installed minimatch below
   11.0.10, no installed glob below 13.0.7, no installed test-exclude below 8.0.0, and
   no remaining `node_modules/test-exclude/node_modules/` entry. Expect `npm ls` to
   exit 1 (ELSPROBLEMS, overridden copies marked "invalid") even on a correct install
   — judge by the printed installed versions, not the exit code.
4. Open the PR from the branch (in-repo branch, as PR #379 did — guaranteed CI secrets;
   note PR #378, a Dependabot PR, did pass dots-web on 2 Dec, but do not rely on that).
   PR body names #22 and lists the four cleared instances with their advisories.

## Validation (Node 22, in `modules/actual-api`, mirroring the `actual-api` CI job)

- `npm ci` — clean install from the regenerated lockfile.
- `npm test` — jest suite; exercises glob (test discovery) and minimatch (path matching).
- `npx jest --coverage` — exercises babel-plugin-istanbul 8.0.2 → test-exclude 8.0.0 →
  glob 13.0.7, the off-range path the default suite does not touch.
- `docker build -t actual-api-smoke .` + `docker run --rm --entrypoint node
  actual-api-smoke -e "require('./version-check'); require('@actual-app/api')"` —
  the CI job's smoke step.
- Engines check: minimatch 11.0.10 (`node 20 || >=22`), glob 13.0.7
  (`node 18 || 20 || >=22`), test-exclude 8.0.0 (`node 20 || >=22`) — all satisfied
  by CI's Node 22.
- CI on the PR must be green on the head SHA (all jobs, including `actual-api` and
  `dots-web`) before it is presented for merge. Never merge on a comment alone.

## Risks

- minimatch 11 runs under glob 13.0.7 and test-exclude 8.0.0, which both declare
  minimatch `^10.2.2`: off-range by one major. minimatch 11 is genuinely breaking
  (its changelog: `Minimatch.set` entries are now `Matcher` objects, `makeRe()` /
  `Minimatch#regexp` removed — verified: the `makeRe` export is absent from the
  11.0.10 dist, present 6 times in 10.2.6). But the blast radius is narrow: glob
  13.0.7's bundle embeds its own minimatch copy and contains no
  `require('minimatch')` (verified from the 13.0.7 tarball), so the override cannot
  change the minimatch code glob 13 executes — the runtime risk concentrates in
  test-exclude 8, which loads the minimatch package. The `--coverage` run is the
  detector. If the suite or the coverage run fails with a minimatch-11 type error,
  stop and report it with the error: the fallback (a minimatch override scoped to the
  test-exclude subtree only, or a glob-14 decision) is not part of this change and
  needs Darren — do not invent a wider fix in the build.
- test-exclude 8 runs under babel-plugin-istanbul 8.0.2, which declares test-exclude
  `^7.0.1`: off-range by one major. Same stop rule; the `--coverage` run is the
  detector.
- `overrides` is new to this repo: the next `npm install` in any other module is
  unaffected (overrides are per-package.json, actual-api only).

## Out of scope

- GHSA-qxr8-q827-836c (glob `ignore` patterns lack the braceExpandMax limit):
  GitHub-reviewed MODERATE, published 2026-12-01, range glob >= 13.0.5 < 14.0.6,
  fixed in 14.0.6. The plan's glob 13.0.7 is inside that range, so a GHSA-qxr8 alert
  is EXPECTED to open on the post-merge rescan. Fixing it needs glob >= 14.0.6, which
  breaks jest 30's `glob: ^13.0.6` range. When it opens, file it as follow-up — it
  needs a jest-compat decision, not a bigger override in this change. #22 closes only
  if the rescan shows 0; otherwise the follow-up carries it and Darren decides the
  close.
- Bumping jest, babel-plugin-istanbul, or any other module's lockfile. No Dependabot
  config change. No production code.

## Post-merge

- GitHub rescans on merge; verify the Dependabot page (manual / Claude-visible check —
  the App token cannot list alerts via API, 403 verified 2026-12-02). Expect the two
  named alerts closed and one new GHSA-qxr8 alert on glob 13.0.7: file it as follow-up
  (see Out of scope) and put the #22 close decision to Darren. #22 closes with a
  comment naming this PR and its head SHA only if the rescan shows 0 open alerts.

## Sources (all checked live 2026-12-02)

- friday-persona #22 body + friday-claude handover comment 09:59 SGT (re-fetched via
  `gh issue view 22 --comments`): two medium alerts, minimatch + glob, actual-api.
- `modules/actual-api/package-lock.json` at main `4be3f3f`: glob 13.0.6 (L3103),
  minimatch 10.2.6 (L4277), nested glob 10.5.0 (L5194), nested minimatch 9.0.9 (L5216),
  test-exclude 7.0.2 required by babel-plugin-istanbul 8.0.2 (L2083).
- OSV (api.osv.dev): GHSA-g3hv-75wg-m249 fixed 11.0.1; GHSA-c859-jr93-m5j4 fixed 11.0.8;
  GHSA-3g3m-2fjr-6pw4 fixed 13.0.7 / 14.0.2; GHSA-qxr8-q827-836c fixed 14.0.6.
- npm registry: minimatch latest 11.x = 11.0.10; glob 13.0.7 deps minimatch ^10.2.2;
  test-exclude latest 8.0.0 (deps glob ^13.0.6); jest latest 30.5.2;
  babel-plugin-istanbul latest 8.0.2 (deps test-exclude ^7.0.1).
- PRs: #340 merged 1 Dec (hono); #379 merged 2 Dec 01:55:02 (cross-spawn, in-repo);
  #378 (Dependabot) merged 2 Dec 01:55:04, all checks pass incl. dots-web, diff contains
  no minimatch/glob change in actual-api. Open PRs in friday: only #381, #336.
- `.github/workflows/test.yml` actual-api job (L37–52): Node 22, `npm ci`, `npm test`,
  docker build + smoke. dots-web job (L391+) needs `secrets.SUBMODULE_PAT`.
- Negative results: Dependabot alerts API via App token → 403; gh default auth → 401;
  dependabot web page fetch → 404 unauthenticated.
- Plan review round 1 (2026-12-02): caught that `npm install` preserves in-range locked
  glob 13.0.6 (fixed: `glob: ^13.0.7` override added) and that the step-3 grep would
  false-positive on declared ranges (fixed: `npm ls` on installed versions).
  Verified from the registry tarballs: glob 13.0.7 `dist/commonjs/index.min.js` embeds
  its own minimatch copy, no `require('minimatch')`; `makeRe` export absent from
  minimatch 11.0.10 dist (6 refs in 10.2.6).
- Plan review round 2 (2026-12-02): caught that Impact promised "0 open alerts; #22
  closes" unconditionally while GHSA-qxr8 affects glob 13.0.7 (fixed: conditional Impact,
  step-0 advisory-ID check with stop-and-report, Out of scope strengthened) and that
  `npm ls` exits 1 on overridden copies (fixed: judge by printed versions, not exit
  code). Advisory publication/severity verified via OSV: GHSA-qxr8 GitHub-reviewed
  MODERATE, published 2026-12-01T01:39:39Z; GHSA-c859 GitHub-reviewed MODERATE,
  published 2026-12-01T18:06:47Z; GHSA-3g3m and GHSA-g3hv GitHub-reviewed MODERATE,
  published 2026-10-30.
