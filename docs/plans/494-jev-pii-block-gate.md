QUESTIONS
q: Block or warn when a PR diff adds a Title-case person/account name? | a: Block unless JEV confidently confirms false_positive (owner-approved prevention 2026-12-10). Spike on the #482 diff: JEV judged the real account name false_positive at conf 0.2-0.49 while fixture names judged confident FP (0.94), so block-on-confident-real alone would not have stopped it; the confident-FP escape is the load-bearing piece.
q: What happens when JEV is unavailable or returns no verdict? | assumption: Fail open for person-name candidates (verdict None passes), consistent with every existing JEV path in this repo; STRONG hits still block deterministically. Prevention has a hole only during a JEV outage.
q: Make jev-pii-diff a required check? | a: Yes, owner-approved. Added to the branch ruleset required_status_checks after this PR merges (the gate script is taken from the base branch, so enforcement starts with the first PR based on the merged script). Ruleset edit follows the backup/PUT/verify pattern used for the #491 rewrite window.
q: How does an author pass a false block? | a: Two-PR escape (round-1 H1): the CI gate runs the BASE branch script+allowlist from `.tools`, never the PR head copy, so a same-PR allowlist entry cannot unblock its own PR. Sequence: (1) allowlist-only PR adds the value — diff mode generates no person-name candidates from scripts/pii-scan-allowlist.json itself (same file exclusion history mode already applies via pathspec); (2) after merge, the using PR passes because the base allowlist now drops the value. Local pre-push uses the head allowlist and would pass earlier; CI is authoritative.
q: Eval impact of a new candidate type? | a: jev-pii-eval TYPES gains person-name with labelled canaries (assembled values only). judge_candidate applies the same inverted rule for person-name (predicted real unless confident FP) so metrics measure the production diff rule. Reconstruction test expectations change (named below); person-name is rated only if reconstruction supplies >=10 scored, else unrated like other types.

# Plan: block-mode JEV PII diff gate with person-name candidates (#494)

## Problem

A real loan-account name merged via #482 (c03542c) because no PR gate could
see it: the scheduled scan is email-only by design, `check-no-pii.py` covers
hashed literals only (names explicitly unverified), `jev-pii-diff` runs in
report mode (exit 0 always) and is not a required status check, and no weak
candidate covers Title-case names.

## Fact-check / spike (scripts at origin/main be2a38e)

