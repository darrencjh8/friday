# Plan: bump minimatch + glob in modules/actual-api to close the last 3 Dependabot alerts (v2)

Issue: darrencjh8/friday-persona#22 — "friday: Dependabot alerts for hono (15) and minimatch (1)"
Repo: darrencjh8/friday, main HEAD `daa753f` (PR #381 merge commit)
Supersedes: v1 plan `docs/plans/22-minimatch-glob-bump.md` (hash `6684714e02f2cdd44c02a1e4485a598f437387a7`),
Claude-approved at `780ffd9`, built on branch `fix/22-minimatch-glob-bump` (head `e555f139`) but the PR
was held unopened by the step-0 STOP. v1 is superseded; do NOT open a PR from that branch.
Scope: the three remaining open Dependabot alerts — minimatch GHSA-g3hv, minimatch GHSA-c859,
glob GHSA-qxr8, all in `modules/actual-api`. Hono (15 alerts) already cleared by PR #340;
cross-spawn (4 critical) cleared by PR #379. GHSA-3g3m (glob) is `auto_dismissed`, not open.
The issue's done criterion is https://github.com/darrencjh8/friday/security/dependabot showing
0 open alerts — this change reaches it (unlike v1, which expected a new GHSA-qxr8 alert).

## QUESTIONS

q: Which Dependabot alerts are still open? | a: Three, verified live 2026-12-04 via the alerts
API (200 — the #42 permission is live, re-checked twice): minimatch GHSA-g3hv-75wg-m249 (#323,
fixed 11.0.1), minimatch GHSA-c859-jr93-m5j4 (#355, fixed 11.0.8), glob GHSA-qxr8-q827-836c
(#349, fixed 14.0.6). All medium, open count exactly 3. `dependency_manifest_path` is null for
all three, so the manifest is not confirmed from the API read — but the packages are minimatch /
glob and the only module in the repo holding those at vulnerable versions is modules/actual-api
(verified from the lockfile). GHSA-3g3m-2fjr-6pw4 (glob, #350) is `auto_dismissed`, not open.
q: Can glob be bumped to 14.0.6 without breaking jest 30? | a: Yes — see "Glob-14 decision"
below. The three jest packages that depend on glob (@jest/reporters, jest-config, jest-runtime,
all 30.5.2) call only the public `glob.sync(pattern, {windowsPathsNoEscape: true})`; none of
glob 14's breaking changes touch that call shape, and glob 14 still ships a CJS build. The
suite + coverage run are the detectors; if they fail with a glob-14 error, stop and report.
q: Is GHSA-3g3m still open? | a: No — `auto_dismissed` (#350), verified live. No glob 13.0.7
step is needed; the glob override goes straight to ^14.0.6.
q: Do the alerts cover the nested minimatch 9.0.9 / glob 10.5.0 instances too? |
assumption: Yes — transitive deps are flagged (the hono alerts in this same issue were
transitive). The fix clears every vulnerable instance in the lockfile regardless: each target
moves by an override range its locked version does NOT satisfy (`npm install` preserves locked
versions that still satisfy their range, so glob needs its own override — v1 plan review
round 1). The nested minimatch 9.0.9 is in range for both minimatch advisories; the nested
glob 10.5.0 is in range for GHSA-3g3m only (not for GHSA-qxr8, range >=13.0.5), and that
alert is auto_dismissed — the test-exclude 8 bump removes the nested entry as a consequence.
q: Can the fix avoid npm overrides? | a: No. jest latest is 30.5.2 (installed) and
babel-plugin-istanbul latest is 8.0.2 (installed); both pin the old ranges. No jest version
supports glob 14 (latest 30.5.2, next 30.0.0-rc.1 — no jest 31), so the override is the only
path to glob 14. The issue body already anticipated this: "the fixed 11.x is outside the ^10
range glob requires, so it needs a major override."

## Glob-14 decision

Decision: bump glob to `^14.0.6` via npm override (v1 used `^13.0.7`; that target is gone —
GHSA-3g3m is auto_dismissed and GHSA-qxr8 needs >=14.0.6).

Evidence:
1. GHSA-qxr8 is fixed ONLY in glob >=14.0.6; no glob 13.x patch exists (advisory range
   >=13.0.5 <14.0.6; the fix sits in the `## 14` section of the glob changelog). Glob 14 is
   the only way to close the glob alert.
2. jest 30's glob usage is narrow. The three jest packages that declare `glob: ^13.0.6`
   (@jest/reporters, jest-config, jest-runtime, all 30.5.2) each call only the public
   `_glob().glob.sync(pattern, {windowsPathsNoEscape: true})` — verified from the jest 30.5.2
   tarballs (reporters/build/index.js:442, jest-config/build/index.js:1879,
   jest-runtime/build/index.js:71). No `debug` option, no `ignore` option, no internal APIs
   (no `isRegExp`/`isMatcher`, no `Pattern`, no `GlobWalker`, no `MatchRecord`, no stream APIs).
3. glob 14's breaking changes (changelog.md, `## 14`, isaacs/node-glob) do not touch that call
   shape: minimatch 10→11 (internal matching, `Matcher` instead of `RegExp`),
   `Pattern#isRegExp()`→`isMatcher()` and `Processor#testRegExp()`→`testMatcher()` (internal
   renames), `debug` option removed (jest never passes it), `GlobWalker#walk()` returns arrays
   instead of sets and `MatchRecord#entries()` removed (internal; public `glob.sync()` still
   returns a string array), `ignore` patterns starting with `/` change root (jest passes no
   `ignore`), `normalize` option added (opt-in; jest never passes it). The
   `windowsPathsNoEscape` option jest passes still exists in 14.
4. glob 14 still ships a CJS build: `type` is `"module"` but `main` is
   `./dist/commonjs/index.min.js` and `exports["."]` maps `require` to
   `./dist/commonjs/index.min.js` (verified from the 14.0.6 tarball). `require('glob')` from
   jest's CJS code resolves to the CJS build.
5. Engines: glob 14.0.6 requires node `18 || 20 || >=22`; CI uses Node 22. Satisfied.
6. glob 14 natively depends on `minimatch: ^11.0.5`, so glob 14 + minimatch 11.0.10 is the
   native combination, not off-range.
7. No jest upgrade path: jest latest is 30.5.2 and there is no jest 31 (dist-tags: latest
   30.5.2, next 30.0.0-rc.1). No jest version declares glob 14; the override is the only path.
8. Residual risk: minimatch 11's matching is "closer to Bash in some edge cases" (changelog) —
   exotic pattern edge cases could differ. Jest's patterns are simple file paths/globs, and
   the suite + coverage run exercise them. If the suite fails with a glob-14 / minimatch-11
   error, stop and report (same stop rule as v1).

The alternative — leave GHSA-qxr8 open — fails #22's 0-alert criterion, and there is no other
fix. So the plan attempts glob 14, validated by the suite.

## Context

`modules/actual-api` is dev-only test tooling (jest). Its lockfile at HEAD holds four vulnerable
instances, all dev-only, none in the production server path:

- `node_modules/glob` 13.0.6 — required by @jest/reporters, jest-config, jest-runtime 30.5.2
  (`glob: ^13.0.6`). Affected by GHSA-qxr8-q827-836c (`ignore` patterns lack the braceExpandMax
  limit, fixed in 14.0.6).
- `node_modules/minimatch` 10.2.6 — required by glob 13.0.6 and test-exclude 7.0.2
  (`minimatch: ^10.2.2`). Affected by GHSA-g3hv-75wg-m249 (DoS via globparts amplification,
  fixed in 11.0.1) and GHSA-c859-jr93-m5j4 (`escape()` output bug, fixed in 11.0.8).
- `node_modules/test-exclude/node_modules/glob` 10.5.0 — required by test-exclude 7.0.2
  (`glob: ^10.4.1`). In range for GHSA-3g3m-2fjr-6pw4 (range 9.0.0–<13.0.7), but that alert is
  `auto_dismissed`, not open; not in range for GHSA-qxr8 (>=13.0.5). Removed as a consequence
  of the test-exclude 8 bump, not by an open alert.
- `node_modules/test-exclude/node_modules/glob/node_modules/minimatch` 9.0.9 — required by
  glob 10.5.0 (`minimatch: ^9.0.4`). Affected by both minimatch advisories (g3hv range
  >=7.0.0 <11.0.1; c859 range >=7.4.0 <=11.0.7).

Chain: babel-plugin-istanbul 8.0.2 (jest 30's coverage plugin) requires `test-exclude: ^7.0.1`.
No newer parent exists — jest latest is 30.5.2 and babel-plugin-istanbul latest is 8.0.2 — so
the nested glob 10.x / minimatch 9.x cannot be moved by a parent bump. npm `overrides` is the
only path. No `overrides` entry exists anywhere in the repo's modules today; this is its first use.

## Reason (why it matters / why now)

Three open alerts are the last open Dependabot alerts in friday; everything else from #22 is
already merged. Clearing them takes the Dependabot page to zero, which is the issue's stated
done-criterion — and unlike v1, this change reaches it (GHSA-qxr8 is fixed here, not left as a
follow-up). The vulnerable code is dev-only test tooling (no production exposure), so the risk
is the open-alert count and the stale-dependency drift, not an exploitable service — but the
fix is small and the longer the overrides wait, the more the jest tree drifts from what the
overrides will have to force.

## Impact

- After merge + GitHub rescan: all three open alerts close (minimatch GHSA-g3hv, minimatch
  GHSA-c859, glob GHSA-qxr8). #22's 0-alert criterion IS met by this change. #22 closes if
  the rescan shows 0 open alerts.
- Files changed: `modules/actual-api/package.json` (one `overrides` block) and
  `modules/actual-api/package-lock.json` (regenerated). No production code, no other module,
  no workflow change.
- Runtime risk is confined to `npm test` (jest): glob 14 and minimatch 11 both run one major
  above what their parents declare. Guarded by the validation below; if the suite or the
  coverage run fails, the plan is wrong and the build stops (no fallback bump — see Risks).

## Change

Branch `fix/22-minimatch-glob-bump-v2` from main (repo rule: `fix/...` branches, never commit
to main). The old branch `fix/22-minimatch-glob-bump` (head `e555f139`) stays unopened and is
superseded — do NOT open a PR from it, do NOT reuse it.

0. Before opening the PR, re-verify the open alerts via the alerts API (returns 200 — the #42
   permission is live). Expect exactly three open alerts: minimatch GHSA-g3hv-75wg-m249 (#323),
   minimatch GHSA-c859-jr93-m5j4 (#355), glob GHSA-qxr8-q827-836c (#349), all in
   modules/actual-api. If the open count is not three, or any advisory ID differs, STOP and
   report — do not open the PR on a stale assumption. (`dependency_manifest_path` is null in
   the API read; the manifest is confirmed by the package names + the lockfile, not by that field.)

1. `modules/actual-api/package.json` — add one block (no other edit; do NOT add glob or
   minimatch as direct dependencies):
   ```json
   "overrides": {
     "minimatch": "^11.0.10",
     "glob": "^14.0.6",
     "test-exclude": "^8.0.0"
   }
   ```
   - `minimatch: ^11.0.10` (unchanged from v1) forces both minimatch instances (10.2.6
     top-level, 9.0.9 nested) to 11.x, fixing GHSA-g3hv (needs >= 11.0.1) and GHSA-c859
     (needs >= 11.0.8). Caret stays inside 11.x, matching repo style.
   - `glob: ^14.0.6` (changed from v1's `^13.0.7`) forces glob 13.0.6 to 14.x, fixing
     GHSA-qxr8 (needs >= 14.0.6). The caret stays inside 14.x — npm installs the latest
     14.x (currently 14.0.7); it does NOT install glob 15 (latest). This override is
     required, not belt-and-braces: `npm install` preserves a locked version that still
     satisfies its range, and 13.0.6 satisfies every in-tree glob range (`^13.0.6` from
     jest 30 and from test-exclude 8.0.0), so without it the lockfile keeps 13.0.6 and
     the glob alert stays open (v1 plan review round 1).
   - `test-exclude: ^8.0.0` (unchanged from v1) forces test-exclude 7.0.2 to 8.0.0, which
     natively requires `glob: ^13.0.6` and `minimatch: ^10.2.2`, so the nested glob 10.5.0
     leaves the 10.x line and dedupes with the top-level glob (which the override then
     forces to 14.x).
2. Regenerate the lockfile with `npm install` (Node 22, to match CI) in
   `modules/actual-api`. No hand-editing of the lockfile. Expected result: `glob` 14.x
   (>= 14.0.6, currently 14.0.7), `minimatch` 11.0.10, `test-exclude` 8.0.0, and no nested
   `test-exclude/node_modules/glob` entry left. Each target moves because its locked version
   does not satisfy the new override range.
   Note: glob 14.x declares `minimatch: ^11.0.5` (native — consistent with the minimatch
   override). test-exclude 8.0.0 still declares `"minimatch": "^10.2.2"` and `"glob":
   "^13.0.6"` — the minimatch and glob moves come from the overrides, not from test-exclude.
3. Verify the regenerated lockfile's INSTALLED versions (declared ranges stay old by design —
   glob 14.x and test-exclude 8.0.0 still declare `"minimatch": "^10.2.2"`, so a naive grep
   for `minimatch` false-positives): run `npm ls minimatch glob test-exclude --all` and
   confirm no installed minimatch below 11.0.10, no installed glob below 14.0.6, no installed
   test-exclude below 8.0.0, and no remaining `node_modules/test-exclude/node_modules/`
   entry. Expect `npm ls` to exit 1 (ELSPROBLEMS, overridden copies marked "invalid") even on
   a correct install — judge by the printed installed versions, not the exit code.
4. Open the PR from the new branch (in-repo branch, as PR #379 did — guaranteed CI secrets;
   note PR #378, a Dependabot PR, did pass dots-web on 2 Dec, but do not rely on that).
   PR body names #22, lists the three cleared alerts with their advisories, and notes this
   supersedes the unopened v1 branch (`fix/22-minimatch-glob-bump`, head `e555f139`).

## Validation (Node 22, in `modules/actual-api`, mirroring the `actual-api` CI job)

- `npm ci` — clean install from the regenerated lockfile.
- `npm test` — jest suite; exercises glob (test discovery via jest-config / jest-runtime) and
  minimatch (path matching).
- `npx jest --coverage` — exercises babel-plugin-istanbul 8.0.2 → test-exclude 8.0.0 →
  glob 14.x, the off-range path the default suite does not touch.
- `docker build -t actual-api-smoke .` + `docker run --rm --entrypoint node
  actual-api-smoke -e "require('./version-check'); require('@actual-app/api')"` —
  the CI job's smoke step.
- Engines check: minimatch 11.0.10 (`node 20 || >=22`), glob 14.0.6
  (`node 18 || 20 || >=22`), test-exclude 8.0.0 (`node 20 || >=22`) — all satisfied
  by CI's Node 22.
- CI on the PR must be green on the head SHA (all jobs, including `actual-api` and
  `dots-web`) before it is presented for merge. Never merge on a comment alone.

## Risks

- glob 14 runs under jest 30 (@jest/reporters, jest-config, jest-runtime), which declare
  glob `^13.0.6`: off-range by one major. But the compat evidence (see Glob-14 decision)
  shows jest calls only `glob.sync(pattern, {windowsPathsNoEscape: true})`, which is
  unchanged in 14, and glob 14 still ships a CJS build. The suite + coverage run are the
  detectors. If the suite or the coverage run fails with a glob-14 error, stop and report
  it with the error: the fallback (stay on glob 13 and accept GHSA-qxr8, or a jest upgrade
  that does not exist yet) is not part of this change and needs Darren — do not invent a
  wider fix in the build.
- glob 14 runs under test-exclude 8.0.0, which declares glob `^13.0.6`: off-range by one
  major. Same stop rule; the `--coverage` run is the detector.
- minimatch 11 runs under test-exclude 8.0.0, which declares minimatch `^10.2.2`:
  off-range by one major. Same stop rule; the `--coverage` run is the detector. (glob 14
  itself natively requires minimatch `^11.0.5`, so glob 14 + minimatch 11 is the native
  combination.)
- test-exclude 8 runs under babel-plugin-istanbul 8.0.2, which declares test-exclude
  `^7.0.1`: off-range by one major. Same stop rule; the `--coverage` run is the detector.
- minimatch 11 is genuinely breaking (its changelog: `Minimatch.set` entries are now
  `Matcher` objects, `makeRe()` / `Minimatch#regexp` removed — verified in v1: the `makeRe`
  export is absent from the 11.0.10 dist, present 6 times in 10.2.6). But glob 14's
  matching uses minimatch 11 natively, and jest's patterns are simple file globs. The suite
  is the detector.
- `overrides` is new to this repo: the next `npm install` in any other module is unaffected
  (overrides are per-package.json, actual-api only).

## Out of scope

- Glob 15 (latest): glob's latest is 15.0.0, which removes `globStream()` / `Glob#stream()`
  and changes iterate return types. The plan targets `^14.0.6` (caret stays in 14.x). Glob 15
  is a separate major, not in scope.
- The v1 plan's GHSA-qxr8 follow-up is now IN scope (this revision fixes it). The v1 branch
  (`fix/22-minimatch-glob-bump`, head `e555f139`) stays unopened.
- Bumping jest (no newer version exists — latest 30.5.2), babel-plugin-istanbul, or any other
  module's lockfile. No Dependabot config change. No production code.

## Post-merge

- GitHub rescans on merge; verify the Dependabot page via the alerts API (returns 200 now).
  Expect all three named alerts closed and 0 open alerts. #22 closes with a comment naming
  this PR and its head SHA if the rescan shows 0 open alerts. If any alert remains open,
  report it and do not close #22.

## Sources (all checked live 2026-12-04, except where noted)

- friday-persona #22 body + comments (re-fetched via `gh issue view 22 --comments`): Claude
  approved v1 at 780ffd9; build done (head e555f13); step-0 STOP posted 2026-12-04T06:22:08Z;
  Darren pulled #22 back to Muse 2026-12-04T06:25:51Z.
- Dependabot alerts API (App token, 200, checked twice): exactly 3 open alerts — minimatch
  GHSA-g3hv-75wg-m249 (#323, fixed 11.0.1), minimatch GHSA-c859-jr93-m5j4 (#355, fixed
  11.0.8), glob GHSA-qxr8-q827-836c (#349, fixed 14.0.6). All medium. `dependency_manifest_path`
  null for all three. GHSA-3g3m-2fjr-6pw4 (glob, #350) is `auto_dismissed`, not open.
  Open count = 3.
- `modules/actual-api/package-lock.json` at main `daa753f` (fetched raw 2026-12-04, unchanged
  from v1's `4be3f3f` for actual-api): glob 13.0.6 (L3103), minimatch 10.2.6 (L4277),
  test-exclude 7.0.2 (L5162, deps glob ^10.4.1), nested glob 10.5.0 (L5194), nested
  minimatch 9.0.9. jest 30.5.2, babel-plugin-istanbul 8.0.2. `modules/actual-api/package.json`:
  only devDependency is jest ^30.2.0; no `overrides` entry.
- jest 30.5.2 tarballs (@jest/reporters, jest-config, jest-runtime): each declares
  `glob: ^13.0.6` and calls only `_glob().glob.sync(pattern, {windowsPathsNoEscape: true})`
  — reporters/build/index.js:442, jest-config/build/index.js:1879, jest-runtime/build/index.js:71.
  No `debug` option, no `ignore` option, no internal APIs (no `isRegExp`/`isMatcher`, no
  `Pattern`, no `GlobWalker`, no `MatchRecord`, no stream APIs).
- glob 14 changelog (isaacs/node-glob `changelog.md`, `## 14` section): minimatch 11
  (`Matcher` instead of `RegExp`), `Pattern#isRegExp()`→`isMatcher()`,
  `Processor#testRegExp()`→`testMatcher()`, `debug` option removed, `normalize` option added,
  `GlobWalker#walk()` returns arrays instead of sets, `MatchRecord#entries()` removed, `ignore`
  patterns starting with `/` change root, signal abort stops the walk.
- npm registry: glob 14.0.6 (`type: module`, `main: ./dist/commonjs/index.min.js`, exports
  `require` → `./dist/commonjs/index.min.js`, engines node `18 || 20 || >=22`, deps minimatch
  ^11.0.5, path-scurry ^3.0.0); glob latest 15.0.0, latest 14.x 14.0.7 (same deps/type);
  minimatch 11.0.10 (engines node `20 || >=22`); test-exclude 8.0.0 (deps glob ^13.0.6,
  minimatch ^10.2.2); jest latest 30.5.2, next 30.0.0-rc.1 (no jest 31).
- glob 14.0.6 tarball: `dist/commonjs/index.min.js` present (CJS build exists).
- `.github/workflows/test.yml` actual-api job (verified live 2026-12-04): Node 22, `npm ci`,
  `npm test`, docker build + smoke.
- v1 plan (`docs/plans/22-minimatch-glob-bump.md`, hash `6684714e...`): carried forward for
  structure, Context, Reason, Validation, and the minimatch / test-exclude overrides.
  Superseded by this v2 (glob ^13.0.7 → ^14.0.6; scope 2 alerts → 3 alerts; GHSA-3g3m
  `auto_dismissed`; Impact now reaches 0 alerts).
- OSV (api.osv.dev, from v1): GHSA-g3hv fixed 11.0.1; GHSA-c859 fixed 11.0.8; GHSA-3g3m
  fixed 13.0.7 / 14.0.2; GHSA-qxr8 fixed 14.0.6.
