QUESTIONS
q: Is the caps-name canary in scripts/jev-pii-eval.py real PII or a mock? | a: Mock. Owner adjudicated 2026-12-10: the name was invented for the labelled JEV eval canaries in scripts/jev-pii-eval.py (labelled_real entries are synthetic shapes by construction). Suppress, following #185/#487.
q: Which tuple exactly? | a: One entry: detector Presidio, name PII name, the assembled mock value, commit c0b5811ae37df70761c25bebf8f2b74dc04f4e87 (unchanged by the #491 history rewrite, which replayed only c03542c onward), file scripts/jev-pii-eval.py. The value is never written literally in this plan, the control test, issue text, or commit messages (commit-message hits cannot be allowlisted).
q: Does the entry also silence the JEV semantic scan? | a: Production only. scripts/jev-pii-scan.py synthetic_values() includes allowlist values, so the caps-name candidate is dropped before JEV is asked there. The eval harness clears those sets eval-locally (reset_caches) and reconstructs allowlist entries as labelled negatives, so the entry needs the Changes-3 guard to avoid duplicating the canary with the opposite label (round-1 finding M1).

# Plan: allowlist mock caps-name canary tuple (#491)

## Problem

The scheduled PII scan reports `[PII name] <mock caps name>` at
c0b5811ae37d `scripts/jev-pii-eval.py:91`. Line 91 is a labelled eval canary
(`account holder <NAME> confirmed the transfer`, labelled_real=True): the
name is invented test data in the #475 eval harness. `collect()` suppresses
only exact (detector, name, value, commit, file) tuples, and no entry covers
this one, so it reports on every full-history run.

## Evidence

- `scripts/pii-scan-names.py` emits Presidio findings
  (`DetectorName: Presidio`, `ExtraData.name: PII name`), rendered by
  `scripts/pii-scan-alert.py` as `[PII name] <value>`; JEV semantic records
  would render `[PII semantic (JEV)]`, so the detector is Presidio.
- `scripts/jev-pii-eval.py:91` canary list is synthetic by construction
  (paired labelled_real examples); base commit c0b5811 is untouched by the
  #491 rewrite (only c03542c onward replayed; verified ancestor intact).
- #185/#487 precedent: exact-tuple allowlist entry + control test feeding
  the tuple through `collect()` with the shipped allowlist.
- Round-1 finding M1: `jev-pii-eval.py` `reset_caches` clears the
  synthetic/allowlist sets eval-locally, and `build_candidates`
  reconstructs every allowlist entry as labelled_real=False with no dedupe
  against the canaries. Adding this entry unguarded would duplicate the
  line-91 canary (labelled_real=True) as a False candidate from
  scripts/jev-pii-eval.py, distorting caps-name metrics on any eval rerun.
- Reproduction recorded with dev-loop at base b785382: control test fails,
  0 entries for the tuple.

## Changes

1. `scripts/pii-scan-allowlist.json`: append one entry
   `{"detector": "Presidio", "name": "PII name", "value": <mock value>,
   "commit": "c0b5811ae37df70761c25bebf8f2b74dc04f4e87",
   "file": "scripts/jev-pii-eval.py"}`.
2. `modules/tests/test_issue_491_pii_caps_canary.py`: RED/GREEN control,
   #185/#487 pattern. Assembles the value from parts (never literal);
   asserts exactly one matching entry, the value occurs in the named HEAD
   file, and `collect()` with the shipped allowlist suppresses the tuple.
   Auto-discovered by CI (`unittest discover -s modules/tests`).
3. `scripts/jev-pii-eval.py` (M1): in `build_candidates`, skip allowlist
   entries whose file is the eval script itself — its lines are already
   labelled as canaries, so reconstruction would duplicate them with the
   opposite label. The control test asserts `build_candidates` on a temp
   repo yields no labelled_real=False candidate from that file.

No production behaviour change: one allowlist tuple, one eval-harness
guard, one control. The eval canary set is unchanged by construction
(guard), so #475 metrics stay comparable.

## Out of scope

- The synthetic card-base finding from the same alert (not adjudicated).
- `scripts/jev-pii-eval.py` itself (canary stays; eval depends on it).
- Detector/scan changes.

## Verification

- `python3 modules/tests/test_issue_491_pii_caps_canary.py` passes at HEAD
  (recorded RED at base b785382).
- `python3 tests/test_pii_allowlist.py`,
  `python3 scripts/test-pii-scan-alert.py`,
  `python3 scripts/check-no-pii.py` still pass; shipped allowlist still
  loads (`load_allowlist` strictness).
- `python3 -m unittest modules.tests.test_issue_487_pii_loan_name` still
  passes (allowlist grew by one unrelated entry).
- `python3 -m unittest modules.tests.test_jev_pii_eval` still passes
  (eval guard does not disturb reconstruction of other files).
- Dev-loop review round, PR, Muse board review, merge (repo rules).