- #482 diff replayed through `candidates_for_line` (`git show c03542c
  --format= --patch` fed to `_diff_items`/`candidates_for_line`; Title-only
  regex `[A-Z][a-z]+ [A-Z][a-z]+` counted separately): 1236 added lines, 12
  existing weak candidates (1 balance-amount, 11 caps-name). Title-only
  hits: 43 / 8 unique. With maximal-match person spans (Changes 1) the new
  type adds <=43 candidates, total weak well under the 200 cap.
- `secrets-scan.yml` jev-pii-diff checks out the BASE script into `.tools`
  and the PR head into `.pr`, then runs the base script: its
  `synthetic_values()` reads the BASE allowlist. Head allowlist edits have
  no effect on their own PR's gate (round-1 H1) — hence the two-PR escape
  in QUESTIONS and the allowlist-file exclusion below.
- History mode already excludes `scripts/pii-scan-allowlist.json` by
  pathspec (`:!scripts/pii-scan-allowlist.json`); diff mode gains the same
  exclusion for person-name candidates so allowlist-only PRs can merge.
- Live JEV spike (diff-mode snippets, VERDICT_Q): real account name in its
  two original contexts -> false_positive conf 0.2 / 0.49; fixture name ->
  false_positive conf 0.94; product/account names -> FP conf 0.44-0.58.
  Conclusion: confident-real gating misses the target case; confident-FP
  escape (conf >= 0.65, margin >= 0.3, the existing MIN_CONF/MIN_MARGIN)
  separates them.
- `scan_diff(mode=block, enforce=True)` already exits 1 on STRONG, on
  overflow, and on confident-real WEAK; `scripts/hooks/pre-push` already
  runs block mode but only enforces WEAK with env opt-in.
- Ruleset `Default protection` (id 24828158) required contexts:
  portfolio-tracker, gitleaks, expense-tracker, actual-api, docs-drift,
  hermes-scripts. `jev-pii-diff` absent.
- Eval: `TYPES` in jev-pii-eval.py drives per-type completeness; canaries
  are labelled examples per type; `test_jev_pii_eval` asserts every canary
  generates its type.

## Changes

1. `scripts/jev-pii-scan.py`:
   - `weak_spans`: add person-name candidates from the maximal-match
     regex `\b[A-Z][a-z]+(?: [A-Z][a-z]+)+\b` (2+ Title tokens, greedy, so a
     3-token name yields one span equal to its whole allowlist entry —
     round-1 M1), tagged `person-name`. Existing synthetic/allowlist value
     drop (exact span text) and STRONG precedence apply unchanged.
   - `scan_items`: skip person-name candidates entirely when the item file
     is `scripts/pii-scan-allowlist.json` (diff mode; history mode already
     excludes the file by pathspec) so allowlist-only PRs merge (H1).
   - `scan_items`: for remaining `person-name` candidates in diff mode
     only, invert the verdict rule — record a blocking weak record unless
     JEV is confidently false_positive (`is_confident_false_positive`,
     mirroring `is_confident_real` gates) or the verdict is None (JEV
     error, fail-open). Uncertain verdicts block. History/github modes
     keep current semantics (raw mode never inverts).
   - `is_confident_false_positive` helper beside `is_confident_real`.
2. `scripts/jev-pii-eval.py`: `TYPES` += `person-name`; canaries gain a
   labelled_real=True holder line (assembled synthetic name, no literal)
   and a labelled_real=False fixture-product line. `judge_candidate`
   applies the inverted rule for person-name (predicted `real` unless
   confident FP; error stays `error`) so metrics measure the production
   diff rule (M2). Reconstruction of the shipped allowlist still skips the
   eval script itself per #491; `reset_caches` unchanged.
3. `.github/workflows/secrets-scan.yml`: jev-pii-diff step ->
   `diff --mode block` with `JEV_PII_ENFORCE=1` env; step name updated.
4. `scripts/hooks/pre-push`: default `JEV_PII_ENFORCE` to 1 when unset
   (escape hatch: export 0), comment updated.
5. Tests (full verdict/mode/key matrix, M3):
   - `modules/tests/test_issue_494_person_name_gate.py` (new RED control):
     assembled real-name-shaped line blocks under fake-JEV FP-low-conf,
     passes under confident-FP, passes on JEV error; uncertain verdict
     blocks; shipped allowlisted value yields no candidate; `.tools`/`.pr`
     split simulation: a module loaded from a temp base script dir without
     the entry still generates+blocks the candidate even when a second
     temp head copy's allowlist contains it (H1). No flagged literal.
   - `modules/tests/test_jev_pii_scan.py`: FakeJev gains a `jevfplow`
     marker (FP conf 0.49); cases: person-name candidate generated
     (maximal span), 3-token allowlisted value dropped with no shipped
     2-token prefix (synthetic set temporarily replaced, restored after),
     block/pass/error/uncertain scan_diff outcomes, raw-mode non-inversion
     (FP-low person-name yields no record; confident-real still records),
     no-key pass with empty overflow, report-mode exit 0, allowlist-file
     exclusion (person-name in scripts/pii-scan-allowlist.json diff item
     produces no record), wiring asserts: secrets-scan.yml jev-pii-diff
     step contains `--mode block` and `JEV_PII_ENFORCE`, pre-push hook
     contains the default-enforce line.
   - `modules/tests/test_jev_pii_eval.py`: reconstruction test expectations
     updated for the person-name labelled candidate from the 3-token
     fixture line (types list gains `person-name`; bucket asserts updated
     to the verified new values); existing canary-type loop then covers the
     new canaries automatically.
6. Post-merge ops (not in this PR): PUT ruleset 24828158 adding
   `jev-pii-diff` to required_status_checks (backup first, verify after);
   probe PR adds one plain-text markdown line with a contiguous invented
   non-allowlisted Title-case name (synthetic only, never a shipped
   fixture name, never assembled in code) — check must fail and merge
   must be blocked; then close the probe.

## Out of scope

- Presidio/NLP in the PR gate (regex candidate + JEV escape is the measured
  sufficient shape; revisit if FP-block rate is unworkable).
- Inverting history/github modes; flipping github-mode enforce.
- The synthetic card-base allowlist question from the #475 alert.

## Risks

- False blocks on new legit Title-case strings: escape is the two-PR
  sequence in QUESTIONS (allowlist-only PR first — gate ignores
  person-name candidates from the allowlist file itself — then the using
  PR), reviewed like #185/#487 entries. Same-PR escape does not work in
  CI (base-script split, H1).
- JEV cost/latency scales with candidate count (measured 43 Title hits on
  the largest recent diff; cap 200, overflow blocks -> split the PR).
- JEV outage: person-name gate opens (fail-open); STRONG still blocks.

## Verification

- `python3 modules/tests/test_issue_494_person_name_gate.py` RED at base
  be2a38e (control ran on the pre-plan-commit tree at be2a38e: no
  person-name candidate; FP-low-conf diff exit 0), GREEN at HEAD.
- `python3 -m unittest discover -s modules/tests -p 'test_jev_pii_scan.py'`
  and `-p 'test_jev_pii_eval.py'` pass; `test_issue_487`/`491` controls pass.
- `python3 scripts/check-no-pii.py` passes (no new flagged literals:
  assembled test values only).
- Replay: #482 diff through `scan_diff(mode=block, enforce=True)` with a
  fake-JEV FP-low-conf verdict exits 1; with confident-FP exits 0.
- After merge: ruleset readback shows `jev-pii-diff` required; probe PR
  with the contiguous invented non-allowlisted name line (Changes 6)
  shows the check failing and merge blocked.
