QUESTIONS
q: JEV endpoint, model, and gates to reuse? | a: https://api.typesafe.ai/v1/systemone, jev-latest, conf >= 0.65 and margin >= 0.3, exactly as scripts/pii-scan-alert.py:40-44 and the ask() pattern in scripts/jev_drift_audit.py:78-94.
q: Is sending unpublished pre-push candidates to the vendor acceptable? | assumption: owner accepted sending candidate values to TypeSafe for scan findings in #205 (docs/plans/205-pii-jev-adjudication.md, residual risk stated); pre-push sends only ambiguous candidates, digit-shape-masked where context suffices, and JEV is env-disableable with fail-open semantics. Plan reviewer and human approver to confirm.
q: Blocking thresholds for the CI diff gate? | assumption: this change ships report-mode (exit 0, counts only); promotion to blocking after a labelled eval (allowlist false positives + planted canaries on test branches). The script's block mode is used now only by the local pre-push hook.
q: SystemOne state size limits? | assumption: keep states <= 3000 chars (drift audit uses <=900-char fills); chunk by file/context, cap chunks per run via JEV_PII_MAX_CHUNKS (default 200). ponytail: cap is the ceiling; raise only with measured latency/cost.
q: Does PATCH redaction purge prior GitHub body versions from public view? | assumption: not relied upon; PATCH replaces current body, owner is notified by the same run's comment/email path, and quote-unmatched findings fall back to a comment-only warning naming types and locations, never values.
q: Which existing detectors are reused rather than reimplemented? | a: scripts/check-no-pii.py strong generic/hashed matchers via importlib (same pattern modules/tests/test_issue_205.py uses for pii-scan-alert.py); weak-context candidate regexes (account-suffix, balance+amount) are new and minimal.

# Plan: JEV semantic PII detection (#475)

## Goal

