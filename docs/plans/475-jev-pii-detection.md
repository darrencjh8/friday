QUESTIONS
q: JEV endpoint, model, and gates to reuse? | a: https://api.typesafe.ai/v1/systemone, jev-latest, conf >= 0.65 and margin >= 0.3, exactly as scripts/pii-scan-alert.py:40-44 and the ask() pattern in scripts/jev_drift_audit.py:78-94. No noul evidence round anywhere: noul returns a numeric score (jev_drift_audit.py:97-99), not quote text, so redaction spans come from local candidate extraction only (H1).
q: Is sending unpublished pre-push candidates to the vendor acceptable? | assumption: issue #205 accepted sending scan-finding values to TypeSafe with residual risk stated in its plan thread (scripts/pii-scan-alert.py:36-39 records the decision in code). This plan narrows that precedent: strong hits are NEVER sent to JEV in any mode; only weak/contextual candidates go, and in pre-push/diff mode the candidate span is placeholder-masked and all digit runs masked. Human approver to confirm.
q: What blocks, day one? | a: deterministic strong hits block in pre-push (local list + generic matcher). JEV-driven enforcement (github PATCH, pre-push block on weak-confident) ships behind JEV_PII_ENFORCE, default off; CI diff job is report-mode. Promotion after a labelled eval (allowlist FP + planted canaries), follow-up issue. (M3)
q: SystemOne state size limits and run caps? | assumption: states <= 3000 chars (drift audit uses <=900-char fills); candidate-first ordering; JEV_PII_MAX_CHUNKS default 200 with LOUD overflow: overflow candidates are counted on stdout, emitted as unscanned-overflow records in history mode, block in diff block-mode, and warn in github mode. Silent bypass via cap is a bug. ponytail: cap is the ceiling; raise only with measured latency/cost.
q: Does PATCH redaction purge prior GitHub body versions from public view? | assumption: not relied upon; PATCH (enforce mode only) replaces current body after re-GET/hash-compare, owner notified, quote-unmatched replaced-all-occurrences fallback is comment-only warning naming types/locations, never values.
q: Which existing detectors are reused rather than reimplemented? | a: scripts/check-no-pii.py strong generic/hashed matchers via importlib (same pattern modules/tests/test_issue_205.py uses for pii-scan-alert.py), incl. its synthetic allowlist; history exclusions copied from pii-scan-names.py git_log (package-lock.json, scripts/pii-scan-allowlist.json). Weak-context candidate regexes (account-suffix, balance+amount) are new and minimal.

# Plan: JEV semantic PII detection (#475)

## Goal

