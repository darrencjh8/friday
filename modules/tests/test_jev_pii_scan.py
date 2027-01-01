#!/usr/bin/env python3
"""Controls for scripts/jev-pii-scan.py (#475): JEV semantic PII detection.

No flagged literal is written whole in this file: canary values are built
by concatenation so check-no-pii stays green on the test itself. JEV is
faked at urllib.request.urlopen (test_issue_205 pattern); gh is faked at
the module's _gh seam. No network.

Run: python3 -m unittest discover -s modules/tests -p test_jev_pii_scan.py
"""
import hashlib
import importlib.util
import io
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
SCRIPT = os.path.join(ROOT, "scripts", "jev-pii-scan.py")

GMAIL = "canary.user99" + "@" + "gmail.com"
LONGNUM = "9" * 16
LANIP = "192.168." + "77.9"
SGPHONE = "+65 " + "8123 4567"
NRIC = "S" + "1234567" + "A"
CAPSNAME = "CANARY" + " PERSON"
PERSONNAME = "Orla Vance"  # made-up person-shaped name
THREETOKEN = "Three " + "Token Name"
TAILNET = "canaryhost" + ".tailnet.ts.net"
SUFFIX_LINE = "payment from account ending 4242 balance SGD 1,234.56 jevreal"


def load_scan():
    if not os.path.isfile(SCRIPT):
        raise AssertionError("scripts/jev-pii-scan.py missing (RED)")
    spec = importlib.util.spec_from_file_location("jev_pii_scan", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


scan = None


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakeJev:
    """Marker-driven: jevreal -> real, jevfp -> false_positive, else uncertain."""

    calls = []
    error = None

    def __call__(self, request, timeout=None):
        payload = json.loads(request.data)
        FakeJev.calls.append(payload)
        if FakeJev.error is not None:
            raise FakeJev.error
        state = payload.get("state", "")
        if "jevfplow" in state:
            choice, conf, probs = "false_positive", 0.49, {"false_positive": 0.49, "real_pii": 0.15, "uncertain": 0.36}
        elif "jevreal" in state:
            choice, conf, probs = "real_pii", 0.97, {"real_pii": 0.97, "false_positive": 0.02, "uncertain": 0.01}
        elif "jevfp" in state:
            choice, conf, probs = "false_positive", 0.97, {"false_positive": 0.97, "real_pii": 0.02, "uncertain": 0.01}
        else:
            choice, conf, probs = "uncertain", 0.5, {"real_pii": 0.34, "false_positive": 0.33, "uncertain": 0.33}
        body = {"answers": {"verdict": {"choice": choice, "confidence": conf, "probabilities": probs}}}
        return FakeResponse(json.dumps(body).encode())


def setUpModule():
    global scan
    try:
        scan = load_scan()
    except AssertionError:
        scan = None  # RED at base: every test fails by name in setUp


class JevPiiScanTest(unittest.TestCase):
    def setUp(self):
        if scan is None:
            raise AssertionError("scripts/jev-pii-scan.py missing (RED)")
        FakeJev.calls = []
        FakeJev.error = None
        self._real_urlopen = urllib.request.urlopen
        urllib.request.urlopen = FakeJev()
        self.addCleanup(lambda: setattr(urllib.request, "urlopen", self._real_urlopen))

    # ---- candidate extraction -------------------------------------------
    def test_strong_email_flagged(self):
        line = f"mail {GMAIL} now"
        strong, _ = scan.candidates_for_line(line)
        self.assertTrue(strong, "personal email must be STRONG")
        self.assertIn(GMAIL, [line[s:e] for s, e, _ in strong])

    def test_weak_suffix_and_balance_flagged(self):
        _, weak = scan.candidates_for_line(SUFFIX_LINE)
        types = {w[2] for w in weak}
        self.assertIn("account-suffix", types)
        self.assertIn("balance-amount", types)

    def test_bare_parenthesised_port_not_candidate(self):
        strong, weak = scan.candidates_for_line("health-checks service-a (8642) and service-b (9100)")
        self.assertEqual(strong, [])
        self.assertEqual([w for w in weak if w[2] == "account-suffix"], [])

    def test_each_weak_type_flagged(self):
        cases = {
            "sg-phone": f"call {SGPHONE}",
            "nric-shape": f"holder {NRIC}",
            # tailnet-host is STRONG now (covered by test_tailnet_host_is_strong)
            "caps-name": f"payee {CAPSNAME} paid",
            "card-luhn": "card 4111 1111 1111 1111",  # grouped: not STRONG contiguous
        }
        for typ, line in cases.items():
            with self.subTest(type=typ):
                _, weak = scan.candidates_for_line(line)
                self.assertIn(typ, {w[2] for w in weak})

    def test_synthetic_allowlisted_values_excluded(self):
        line = "test card 4111111111111111 fixture"
        strong, weak = scan.candidates_for_line(line)
        texts = [line[s:e] for s, e, _ in strong] + [line[s:e] for s, e, _ in weak]
        self.assertNotIn("4111111111111111", texts)

    def test_strong_precedence_over_weak_card(self):
        strong, weak = scan.candidates_for_line(f"card {LONGNUM} charged")
        self.assertTrue(strong)
        self.assertEqual([w for w in weak if w[2] == "card-luhn"], [])

    # ---- JEV verdict handling -------------------------------------------
    def test_confident_real_weak_reported(self):
        records, _overflow, _counts = scan.scan_items(
            [("f.txt", "t.md", 3, SUFFIX_LINE, None)], mode="raw", key="k")
        self.assertTrue(any(r["tier"] == "weak" and r["verdict"] == "real_pii" for r in records))

    def test_false_positive_weak_suppressed(self):
        line = SUFFIX_LINE.replace("jevreal", "jevfp")
        records, _o, counts = scan.scan_items([("f.txt", "t.md", 3, line, None)], mode="raw", key="k")
        self.assertEqual([r for r in records if r["tier"] == "weak"], [])
        self.assertGreaterEqual(counts.get("jev_false_positive", 0), 1)

    def test_jev_error_still_emits_strong(self):
        FakeJev.error = RuntimeError("boom")
        records, _o, _c = scan.scan_items(
            [("f.txt", "t.md", 1, f"mail {GMAIL}", None)], mode="raw", key="k")
        self.assertTrue(any(r["tier"] == "strong" for r in records))

    def test_no_strong_span_in_jev_state(self):
        scan.scan_items([("f.txt", "t.md", 1, f"mail {GMAIL} account ending 4242 jevreal", None)],
                        mode="raw", key="k")
        states = [c.get("state", "") for c in FakeJev.calls]
        self.assertTrue(states)
        for st in states:
            self.assertNotIn(GMAIL, st)
            self.assertIn("strong-redacted", st)

    def test_late_line_candidate_in_raw_snippet(self):
        line = ("x " * 260) + "account ending 4242 jevreal"
        scan.scan_items([("f", "t.md", 1, line, None)], mode="raw", key="k")
        states = [c.get("state", "") for c in FakeJev.calls]
        self.assertTrue(any("4242" in st for st in states), states)

    def test_diff_mode_masks_all_weak_canaries(self):
        line = f"payee {CAPSNAME} via {TAILNET} account ending 4242 jevreal"
        scan.scan_items([("f", "t.md", 1, line, None)], mode="diff", key="k")
        states = [c.get("state", "") for c in FakeJev.calls]
        self.assertTrue(states)
        for st in states:
            self.assertNotIn(CAPSNAME, st)
            self.assertNotIn(TAILNET, st)
            self.assertNotIn("4242", st)

    def test_diff_mode_long_span_placeholder_only(self):
        line = "account ending " + ("7" * 350) + " jevreal balance SGD 10.00"
        scan.scan_items([("f", "t.md", 1, line, None)], mode="diff", key="k")
        states = [c.get("state", "") for c in FakeJev.calls]
        for st in states:
            self.assertNotIn("7" * 20, st)

    def test_raw_mode_long_line_keeps_span(self):
        line = ("y " * 200) + "account ending 4242 jevreal"
        scan.scan_items([("f", "t.md", 1, line, None)], mode="raw", key="k")
        self.assertTrue(any("4242" in c.get("state", "") for c in FakeJev.calls))

    def test_crossing_spans_fully_masked_in_diff_snippet(self):
        line = "AAAA BBBB CCCC DDDD EEEE"
        weak = [(0, 14, "caps-name"), (5, 19, "tailnet-host")]
        snippet = scan.build_snippet(line, (0, 14, "caps-name"), [], weak, mode="diff")
        self.assertNotIn("AAAA BBBB", snippet)
        self.assertNotIn("BBBB CCCC", snippet)
        self.assertNotIn("CCCC DDDD", snippet)

    def test_mid_length_span_preserved_raw_and_placeholder_diff(self):
        span_text = "Q" * 250
        line = ("z " * 250) + span_text + " tail"
        own = (500, 750, "caps-name")
        raw = scan.build_snippet(line, own, [], [own], mode="raw")
        self.assertIn(span_text, raw)
        diff = scan.build_snippet(line, own, [], [own], mode="diff")
        self.assertIn("<caps-name:250>", diff)
        self.assertNotIn("QQQQ", diff)

    # ---- diff mode --------------------------------------------------------
    def _diff(self, added_line):
        return ("diff --git a/a.txt b/a.txt\n--- a/a.txt\n+++ b/a.txt\n"
                "@@ -0,0 +1 @@\n+" + added_line + "\n")

    def test_strong_hit_blocks_diff_without_key(self):
        code, _records, _counts = scan.scan_diff(
            self._diff(f"mail {GMAIL}"), mode="block", enforce=True, key="")
        self.assertEqual(code, 1)

    def test_strong_hit_report_mode_exit_zero(self):
        code, _r, _c = scan.scan_diff(self._diff(f"mail {GMAIL}"), mode="report", enforce=True, key="")
        self.assertEqual(code, 0)

    def test_weak_real_blocks_only_when_enforced(self):
        diff = self._diff(SUFFIX_LINE)
        code_off, _r, _c = scan.scan_diff(diff, mode="block", enforce=False, key="k")
        code_on, _r, _c = scan.scan_diff(diff, mode="block", enforce=True, key="k")
        self.assertEqual(code_off, 0)
        self.assertEqual(code_on, 1)

    def test_diff_overflow_blocks_in_block_mode(self):
        diff = self._diff(SUFFIX_LINE)
        code, _r, counts = scan.scan_diff(diff, mode="block", enforce=True, key="k", max_weak=0)
        self.assertEqual(code, 1)
        self.assertGreaterEqual(counts.get("jev_overflow", 0), 1)

    # ---- person-name gate (#494) ---------------------------------------
    def test_person_name_candidate_generated(self):
        line = f"new loan account ({PERSONNAME}) inflated"
        _, weak = scan.candidates_for_line(line)
        spans = [line[s:e] for s, e, t in weak if t == "person-name"]
        self.assertEqual(spans, [PERSONNAME])

    def test_person_name_maximal_allowlist_drop(self):
        original = scan.synthetic_values
        scan.synthetic_values = lambda: {THREETOKEN}
        self.addCleanup(setattr, scan, "synthetic_values", original)
        _, weak = scan.candidates_for_line(f"payee {THREETOKEN} paid")
        self.assertEqual([w for w in weak if w[2] == "person-name"], [])

    def test_person_name_blocks_on_lowconf_and_uncertain(self):
        for line in (f"new loan account ({PERSONNAME}) inflated jevfplow",
                     f"new loan account ({PERSONNAME}) inflated"):
            code, _r, _c = scan.scan_diff(self._diff(line), mode="block", enforce=True, key="k")
            self.assertEqual(code, 1, line)

    def test_person_name_confident_fp_and_error_pass(self):
        code, _r, _c = scan.scan_diff(
            self._diff(f"new loan account ({PERSONNAME}) inflated jevfp"),
            mode="block", enforce=True, key="k")
        self.assertEqual(code, 0)
        FakeJev.error = RuntimeError("boom")
        code, _r, _c = scan.scan_diff(
            self._diff(f"new loan account ({PERSONNAME}) inflated jevfplow"),
            mode="block", enforce=True, key="k")
        self.assertEqual(code, 0)

    def test_person_name_raw_mode_not_inverted(self):
        line = f"new loan account ({PERSONNAME}) inflated jevfplow"
        records, _o, _c = scan.scan_items([("f.txt", "t.md", 3, line, None)], mode="raw", key="k")
        self.assertEqual([r for r in records if r["type"] == "person-name"], [])
        line = f"new loan account ({PERSONNAME}) inflated jevreal"
        records, _o, _c = scan.scan_items([("f.txt", "t.md", 3, line, None)], mode="raw", key="k")
        self.assertTrue(any(r["tier"] == "weak" and r["type"] == "person-name" for r in records))

    def test_person_name_no_key_passes(self):
        code, _r, counts = scan.scan_diff(
            self._diff(f"new loan account ({PERSONNAME}) inflated"),
            mode="block", enforce=True, key="")
        self.assertEqual(code, 0)
        self.assertEqual(counts.get("jev_overflow", 0), 0)

    def test_person_name_report_mode_exit_zero(self):
        code, _r, _c = scan.scan_diff(
            self._diff(f"new loan account ({PERSONNAME}) inflated jevfplow"),
            mode="report", enforce=True, key="k")
        self.assertEqual(code, 0)

    def test_person_name_allowlist_file_excluded(self):
        diff = ("diff --git a/scripts/pii-scan-allowlist.json b/scripts/pii-scan-allowlist.json\n"
                "--- a/scripts/pii-scan-allowlist.json\n"
                "+++ b/scripts/pii-scan-allowlist.json\n"
                f"@@ -0,0 +1 @@\n+\"value\": \"{PERSONNAME}\" jevfplow\n")
        code, _r, _c = scan.scan_diff(diff, mode="block", enforce=True, key="k")
        self.assertEqual(code, 0)

    def test_strong_allowlist_file_excluded_in_diff(self):
        # The registry quotes exact false-positive values, strong-shaped
        # included; in diff mode it declares values, never introduces them.
        diff = ("diff --git a/scripts/pii-scan-allowlist.json b/scripts/pii-scan-allowlist.json\n"
                "--- a/scripts/pii-scan-allowlist.json\n"
                "+++ b/scripts/pii-scan-allowlist.json\n"
                f"@@ -0,0 +1 @@\n+\"value\": \"{GMAIL}\"\n")
        code, _r, _c = scan.scan_diff(diff, mode="block", enforce=True, key="k")
        self.assertEqual(code, 0)
        # The same strong value in a normal file still blocks.
        code, _r, _c = scan.scan_diff(self._diff(f"mail {GMAIL}"), mode="block", enforce=True, key="k")
        self.assertEqual(code, 1)

    def test_wiring_block_mode_enforced(self):
        workflow = open(os.path.join(ROOT, ".github/workflows/secrets-scan.yml"),
                        encoding="utf-8").read()
        segment = workflow.split("jev-pii-diff:", 1)[1].split("\n    # Report mode", 1)[0]
        self.assertIn("--mode block", segment)
        self.assertRegex(segment, r'JEV_PII_ENFORCE:\s*"?1"?')
        hook = open(os.path.join(ROOT, "scripts/hooks/pre-push"), encoding="utf-8").read()
        self.assertIn('JEV_PII_ENFORCE="${JEV_PII_ENFORCE:-1}"', hook)

    # ---- github mode ------------------------------------------------------
    def _fake_gh(self, title, body, comments=None):
        calls = []

        def fake(args, payload=None):
            calls.append((args, payload))
            joined = " ".join(args)
            if "PATCH" in args:
                return "{}"
            if args and args[-1] == "-X":
                return "{}"
            if "/comments" in joined and "POST" not in args:
                return json.dumps(comments or [])
            if "POST" in args:
                return "{}"
            return json.dumps({"title": title, "body": body})

        return fake, calls

    def test_github_comment_only_by_default(self):
        fake, calls = self._fake_gh("hello", f"reach {GMAIL}")
        scan._gh = fake
        result = scan.run_github(kind="issue", oid=7, pr=None, key="k", enforce=False, token=True)
        self.assertEqual(result["action"], "comment")
        joined = " ".join(" ".join(c[0]) for c in calls)
        self.assertNotIn("PATCH", joined)
        payloads = json.dumps([c[1] for c in calls])
        self.assertNotIn(GMAIL, payloads)

    def test_github_no_token_no_writes(self):
        fake, calls = self._fake_gh("hello", f"reach {GMAIL}")
        scan._gh = fake
        result = scan.run_github(kind="issue", oid=7, pr=None, key="k", enforce=True, token=False)
        self.assertEqual(result["action"], "report-only")
        self.assertFalse(any("PATCH" in c[0] or "POST" in c[0] for c in calls))

    def test_github_enforce_redacts_all_occurrences(self):
        body = f"mail {GMAIL} or {GMAIL} again"
        fake, calls = self._fake_gh("plain title", body)
        scan._gh = fake
        result = scan.run_github(kind="issue", oid=7, pr=None, key="k", enforce=True, token=True)
        self.assertEqual(result["action"], "patch")
        patch_payloads = [c[1] for c in calls if "PATCH" in c[0]]
        self.assertTrue(patch_payloads)
        self.assertNotIn(GMAIL, json.dumps(patch_payloads))
        self.assertIn("redacted", json.dumps(patch_payloads))

    def test_github_enforce_patches_title(self):
        title = f"leak {GMAIL} here"
        fake, calls = self._fake_gh(title, "clean body")
        scan._gh = fake
        result = scan.run_github(kind="issue", oid=7, pr=None, key="k", enforce=True, token=True)
        self.assertEqual(result["action"], "patch")
        patch_payloads = [c[1] for c in calls if "PATCH" in c[0]]
        self.assertNotIn(GMAIL, json.dumps(patch_payloads))

    def test_github_changed_since_scan_aborts_patch(self):
        state = {"n": 0}
        body = f"mail {GMAIL}"

        def fake(args, payload=None):
            if "PATCH" in args:
                raise AssertionError("must not PATCH after body changed")
            if "POST" in args:
                return "{}"
            if "/comments" in " ".join(args):
                return "[]"
            state["n"] += 1
            text = body if state["n"] <= 1 else body + " edited"
            return json.dumps({"title": "t", "body": text})

        scan._gh = fake
        result = scan.run_github(kind="issue", oid=7, pr=None, key="k", enforce=True, token=True)
        self.assertEqual(result["action"], "comment")

    def test_github_comment_deduped_by_marker(self):
        # First run posts the bot warning; a rescan with that exact bot
        # comment already present must not repost.
        fake1, calls1 = self._fake_gh("t", f"mail {GMAIL}")
        scan._gh = fake1
        first = scan.run_github(kind="issue", oid=7, pr=None, key="k", enforce=False, token=True)
        self.assertEqual(first["action"], "comment")
        posted = [c[1]["body"] for c in calls1 if "POST" in c[0]][0]
        fake2, calls2 = self._fake_gh(
            "t", f"mail {GMAIL}",
            comments=[{"body": posted, "user": {"login": "github-actions[bot]"}, "id": 55}])
        scan._gh = fake2
        result = scan.run_github(kind="issue", oid=7, pr=None, key="k", enforce=False, token=True)
        self.assertEqual(result["action"], "none")
        self.assertFalse(any("POST" in c[0] for c in calls2))

    def test_github_marker_from_other_author_does_not_suppress(self):
        fake, calls = self._fake_gh(
            "t", f"mail {GMAIL}",
            comments=[{"body": "<!-- jev-pii-scan --> fp=deadbeef",
                       "user": {"login": "someone-else"}, "id": 56}])
        scan._gh = fake
        result = scan.run_github(kind="issue", oid=7, pr=None, key="k", enforce=False, token=True)
        self.assertEqual(result["action"], "comment")
        self.assertTrue(any("POST" in c[0] for c in calls))

    def test_github_clean_scan_deletes_stale_bot_marker(self):
        fake1, calls1 = self._fake_gh("t", f"mail {GMAIL}")
        scan._gh = fake1
        scan.run_github(kind="issue", oid=7, pr=None, key="k", enforce=False, token=True)
        posted = [c[1]["body"] for c in calls1 if "POST" in c[0]][0]
        fake2, calls2 = self._fake_gh(
            "t", "now clean",
            comments=[{"body": posted, "user": {"login": "github-actions[bot]"}, "id": 57}])
        scan._gh = fake2
        result = scan.run_github(kind="issue", oid=7, pr=None, key="k", enforce=False, token=True)
        self.assertEqual(result["action"], "none")
        self.assertTrue(any("DELETE" in c[0] for c in calls2))

    def test_github_enforce_comment_kind_body_only_patch(self):
        def fake(args, payload=None):
            if "PATCH" in args:
                fake.patch = payload
                return "{}"
            if "POST" in args:
                return "{}"
            if "comments?" in " ".join(args):
                return "[]"
            return json.dumps({"body": f"mail {GMAIL}",
                               "issue_url": "https://api.github.com/repos/x/y/issues/7"})

        fake.patch = None
        scan._gh = fake
        result = scan.run_github(kind="issue-comment", oid=99, pr=None, key="k", enforce=True, token=True)
        self.assertEqual(result["action"], "patch")
        self.assertEqual(set(fake.patch.keys()), {"body"})
        self.assertNotIn(GMAIL, json.dumps(fake.patch))

    def test_history_main_stdout_feeds_alert_collect(self):
        import contextlib as _ctx
        spec = importlib.util.spec_from_file_location(
            "pii_scan_alert", os.path.join(ROOT, "scripts", "pii-scan-alert.py"))
        alert = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(alert)
        saved = os.environ.pop("JEV_API_KEY", None)
        os.environ["FULL_HISTORY"] = "false"
        out = io.StringIO()
        try:
            with _ctx.redirect_stdout(out):
                scan.main(["history"])
        finally:
            os.environ["FULL_HISTORY"] = "false"
            if saved is not None:
                os.environ["JEV_API_KEY"] = saved
        lines = [ln for ln in out.getvalue().splitlines() if ln.strip()]
        for ln in lines:
            self.assertTrue(ln.startswith("{"), ln[:80])
        found = alert.collect(lines, None, set())  # must not raise
        self.assertIsInstance(found, dict)

    # ---- history mode -----------------------------------------------------
    def test_history_records_feed_alert_collect(self):
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run(["git", "init", "-q"], cwd=tmp, check=True)
            subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=tmp, check=True)
            subprocess.run(["git", "config", "user.name", "t"], cwd=tmp, check=True)
            with open(os.path.join(tmp, "a.txt"), "w") as fh:
                fh.write(f"mail {GMAIL}\n{SUFFIX_LINE}\n")
            subprocess.run(["git", "add", "-A"], cwd=tmp, check=True)
            subprocess.run(["git", "commit", "-qm", "init"], cwd=tmp, check=True)
            records, _overflow, _counts = scan.history_records(key="k", full=True, cwd=tmp)
        names = {r["ExtraData"]["name"] for r in records}
        self.assertIn("PII strong (check-no-pii)", names)
        self.assertIn("PII semantic (JEV)", names)
        # Through pii-scan-alert.collect/adjudicate: pinned names are
        # never adjudicable, so no second JEV call and still reported.
        spec = importlib.util.spec_from_file_location(
            "pii_scan_alert", os.path.join(ROOT, "scripts", "pii-scan-alert.py"))
        alert = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(alert)
        lines = [json.dumps(r) for r in records]
        found = alert.collect(lines, None, set())
        self.assertTrue(found)

        def exploding(*a, **kw):
            raise AssertionError("adjudicate must not call JEV for pinned names")

        real = urllib.request.urlopen
        urllib.request.urlopen = exploding
        try:
            reported, suppressed = alert.adjudicate(found, "k")
        finally:
            urllib.request.urlopen = real
        self.assertEqual(suppressed, 0)
        self.assertEqual(reported, found)

    # ---- workflow + hook wiring ------------------------------------------
    def test_secrets_scan_jev_job_wiring(self):
        text = open(os.path.join(ROOT, ".github/workflows/secrets-scan.yml")).read()
        job = text.split("jev-pii-diff:", 1)[1] if "jev-pii-diff:" in text else ""
        self.assertIn("path: .tools", job)
        self.assertIn("path: .pr", job)
        self.assertIn("github.event.pull_request.base.sha", job)
        self.assertIn("github.event.pull_request.head.sha", job)
        self.assertGreaterEqual(job.count("persist-credentials: false"), 2)
        self.assertIn("fetch-depth: 0", job)
        self.assertIn("python3 .tools/scripts/jev-pii-scan.py diff", job)
        self.assertIn("git -C .pr -c core.quotepath=off diff", job)
        self.assertIn("set -o pipefail", job)
        self.assertIn("quotepath=off", job)
        # Per-commit scan: a value introduced and removed inside the PR must
        # block even though the net diff (and tip tree) never shows it.
        self.assertIn("rev-list", job)
        self.assertIn("git -C .pr -c core.quotepath=off show", job)

    def test_text_scan_workflow_wiring(self):
        path = os.path.join(ROOT, ".github/workflows/pii-text-scan.yml")
        self.assertTrue(os.path.isfile(path))
        text = open(path).read()
        # GitHub refuses pull_request_target in public repositories, so a run
        # on that event dies at startup and the PR text is never scanned.
        self.assertNotIn("pull_request_target:", text)
        self.assertIn("    pull_request:\n        types: [opened, edited]", text)
        self.assertIn("pull_request) KIND=pr;", text)
        # Secrets and a write token exist only for same-repository PRs.
        self.assertIn("head.repo.full_name == github.repository", text)
        self.assertIn("ref: ${{ github.event.repository.default_branch }}", text)
        self.assertIn("jev-pii-scan.py github", text)
        self.assertIn("concurrency:", text)

    def test_pii_scan_jev_step_has_key(self):
        text = open(os.path.join(ROOT, ".github/workflows/pii-scan.yml")).read()
        seg = text.split("Scan for semantic PII", 1)[1].split("- name:", 1)[0]
        self.assertIn("JEV_API_KEY: ${{ secrets.JEV_API_KEY }}", seg)

    def test_hook_wiring(self):
        path = os.path.join(ROOT, "scripts/hooks/pre-push")
        self.assertTrue(os.path.isfile(path))
        self.assertTrue(os.access(path, os.X_OK))
        text = open(path).read()
        self.assertIn("git-common-dir", text)
        self.assertIn("check-no-pii.py", text)
        self.assertIn("jev-pii-scan.py diff", text)
        self.assertIn("mktemp", text)
        self.assertIn("quotepath=off", text)
        subprocess.run(["sh", "-n", path], check=True)

    def test_malformed_jev_verdict_is_fail_open(self):
        def bad(request, timeout=None):
            body = {"answers": {"verdict": {"choice": "real_pii", "confidence": "high",
                                            "probabilities": ["x"]}}}
            return FakeResponse(json.dumps(body).encode())

        urllib.request.urlopen = bad
        try:
            records, _o, _c = scan.scan_items(
                [("f", "t.md", 1, f"mail {GMAIL} account ending 4242", None)], mode="raw", key="k")
        finally:
            urllib.request.urlopen = FakeJev()
        self.assertTrue(any(r["tier"] == "strong" for r in records))
        self.assertEqual([r for r in records if r["tier"] == "weak"], [])

    def test_diff_context_line_numbers(self):
        diff = ("diff --git a/a.txt b/a.txt\n--- a/a.txt\n+++ b/a.txt\n"
                "@@ -0,0 +1,5 @@\n ctx one\n ctx two\n+" + f"mail {GMAIL}\n"
                " ctx three\n+" + f"mail {GMAIL}\n")
        _code, records, _c = scan.scan_diff(diff, mode="report", enforce=False, key="")
        lines = [r["line"] for r in records if r["tier"] == "strong"]
        self.assertEqual(lines, [3, 5])

    def test_diff_plusplus_content_line_scanned(self):
        diff = ("diff --git a/a.txt b/a.txt\n--- a/a.txt\n+++ b/a.txt\n"
                "@@ -0,0 +1,2 @@\n+++ account ending 4242 jevreal\n+" + f"mail {GMAIL}\n")
        _code, records, _c = scan.scan_diff(diff, mode="report", enforce=False, key="k")
        lines = sorted(r["line"] for r in records)
        self.assertEqual(lines, [1, 2])  # suffix weak on 1, strong on 2

    def test_github_pagination_finds_marker_page2(self):
        calls = []

        def fake(args, payload=None):
            calls.append((args, payload))
            joined = " ".join(args)
            if "DELETE" in args:
                return "{}"
            if "POST" in args:
                return "{}"
            if "page=2" in joined:
                return json.dumps([{"body": "<!-- jev-pii-scan --> fp=abc",
                                     "user": {"login": "github-actions[bot]"}, "id": 57}])
            if "comments?" in joined:
                return json.dumps([{"body": "filler", "id": i} for i in range(100)])
            return json.dumps({"title": "t", "body": "now clean"})

        scan._gh = fake
        result = scan.run_github(kind="issue", oid=7, pr=None, key="k", enforce=False, token=True)
        self.assertEqual(result["action"], "none")
        self.assertTrue(any("DELETE" in c[0] for c in calls))

    def test_quoted_path_diff_scanned(self):
        diff = ('diff --git a/x b/x\n--- a/x\n+++ "b/caf\\303\\251.txt"\n'
                "@@ -0,0 +1 @@\n+" + f"mail {GMAIL}\n")
        _code, records, _c = scan.scan_diff(diff, mode="report", enforce=False, key="")
        self.assertTrue(any(r["tier"] == "strong" for r in records))

    def test_long_line_candidate_found(self):
        line = ("x " * 10005) + f"mail {GMAIL}"
        records, _o, _c = scan.scan_items([(None, "t.md", 1, line, None)], mode="raw", key="")
        self.assertTrue(any(r["tier"] == "strong" for r in records))

    def test_diff_mode_flag_without_value_is_usage_error(self):
        self.assertEqual(scan.main(["diff", "--mode"]), 2)

    def test_uppercase_tailnet_detected_and_masked(self):
        upper = TAILNET.upper()
        strong, weak = scan.candidates_for_line(f"ssh {upper}")
        self.assertIn(upper, [f"ssh {upper}"[s:e] for s, e, _ in strong])
        self.assertNotIn("tailnet-host", {w[2] for w in weak})
        line = f"ssh {upper} account ending 4242 jevreal"
        scan.scan_items([("f", "t.md", 1, line, None)], mode="diff", key="k")
        states = [c.get("state", "") for c in FakeJev.calls]
        for st in states:
            self.assertNotIn(upper, st)

    def test_diff_invalid_mode_value_usage_error(self):
        self.assertEqual(scan.main(["diff", "--mode", "blok"]), 2)
        self.assertEqual(scan.main(["diff", "--mode", "BLOCK"]), 2)

    def test_mask_plain_at_and_caps_canaries_absent(self):
        line = ("contact colleague@acme-corp.example holder_JOHN_SMITH "
                "ref ABC_DEF456 DBS account ending 4242 jevreal")
        scan.scan_items([("f", "t.md", 1, line, None)], mode="diff", key="k")
        states = [c.get("state", "") for c in FakeJev.calls]
        self.assertTrue(states)
        for st in states:
            self.assertNotIn("colleague@acme-corp.example", st)
            self.assertNotIn("JOHN_SMITH", st)
            self.assertNotIn("ABC_DEF456", st)
            self.assertNotIn("4242", st)
        self.assertTrue(any("DBS" in st for st in states), states)

    def _run_with_probs(self, probs, choice="real_pii", conf=0.97):
        def fake(request, timeout=None):
            body = {"answers": {"verdict": {"choice": choice, "confidence": conf, "probabilities": probs}}}
            return FakeResponse(json.dumps(body).encode())

        real = urllib.request.urlopen
        urllib.request.urlopen = fake
        try:
            return scan.scan_items([("f", "t.md", 3, SUFFIX_LINE, None)], mode="raw", key="k")
        finally:
            urllib.request.urlopen = real

    def test_choice_relative_margin_rejects_inconsistent_verdict(self):
        records, _o, _c = self._run_with_probs(
            {"real_pii": 0.05, "false_positive": 0.9, "uncertain": 0.05})
        self.assertEqual([r for r in records if r["tier"] == "weak"], [])
        records, _o, _c = self._run_with_probs({"false_positive": 0.9})
        self.assertEqual([r for r in records if r["tier"] == "weak"], [])
        records, _o, _c = self._run_with_probs({"real_pii": 0.9})
        self.assertTrue(any(r["tier"] == "weak" for r in records))

    def test_tailnet_host_is_strong(self):
        line = f"ssh {TAILNET}"
        strong, _weak = scan.candidates_for_line(line)
        self.assertIn(TAILNET, [line[s:e] for s, e, _ in strong])

    def test_history_dedupe_by_value_verdict_propagates(self):
        # Same weak value in different line contexts: judged once, and a
        # real verdict reaches every location (history mode only).
        items = [("c1", "a.md", 1, "payment account ending 4242 jevreal one", None),
                 ("c2", "b.md", 2, "other account ending 4242 jevreal two", None)]
        records, _o, _c = scan.scan_items(items, mode="raw", key="k", join_literals=True)
        suffix_calls = [c for c in FakeJev.calls if "4242" in c.get("state", "")]
        self.assertEqual(len(suffix_calls), 1, FakeJev.calls)
        locations = {(r["commit"], r["file"]) for r in records
                     if r["tier"] == "weak" and r["type"] == "account-suffix"}
        self.assertEqual(locations, {("c1", "a.md"), ("c2", "b.md")}, records)

    def test_history_records_exclude_self_exempt_files(self):
        # The tip checker exempts its own detector-test files; history mode
        # must too, or every intentional test literal re-reports forever.
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run(["git", "init", "-q"], cwd=tmp, check=True)
            subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=tmp, check=True)
            subprocess.run(["git", "config", "user.name", "t"], cwd=tmp, check=True)
            os.makedirs(os.path.join(tmp, "scripts"))
            with open(os.path.join(tmp, "scripts", "test-check-no-pii.py"), "w") as fh:
                fh.write(f"mail {GMAIL}\n")
            with open(os.path.join(tmp, "a.txt"), "w") as fh:
                fh.write(f"mail {GMAIL}\n")
            subprocess.run(["git", "add", "-A"], cwd=tmp, check=True)
            subprocess.run(["git", "commit", "-qm", "init"], cwd=tmp, check=True)
            records, _o, _c = scan.history_records(key="", full=True, cwd=tmp)
        files = {r["SourceMetadata"]["Data"]["Git"].get("file") for r in records if r["Raw"] == GMAIL}
        self.assertEqual(files, {"a.txt"}, records)

    def test_history_message_diff_git_line_scanned(self):
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run(["git", "init", "-q"], cwd=tmp, check=True)
            subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=tmp, check=True)
            subprocess.run(["git", "config", "user.name", "t"], cwd=tmp, check=True)
            with open(os.path.join(tmp, "a.txt"), "w") as fh:
                fh.write("clean\n")
            subprocess.run(["git", "add", "-A"], cwd=tmp, check=True)
            subprocess.run(["git", "commit", "-qm", "diff --git not a header", "-m", f"mail {GMAIL}"], cwd=tmp, check=True)
            records, _o, _c = scan.history_records(key="", full=True, cwd=tmp)
        self.assertTrue(any(r["Raw"] == GMAIL for r in records), records)

    def test_history_quoted_path_file_scanned(self):
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run(["git", "init", "-q"], cwd=tmp, check=True)
            subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=tmp, check=True)
            subprocess.run(["git", "config", "user.name", "t"], cwd=tmp, check=True)
            with open(os.path.join(tmp, 'a"b.txt'), "w") as fh:
                fh.write(f"mail {GMAIL}\n")
            subprocess.run(["git", "add", "-A"], cwd=tmp, check=True)
            subprocess.run(["git", "commit", "-qm", "init"], cwd=tmp, check=True)
            records, _o, _c = scan.history_records(key="", full=True, cwd=tmp)
        hits = [r for r in records if r["Raw"] == GMAIL]
        self.assertTrue(hits, records)
        self.assertEqual(hits[0]["SourceMetadata"]["Data"]["Git"]["file"], 'a"b.txt')

    def test_diff_git_re_backslash_run(self):
        good = 'diff --git "a/a\\"b.txt" "b/a\\"b.txt"'
        self.assertIsNotNone(scan.DIFF_GIT_RE.match(good))
        valid_escapes = 'diff --git "a/' + "\\\\" * 30 + '" "b/x"'
        self.assertIsNotNone(scan.DIFF_GIT_RE.match(valid_escapes))
        invalid_escapes = 'diff --git "a/' + "\\!" * 40 + '" "b/x"'
        self.assertIsNone(scan.DIFF_GIT_RE.match(invalid_escapes))
        self.assertIsNone(scan.DIFF_GIT_RE.match("diff --git not a header"))

    def test_stdout_never_contains_canary(self):
        import contextlib
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            scan.scan_diff(self._diff(f"mail {GMAIL} {SUFFIX_LINE}"), mode="report", enforce=True, key="k")
        self.assertNotIn(GMAIL, out.getvalue())
        self.assertNotIn("4242", out.getvalue())


if __name__ == "__main__":
    unittest.main()
