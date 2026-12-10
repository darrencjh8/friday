QUESTIONS
q: Is the loan-account name flagged from c03542c real PII or a false positive? | a: Real. Owner adjudicated 2026-12-10: it is the actual account name from the #482 incident (with its balance in the plan doc), so it must be removed from tracked HEAD files, not suppressed.
q: Scrub HEAD occurrences or allowlist the historical tuples? | a: Scrub every tracked HEAD occurrence (plan doc, code comment, test fixtures that copied the name). Do not add allowlist entries for it: suppression hides a real leak. History stays unrewritten (standing Option A decision), so the c03542c tuples remain reportable on Sunday full-history runs until the owner decides otherwise.
q: Which allowlist entries suppress the synthetic person-name fixture? | a: Two entries, detector Presidio / name PII name, commit c0b5811ae37df70761c25bebf8f2b74dc04f4e87, files modules/tests/test_jev_pii_eval.py and scripts/test-pii-scan-alert.py — the exact tuples the scan reported. Existing entries cover older commits; collect() matches exact tuples. Follows the #185 precedent.
q: What replaces the name in code and fixtures? | assumption: the generic fixture name "New Loan" in tests, plain prose ("a new loan account") in the plan doc and code comment. The JS test account id derived from the real name becomes "newloan"; its fixture balance (copied from the real balance) becomes a round -10000.
q: Are the other two findings in the same alert (synthetic card base, caps-name canary in scripts/jev-pii-eval.py) in scope? | a: No. Owner adjudicated only the loan name (real) and the synthetic fixture name (false positive). The other two stay reported until separately adjudicated.

# Plan: scrub real loan-account name, allowlist synthetic fixture tuples (#487)

## Problem

The scheduled PII scan (`.github/workflows/pii-scan.yml`, daily + Sunday
full-history) reported, from recent commits:

- `[PII name] <real loan-account name>` at c03542c6c45e in
  `docs/plans/482-loan-jev-adjudication.md` (lines 16, 162, 227, 233) and
  `modules/portfolio-tracker/src/loan-accounts.js:5`. The #482 plan names the
  owner's actual loan account and its balance in prose; the same
  name was copied into `modules/portfolio-tracker/tests/loan-jev-482.test.js`
  and `modules/hermes/tests/test_learning_commands_plugin.py` fixtures. This
  repository is public, so the name is a real leak, not a scanner artefact.
- `[PII name] <synthetic fixture name>` at c0b5811ae37d in
  `modules/tests/test_jev_pii_eval.py:79` and
  `scripts/test-pii-scan-alert.py:247,249`. That name is a long-standing
  public synthetic fixture (`tests/test_pii_allowlist.py` calls it one);
  allowlist entries exist for older commits (d016d3a9, 1def7962) but
  `collect()` suppresses only exact (detector, name, value, commit, file)
  tuples, so the c0b5811 occurrences still report.

JEV adjudication suppressed 6 other findings in the same run; neither of the
above was confidently adjudicated false-positive, correctly for the real
name and incorrectly for the fixture.

## Evidence

- `scripts/pii-scan-alert.py`: `collect()` drops a finding only when its
  exact 5-tuple is in `scripts/pii-scan-allowlist.json`; `adjudicate()` asks
  JEV per (name, value) with locations only. `load_allowlist()` fails the run
  on a malformed file, so entries must keep the exact five-key shape.
- `scripts/pii-scan-names.py` excludes `scripts/pii-scan-allowlist.json`
  from the name scan; `scripts/check-no-pii.py` scans it but passes because
  the values are not forbidden literals.
- #185 precedent (`docs/plans/185-pii-allowlist-false-positives.md`,
  `modules/tests/test_issue_185.py`): false positives are allowlisted per
  exact tuple, proven by a control test feeding the tuples through
  `collect()`; commit messages and new test files must not quote the flagged
  values or the next scan flags them again (commit-message hits cannot be
  allowlisted).
- Reproduction recorded with dev-loop at base c03542c: the new control test
  fails naming 4 tracked files still containing the real name and 0 fixture
  allowlist entries for c0b5811.

## Changes

1. Scrub the real account name from tracked HEAD files (no allowlist entry):
   - `docs/plans/482-loan-jev-adjudication.md`: line 16 becomes "a new loan
     account added 2026-12-09" (name and balance dropped); the example and
     rollout lines use generic wording; the account list on line 227 becomes
     "the current loan accounts".
   - `modules/portfolio-tracker/src/loan-accounts.js`: drop the parenthetical
     real name from the header comment.
   - `modules/portfolio-tracker/tests/loan-jev-482.test.js`: fixture name
     becomes the generic fixture name, including the split-token
     newline-sanitisation fixture (name-part, escaped newline, name-part);
     account id and its uses become "newloan"; the fixture balance copied
     from the real balance becomes a round -1000000 cents (assertions updated
     to match).
   - `modules/hermes/tests/test_learning_commands_plugin.py`: fixture name
     and the expected reply string use the generic fixture name.
   The bank-product keyword "mari bank" in
   `modules/expense-tracker/src/orchestrator.js` is a product name, not the
   account name, and stays. This plan file carries neither the real name nor
   the real balance tokens (round-1 finding H1); the control test enforces
   the same for every tracked file.
2. `scripts/pii-scan-allowlist.json`: append two Presidio / "PII name"
   entries for the fixture name at commit
   c0b5811ae37df70761c25bebf8f2b74dc04f4e87, files
   `modules/tests/test_jev_pii_eval.py` and `scripts/test-pii-scan-alert.py`.
3. `modules/tests/test_issue_487_pii_loan_name.py`: the RED/GREEN control.
   It never writes either flagged value literally (the real name and the old
   balance tokens are assembled from parts; fixture tuples are read from the
   allowlist). It asserts: no tracked HEAD file contains the real name, its
   escaped split-token form, or the old balance tokens (word-boundary match,
   so unrelated digit runs containing the digits as a substring do not trip
   it); no allowlist entry carries the real name; the c0b5811 fixture
   entries' file set equals the two expected files exactly, each entry's
   value occurs in its named HEAD file (round-1 finding M1, #185 pattern),
   and `collect()` with the shipped allowlist suppresses both tuples.
   Auto-discovered by CI (`unittest discover -s modules/tests -p 'test_*.py'`).

No behaviour change: a docs/comment/fixture scrub plus two allowlist tuples.

## Out of scope

- Rewriting git history (standing decision; historical c03542c tuples remain
  in history and will still report on full-history runs).
- The card-base and caps-name canary findings from the same alert.
- The private wiki accounts page, which legitimately names the account.

## Verification

- `python3 modules/tests/test_issue_487_pii_loan_name.py` passes at HEAD
  (recorded RED at base c03542c).
- `python3 tests/test_pii_allowlist.py` and
  `python3 scripts/test-pii-scan-alert.py` still pass.
- `python3 scripts/check-no-pii.py` still passes (allowlist file is scanned
  by it; the added values are not forbidden literals).
- `python3 -m unittest modules.hermes.tests.test_learning_commands_plugin`
  passes (fixture rename).
- `npx vitest run tests/loan-jev-482.test.js` in
  `modules/portfolio-tracker` passes (fixture rename).
- `rg` over tracked files finds no remaining occurrence of the real name
  (the control test performs the same check over `git ls-files`).
- Dev-loop review round, then push branch and create PR; Muse board review
  per repo rules, then merge.
