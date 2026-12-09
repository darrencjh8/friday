QUESTIONS
q: Eval denominators if reconstructed WEAK subset is small? | a: the eval reports actual denominators per bucket and never inflates them; promotion needs at least 100 valid WEAK negatives in total, counting paired synthetic-context canaries as labelled negatives; if the frozen run cannot reach that, PR-2 does not promote and the shortfall is reported.
q: When does the live eval run? | a: the harness ships in this PR with offline fake-JEV tests; the single frozen live run happens after merge, operator-run with the key from the environment, before any PR-2 promotion decision; prompt and gates are the production scanner's and are frozen before the run, and tuning after seeing results invalidates the run.
q: Choice-relative margin change in pii-scan-alert: recall cost? | a: choice-relative margin is correct by construction, because a choice whose own probability trails another label is not confident; the possible cost is lower recall, and the eval measures WEAK recall after the fix before any promotion.
q: Anchored diff-header regex vs quoted/space filenames? | a: the regex accepts quoted path alternatives, so quoted headers parse as headers; unquoted space-path headers degrade to message-scanned lines including removed/metadata lines, which is explicitly accepted for a Low finding, and the buffered state machine is cut as over-complex.
q: Bootstrap guard for pii-text-scan? | a: no guard will be added, because the script and workflow landed together in 418f0a4 so the default-branch checkout always has the script after merge, and a skip-if-missing guard would convert a loud failure into a silent green; removal of the existing secrets-scan guard rides the PR-2a promotion.

# Plan: #475 PR-1 — mask/margin/parser fixes + labelled JEV eval harness

## Goal

Report-only PR. Fix the three Low findings from code round 7 on the
merged JEV scanner, and ship scripts/jev-pii-eval.py: a frozen,
labelled eval of WEAK-tier precision/recall against live JEV, with
pre-registered promotion thresholds. No enforcement changes.

## Fact checks (verified on origin/main 418f0a4 during adversarial review)

- jev-pii-scan.py build_snippet masks detected spans + digit runs in
  diff mode only; undetected-shape identifiers (@-tokens, lone caps)
  reach the vendor verbatim (R7L1 probe).
- jev_verdict margin is top-two spread regardless of the chosen
  label's probability; same pattern in pii-scan-alert.py
  _jev_is_false_positive (suppression direction) and
  jev_drift_audit.py gate_choice (advisory) (R7L2 probe).
- History parsers in jev-pii-scan.py and pii-scan-names.py enter diff
  state on any line starting "diff --git ", dropping later prose
  message lines (R7L3, inherited pattern).
- Allowlist entries are human-adjudicated (value, commit, file)
  tuples; as bare values most never become WEAK candidates
  (synthetic exclusion + STRONG precedence + TitleCase vs caps-only
  regex) — eval must reconstruct source lines and score WEAK only.

## Changes

1. `_mask_plain` for diff-mode plain segments in build_snippet,
   regexes pinned: whole @-containing token `\S+@\S+` -> "<at:len>",
   then caps token `\b[A-Z]{2,}[A-Z0-9]*\b` not in TECH_WORDS ->
   "<caps:len>", then existing digit masking. Span placeholders are
   separate segments, unaffected. Tests: probed @-email, URI token
   and ABC123-style caps canaries absent from diff snippet; TECH
   caps words (DBS/SGD) preserved.
2. Choice-relative margin in jev-pii-scan.py jev_verdict AND
   pii-scan-alert.py _jev_is_false_positive:
   margin = P(choice) - max(P(others), default 0.0), so a
   single-label probabilities dict yields margin = P(choice);
   missing choice probability -> not confident (margin -1 /
   return False). Computation stays inside the existing try blocks
   (fail-open on any malformed shape). Tests: crafted probabilities
   (choice 0.05 vs top-two 0.75; missing choice key; single-label
   {"real_pii": 0.9}) in both harnesses. jev_drift_audit.py
   unchanged (deferred).