JEV already adjudicates false positives in the scheduled scan
(scripts/pii-scan-alert.py, #205). Add JEV *detection* where regex is
blind: prose excerpts combining bank + suffix + amount + ref, weak-context
candidate lines in history, and issue/PR/comment text. Deterministic
gates (gitleaks tip-tree, check-no-pii hashed/generic) stay sole blockers
for strong hits. JEV verdicts are advisory except confident-real in the
local pre-push hook.

## Fact checks (already read)

- pii-scan-alert.py:190-244: _jev_is_false_positive fail-open (no key,
  error, malformed, uncertain, low conf/margin all report); only
  PII-shape detectors + Presidio names + URI(shape-only) are sent;
  credential detectors always emailed. adjudicate() runs after collect().
- jev_drift_audit.py:78-119: ask() SystemOne contract, gate_choice /
  gate_evidence thresholds (0.65/0.3/0.6), evidence round quotes exact
  doc words (noul) — the span-quote mechanism redaction needs.
- pii-scan.yml: scheduled TruffleHog + Presidio names, findings emailed
  via pii-scan-alert.py, FULL_HISTORY env pattern, public-log hygiene
  (no values printed/discarded stderr).
- secrets-scan.yml: gitleaks PR tip-tree + pii-literals jobs; author-email
  report-mode precedent for warn-first rollout.
- modules/tests/test_issue_205.py: FakeJev/FakeSMTP urlopen stubbing
  pattern for offline JEV tests; .github/workflows/test.yml discovers
  modules/tests/test_*.py automatically.
- Scan of 2026-12-09 (this session): no confirmed live card/NRIC/
  personal-email in tip tree; residual shapes are weak contexts —
  account-suffix 594 tree hits (mostly fixtures), balance+amount
  same-line excerpts in plan files and one issue comment (#184 cluster),
  LAN/tailnet topology lines. These are exactly the candidate classes
  with no deterministic verdict today.

## Design

One new stdlib-only script, scripts/jev-pii-scan.py. Subcommands:

1. `history` (Phase 0): parse `git log --all -p -U0` added lines + commit
   messages (condensed from pii-scan-names.py added_lines). Candidate =
   strong match (check-no-pii matcher) OR weak context. Group candidate
   lines by file, chunk <=3000 chars, one semantic JEV call per chunk.
   Emit TruffleHog-shaped JSONL (DetectorName JevSemantic, ExtraData
   name "PII semantic", Raw = trimmed candidate line, SourceMetadata Git
   commit/file/line) for confident-real chunks only. Fed to
   pii-scan-alert.py as an extra input file; its adjudicate() ignores
   this detector name (always reported), so no double JEV spend.
   FULL_HISTORY env mirrors pii-scan-names.py (--since=2.days default).
2. `text` (core for Phase 1): stdin JSONL {label, text}. Semantic JEV
   per chunk (paragraph split, <=3000 chars, max 3 chunks/text).
   Output JSONL verdicts to a file; stdout prints counts only, never
   values or evidence quotes.
3. `github --kind ... --id ... [--pr ...]`: fetch body via gh api
   (issue / pull / issue-comment / pr-review / pr-review-comment),
   scan, then: confident-real + evidence quote found verbatim in text
   -> PATCH body with quote replaced by "«redacted»"; confident-real
   without quote -> post comment naming types/locations only; else
   exit 0 silent. Without GH_TOKEN: report counts only, no writes.
4. `diff [--mode report|block]`: unified diff on stdin (or --base/--head).
   Added lines only. Strong regex hit = block-worthy in block mode
   regardless of JEV. Weak candidates go to JEV; confident-real blocks
   in block mode, counts-only in report mode (default).

Shared rules: no JEV_API_KEY -> JEV skipped (strong regex still
reported/blocking; weak candidates dropped with a printed count);
JEV error/uncertain/low-gate -> not confident-real (fail-open);
ThreadPoolExecutor(4) like jev_drift_audit.py; stdout/stderr never
carry candidate values (history mode writes values only into its
output file, consumed by the email step in RUNNER_TEMP).

Semantic question (new, JEV): choice real_pii / false_positive /
uncertain. Instructions: real_pii when excerpt contains a real
person's financial identifiers in context (bank + account/card suffix
+ amount/ref), contact data, government IDs, home-network addressing,
or a quoted real bank/alert excerpt about an identifiable person;
false_positive for synthetic fixtures, placeholders, examples,
product names, ports, counts, timestamps; uncertain when evidence
does not decide. Evidence round reuses drift pattern: quote the exact
substring that is the PII, else NONE.

## Workflow changes

- .github/workflows/pii-text-scan.yml (new): triggers issues
  (opened,edited), issue_comment (created,edited),
  pull_request_target (opened,edited), pull_request_review
  (submitted,edited), pull_request_review_comment (created,edited).
  permissions contents:read, issues:write, pull-requests:write.
  Checkout pinned to default branch (trusted script; PR code never
  executed). Kind/id passed via env: from event context (numeric).
  JEV_API_KEY only on the scan step. timeout-minutes 10.
- secrets-scan.yml: new jev-pii-diff job, PRs only, report mode:
  git diff base...HEAD | jev-pii-scan.py diff. timeout-minutes 15.
- pii-scan.yml: new step after name scan (continue-on-error, id jev):
  jev-pii-scan.py history > jev-findings.jsonl; email step gains the
  file as extra input when present; failed jev step fails run at end
  (same pattern as names step).

## Pre-push hook (Phase 3)

scripts/hooks/pre-push (sh, executable): run check-no-pii.py, then
`git diff @{upstream}...HEAD` (fallback origin/main...HEAD) piped to
jev-pii-scan.py diff --mode block. JEV key from env; absent key =
strong-regex only. Header comment documents install
(ln -s ../../scripts/hooks/pre-push .git/hooks/pre-push from repo root
worktree .git/hooks). Digit-shape masking applies to JEV states in
this mode where the candidate type allows (suffix/amount digits ->
length+class shape; names/email sent raw only when JEV adjudication
needs the value — same tradeoff accepted in #205).

## Tests (modules/tests/test_jev_pii_scan.py, discovered by test.yml)

FakeJev urlopen stub (test_issue_205 pattern), no network:
- candidate extraction: strong email flagged; suffix/balance contexts
  flagged; bare parenthesised ports NOT candidates.
- chunk verdicts: confident-real reported, false_positive suppressed,
  uncertain reported as not-real (no block), JEV error fail-open.
- no key: strong reported, weak dropped.
- diff mode: report exit 0 with confident-real; block exit 1 on
  confident-real and on strong hit without key.
- text mode: stdout and output records contain no raw canary value.
- redaction unit: quote present -> replaced once; quote absent -> None.
- history mode on a temp git repo: output JSONL parses through
  pii-scan-alert.collect() shape (DetectorName/ExtraData/Git fields).

## Exclusions

No branch-ruleset/settings changes (follow-up). No auto-edit of commit
messages. No OCR/binary scanning. No new dependencies. No threshold
promotion to blocking in CI (report-mode ships; block mode local hook
only). jev-drift artifact/issue publication unchanged (separate risk).

## Risks

Vendor send of unpublished candidates (Phase 3) — assumption flagged
in QUESTIONS. JEV latency on Sunday full-history — chunk cap +
continue-on-error keeps email path intact. Quote-based redaction can
mangle if quote spans markdown — replace exact substring only, first
occurrence, verify present before PATCH.