JEV already adjudicates false positives in the scheduled scan
(scripts/pii-scan-alert.py, #205). Add JEV *detection* where regex is
blind: prose excerpts combining bank + suffix + amount + ref, weak-context
candidate lines in history, and issue/PR/comment text. Deterministic
gates (gitleaks tip-tree, check-no-pii hashed/generic) stay sole blockers
for strong hits. JEV enforcement ships default-off behind
JEV_PII_ENFORCE until a labelled eval promotes it.

## Fact checks (already read)

- pii-scan-alert.py:190-244: _jev_is_false_positive fail-open (no key,
  error, malformed, uncertain, low conf/margin all report); only
  PII-shape detectors + Presidio names + URI(shape-only) are sent;
  credential detectors always emailed. adjudicate() runs after collect().
- jev_drift_audit.py:78-119: ask() SystemOne contract, gate_choice
  thresholds 0.65/0.3. Its noul evidence round returns a SCORE
  (gate_evidence compares >= 0.6; modules/expense-tracker/src/jev.js
  wraps Number(...)) — not extractable quote text. H1: this plan does
  not use noul for spans.
- pii-scan.yml: scheduled TruffleHog + Presidio names, findings emailed
  via pii-scan-alert.py, FULL_HISTORY env pattern, public-log hygiene.
- secrets-scan.yml: gitleaks PR tip-tree + pii-literals jobs; author-email
  report-mode precedent for warn-first rollout.
- modules/tests/test_issue_205.py: FakeJev/FakeSMTP urlopen stubbing,
  exploding-stub no-key case; test.yml discovers modules/tests/test_*.py.
- Session scan 2026-12-09 (masked JSONL under /tmp/opencode, not
  committed): no confirmed live card/NRIC/personal-email in tip tree;
  residual weak shapes — account-suffix contexts (mostly fixtures),
  balance+amount excerpts in plan files and one issue comment,
  LAN/tailnet topology lines. Exactly the no-deterministic-verdict
  classes this change targets.

## Design

One new stdlib-only script, scripts/jev-pii-scan.py. One candidate
core, one chunker, stdin/file inputs only (no --base/--head, no
standalone text CLI — text scanning is an internal function exercised
by github mode and tests).

Candidates per line, two tiers, STRONG precedence (M3): STRONG spans
computed first; any WEAK span overlapping a STRONG span is dropped
(mirrors check-no-pii.py:175-180 span subtraction). A 16-digit
Luhn-valid card is STRONG only, never sent to JEV.
- STRONG: check-no-pii matcher spans (hashed set + generic: long
  numbers, alnum refs, LAN IPs incl. 192.168, telegram ids, personal
  emails) minus synthetic allowlist. Never sent to JEV, any mode.
- WEAK: account-suffix contexts, balance+amount same-line, SG phone
  shape, NRIC shape, card Luhn-valid, tailnet hostnames, CAPS
  name-shape. Sent to JEV per candidate with a bounded context
  snippet (M2/M8/M9), constructed INDEX-BASED in this order:
  (1) compute STRONG and WEAK spans (start,end,type) on the full
  line; (2) clip a window to [span_start-120, span_end+120] trimmed
  to <=300 chars total, always fully containing the candidate span
  EXCEPT a span longer than 300 chars: raw modes send its first 300
  chars, diff mode replaces it whole with "<type:full_len>";
  (3) assemble the snippet segment by segment over the window:
  STRONG spans -> "«strong-redacted»"; in pre-push/diff mode EVERY
  WEAK span intersecting the window (not only the chunk's own
  candidate) -> "<type:len>" placeholder; plain text segments are
  digit-masked to "<N>d" in diff mode only; placeholders are
  inserted as segments and never digit-masked (their len digit
  stays intact). In history/github modes (content already public)
  WEAK spans are sent raw by design. The local span text stays
  local for redaction. Locations (file:line or object label) always
  included.

JEV semantic question (new): choice real_pii / false_positive /
uncertain per candidate, instructions: real_pii when the candidate
in context is a real person's financial identifier/contact/ID or a
quoted real bank/alert excerpt about an identifiable person;
false_positive for synthetic fixtures, placeholders, examples,
product names, ports, counts, timestamps; uncertain when evidence
does not decide. Confident-real = choice real_pii + conf >= 0.65 +
margin >= 0.3 (same gates as pii-scan-alert). Everything else
(error, uncertain, low gate, no key) = not confident-real.

Strong-hit matrix (H2) — JEV never gates STRONG outcomes:
| mode    | STRONG result                                            |
| history | always emit record (email path), JEV not consulted     |
| github  | redact span in place (enforce) or warn comment; always |
| diff    | block-mode: exit 1; report-mode: counted, exit 0       |
JEV-error + STRONG tests required per mode.

Subcommands:

1. `history` (Phase 0): git log --all -p -U0 added lines + commit
   messages (condensed from pii-scan-names.py added_lines, incl. its
   pathspec exclusions). Per-candidate records with PINNED
   non-adjudicable names (H1 — pii-scan-alert.py:45 adjudicates on
   ExtraData.name, so these must never collide with PII email/phone/
   NRIC/card/address/name or URI):
   DetectorName JevSemantic + name "PII semantic (JEV)" (weak,
   confident-real only); DetectorName CheckNoPii + name
   "PII strong (check-no-pii)" (strong, always);
   DetectorName JevSemanticOverflow + name "PII unscanned overflow"
   (cap overflow). Raw = matched span text only, own commit/file/
   line (M6). Output JSONL consumed by pii-scan-alert.py: names above
   are never adjudicable there -> always reported, no double spend
   (tested through adjudicate() with exploding urlopen).
   FULL_HISTORY env mirrors pii-scan-names.py.
2. `github --kind K --id N [--pr N]` (Phase 1): scan title AND body
   (M1). Endpoint table (M2), repo from GITHUB_REPOSITORY:
   | kind | GET | PATCH | comment target |
   | issue | /issues/{n} | /issues/{n} title+body | /issues/{n}/comments |
   | pr | /issues/{n} | /issues/{n} title+body | /issues/{n}/comments |
   | issue-comment | /issues/comments/{id} | /issues/comments/{id} body | /issues/{n}/comments (n from issue_url) |
   | pr-review | /pulls/{pr}/reviews/{id} | none (comments endpoint) | /issues/{pr}/comments |
   | pr-review-comment | /pulls/comments/{id} | /pulls/comments/{id} body | /issues/{pr}/comments |
   Via gh api subprocess; GH_TOKEN env required for any write,
   absent token = counts-only, no writes (tested). Enforcement
   (M3/M4): STRONG spans and confident-real WEAK spans are redacted
   only when JEV_PII_ENFORCE=1; default is comment-only warning
   (types/locations, marker `<!-- jev-pii-scan -->`, deduped by
   listing existing comments for marker). Enforce path: replace ALL
   occurrences of each span per field; re-GET and hash-compare title
   and body SEPARATELY against scanned values immediately before
   PATCH, abort write if either changed (M1); kinds without an
   editable title are comment-only for title findings (title exists
   only on issue/pr). Workflow concurrency group per object prevents
   self-overlap.
3. `diff [--mode report|block]` (Phase 2 + hook): unified diff on
   stdin, added lines only. STRONG -> per matrix. WEAK -> JEV;
   confident-real blocks only in block mode AND JEV_PII_ENFORCE=1
   for weak (strong blocks in block mode regardless). Overflow in
   block mode fails closed (exit 1, count printed). Default report.

Shared: ThreadPoolExecutor(4) (drift audit pattern); JEV_PII_MAX_CHUNKS
cap with loud overflow (above); stdout/stderr never carry candidate
values or JEV evidence (no evidence round exists); history mode
writes Raw spans only into its RUNNER_TEMP output file for the
private email step.

## Workflow changes

- .github/workflows/pii-text-scan.yml (new): triggers issues
  (opened,edited), issue_comment (created,edited),
  pull_request_target (opened,edited), pull_request_review
  (submitted,edited), pull_request_review_comment (created,edited).
  permissions contents:read, issues:write, pull-requests:write.
  concurrency group per kind+id. Checkout pinned to default branch
  (trusted script; PR code never executed). Kind/id/pr via env: from
  event context (numeric). GH_TOKEN + JEV_API_KEY on scan step only;
  JEV_PII_ENFORCE unset (comment-only) until eval promotes.
  timeout-minutes 10.
- secrets-scan.yml: new jev-pii-diff job, PRs only, report mode.
  Trusted-script boundary (M5/M7/H1): actions/checkout `path:` must
  be a RELATIVE path under $GITHUB_WORKSPACE (verified against
  actions/checkout action.yml/input-helper: absolute paths outside
  the workspace throw). Two sibling checkouts: step 1
  `path: .tools`, `ref: <base.sha>`, persist-credentials: false;
  step 2 `path: .pr`, `ref: <head.sha>`, fetch-depth: 0,
  persist-credentials: false. Checkout clean is scoped to its own
  path, so step 2 cannot delete sibling .tools. Diff source is
  explicit: `git -C .pr diff <base>...<head>` piped on stdin to
  `python3 .tools/scripts/jev-pii-scan.py diff` (executed script is
  always the base-sha one). JEV_API_KEY on the run step only.
  timeout-minutes 15. Workflow-text test asserts: path .tools and
  .pr, both ref bindings (base.sha/head.sha), persist-credentials:
  false x2, fetch-depth: 0, python3 .tools invocation, git -C .pr
  diff command.
- pii-scan.yml: new step after name scan (continue-on-error, id jev):
  jev-pii-scan.py history > jev-findings.jsonl; email step gains the
  file as extra input when present; failed jev step fails run at end
  (same pattern as names step).

## Pre-push hook (Phase 3)

scripts/hooks/pre-push (sh, executable): run check-no-pii.py, then
diff vs upstream (fallback: origin/main...HEAD; neither -> HEAD diff)
into jev-pii-scan.py diff --mode block. STRONG blocks always;
weak-confident blocks only with JEV_PII_ENFORCE=1 in env (M3).
Install (L2): hookdir=$(git rev-parse --git-common-dir)/hooks;
ln -s "$PWD/scripts/hooks/pre-push" "$hookdir/pre-push" (works in
linked worktrees). Header comment documents this.

## Tests (modules/tests/test_jev_pii_scan.py, discovered by test.yml)

Primary RED control (M4):
tests.test_jev_pii_scan.JevPiiScanTest.test_strong_hit_blocks_diff_without_key
Command: .venv/bin/python -m unittest discover -s modules/tests
-p test_jev_pii_scan.py
FakeJev urlopen stub (test_issue_205 pattern), no network:
- candidates: strong email flagged; suffix/balance flagged; bare
  parenthesised ports NOT candidates; synthetic allowlist excluded;
  16-digit Luhn card is STRONG-only and absent from JEV state (M3);
  JEV state contains context words and no strong canary (M2);
  one flagged-candidate assertion per listed WEAK type (SG phone,
  NRIC shape, tailnet hostname, CAPS name-shape) (L1).
- snippet window: WEAK candidate at offset ~500 of a >300-char line
  is fully present in JEV state in RAW modes (history/github) (M8);
  diff-mode state contains "<type:len>" placeholder (len digit
  intact) and NO verbatim candidate canary — including a SECOND
  weak canary (CAPS name + tailnet hostname on one line, neither
  verbatim in any diff-mode JEV state) (M9/H2); a >300-char WEAK
  span in diff mode appears only as "<type:full_len>", no raw
  prefix (M1).
- record names: history records parse through
  pii-scan-alert.adjudicate() with exploding urlopen -> still
  reported, zero second JEV calls (H1).
- JEV verdicts: confident-real reported, false_positive suppressed,
  uncertain/error fail-open; JEV-error + STRONG still emitted/
  blocked per mode (history/github/diff).
- diff: report exit 0 with confident-real; block exit 1 on
  confident-real (enforce) and on STRONG without key; overflow
  blocks in block mode.
- github: mocked gh per kind (endpoint table), title+body scanned,
  no-token no-write, enforce replaces all occurrences, re-GET
  changed title or body aborts PATCH, title-span enforce patches
  title (M1), comment deduped by marker.
- workflow wiring: secrets-scan jev job executes .tools base-sha
  script with JEV_API_KEY only on run step (M5, text assertions).
- history on temp git repo: per-candidate Raw/line attribution,
  package-lock + allowlist exclusions honoured, records parse
  through pii-scan-alert.collect().
- hygiene: stdout and text-mode records contain no raw canary value.
- hook: sh -n passes, executable bit, install path uses common dir.

## Exclusions

No branch-ruleset/settings changes (follow-up). No auto-edit of commit
messages. No OCR/binary scanning. No new dependencies. No CI blocking
on JEV verdicts (report-mode; enforcement behind JEV_PII_ENFORCE).
jev-drift artifact/issue publication unchanged (separate risk).

## Risks

Vendor send of weak unpublished candidates (pre-push, masked) —
assumption in QUESTIONS. JEV latency on Sunday full-history — chunk
cap + continue-on-error keeps email path intact; overflow is loud,
never silent. Span redaction replaces exact local spans only.