3. Anchored diff-header recognition in both history parsers:
   DIFF_GIT_RE = ^diff --git a/(?:"(?:\\.|[^"])*"|\S+) b/(?:"(?:\\.|[^"])*"|\S+)$
   replaces startswith in jev-pii-scan.py history_records and
   pii-scan-names.py added_lines (quoted paths covered; unquoted
   space-path headers degrade to message-scanned lines incl.
   removed/metadata lines — accepted residual, see QUESTIONS).
   Tests: message line "diff --git not a header" followed by prose
   PII line is scanned in both harnesses.
4. scripts/jev-pii-eval.py (new, stdlib-only, env key only):
   - Reconstructs each allowlist entry's source line(s) via
     `git show <commit>:<file>` (cached per commit/file); failures
     bucketed unreconstructable. A reconstructed candidate is
     labelled FP only if its span overlaps an occurrence of the
     adjudicated value in that line; dedupe key (value, line text);
     lines with zero WEAK candidates bucketed no_weak_candidate.
   - Eval-local only: resets scanner synthetic caches and rebuilds
     the strong matcher with an empty allowlist, so WEAK candidacy
     is measured without upstream exclusion. Production code paths
     unchanged.
   - Scores WEAK tier only; STRONG matches bucketed separately.
     Each candidate judged once through the production
     jev_verdict/is_confident_real gates (frozen), with the exact
     production judge() state template and
     build_snippet(mode="diff") — the shipped diff-mode surface.
     Offline test asserts the captured FakeJev state contains the
     placeholder snippet and Finding type.
   - Fresh paired canaries per WEAK type: realistic alert prose
     (known-real) and synthetic-context prose (known-FP), no marker
     words, values built by concatenation, fabricated numbers not
     in pii-synthetic-numbers.txt.
   - Hard cap 300 live calls; overflow bucketed. Buckets per type:
     tp/fp/tn/fn/error/uncertain/unreconstructable/strong_excluded/
     no_weak_candidate. Latency per call recorded; p50/p95/max
     printed. Output counts, per-type table, model id, date, git
     HEAD SHA and sha256 of scripts/jev-pii-scan.py only — never
     values or lines. Refuses a dirty tree or HEAD != --expect-sha.
   - Metric formulas (pre-registered): precision_t = TP/(TP+FP)
     over confident verdicts; recall_t = TP/(all labelled-real
     candidates of the type except overflow/unreconstructable,
     uncertain/error on real candidates count as FN); a valid WEAK
     negative is a labelled-FP candidate receiving any verdict
     (confident-FP or uncertain; error/overflow excluded from the
     valid count but reported). Thresholds apply aggregate AND
     per-type (types with <10 scored candidates reported unrated):
     block promotion needs precision >= 0.95 and recall >= 0.80;
     auto-redact needs zero FP on >= 100 valid WEAK negatives.
5. Truth-up (from the Truth-up section below, now numbered):
   check-no-pii.py NOTE/docstring state names/short suffixes are
   NOT VERIFIED when the local file is absent. Test asserts stderr
   contains NOT VERIFIED (scripts/test-check-no-pii.py).

## Tests

Primary RED control:
tests.test_jev_pii_scan.JevPiiScanTest.test_choice_relative_margin_rejects_inconsistent_verdict
Command: .venv/bin/python -m unittest discover -s modules/tests
-p test_jev_pii_scan.py
Plus: _mask_plain canary absence (test_jev_pii_scan), crafted-probability
margin cases in scripts/test-pii-scan-alert.py, anchored-header message
tests in both harnesses, eval harness offline test in
modules/tests/test_jev_pii_eval.py under the existing discover
command (temp git repo + fake allowlist + FakeJev: reconstruction,
overlap labelling, buckets, cap, dirty-tree refusal, no values in
stdout), NOT VERIFIED stderr assertion in
scripts/test-check-no-pii.py. Neighbouring suites stay green
(test_issue_205, test-check-no-pii, test_pii_allowlist,
test-pii-scan-alert).

## Truth-up (hallucination prevention, added 2026-12-10)

- scripts/.pii-patterns.local.json does not exist on any reachable
  machine (owner-confirmed; searched prod via ssh friday, this host,
  owner PC). Local name/short-suffix verification is currently dead
  everywhere; check-no-pii PASS must never be reported as full
  verification. Sharpen the NOTE wording in check-no-pii.py main()
  to say names/short suffixes are NOT VERIFIED (absent local file),
  not merely "not checked", and add the same status line to the
  module docstring. No behaviour change beyond wording.

## Exclusions

No JEV_PII_ENFORCE promotion, no --mode changes, no ruleset changes,
no bootstrap guards (cut), no drift-audit margin change, no live JEV
calls in CI or in the recorded test commands.

## Risks

Eval denominators may be small (reported honestly; promotion waits).
Margin fix may lower WEAK recall — measured by the eval itself.
Masking @-tokens could remove context JEV needs for some FP calls —
eval's FP canaries are paired in the same prose shapes.
