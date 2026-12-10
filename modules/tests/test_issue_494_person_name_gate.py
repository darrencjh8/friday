#!/usr/bin/env python3
"""Control for friday #494: the JEV PII diff gate must block a real
Title-case account/person name added in a diff, while letting confident
false positives and JEV errors through.

Spike basis (issue #494): live JEV judged the #482 real account name
false_positive at low confidence (0.2-0.49) in its original contexts, and
fixture names false_positive at 0.94. So diff mode blocks person-name
candidates unless JEV confidently confirms false_positive.

No flagged literal is written whole: the name is assembled from parts.
JEV is faked at urllib.request.urlopen (test_jev_pii_scan pattern).

Run: python3 modules/tests/test_issue_494_person_name_gate.py
"""
import importlib.util
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))

spec = importlib.util.spec_from_file_location(
    "jev_pii_scan_494", os.path.join(ROOT, "scripts", "jev-pii-scan.py"))
scan = importlib.util.module_from_spec(spec)
spec.loader.exec_module(scan)

REALISH = "Mari " + "Loan"
REALISH_LINE = f"new loan account ({REALISH}) silently inflated the balance jevfplow"
UNCERTAIN_LINE = f"new loan account ({REALISH}) silently inflated the balance"
FIXTURE_LINE = f"expect pending_accounts to equal [{REALISH}] jevfp"
ALLOWLISTED_NAME = "Wei " + "Ling Tan"
SCRIPT_DEPS = ("jev-pii-scan.py", "check-no-pii.py", "pii_patterns.py",
               "pii-patterns.hashed.json", "pii-synthetic-numbers.txt",
               "pii-scan-allowlist.json")


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakeJev:
    error = None

    def __call__(self, request, timeout=None):
        if FakeJev.error is not None:
            raise FakeJev.error
        state = json.loads(request.data).get("state", "")
        if "jevfplow" in state:
            choice, conf, probs = (
                "false_positive", 0.49,
                {"false_positive": 0.49, "real_pii": 0.15, "uncertain": 0.36})
        elif "jevfp" in state:
            choice, conf, probs = (
                "false_positive", 0.94,
                {"false_positive": 0.94, "real_pii": 0.03, "uncertain": 0.03})
        else:
            choice, conf, probs = (
                "uncertain", 0.5,
                {"real_pii": 0.34, "false_positive": 0.33, "uncertain": 0.33})
        body = {"answers": {"verdict": {
            "choice": choice, "confidence": conf, "probabilities": probs}}}
        return FakeResponse(json.dumps(body).encode())


def _diff(added_line):
    return ("diff --git a/a.txt b/a.txt\n--- a/a.txt\n+++ b/a.txt\n"
            "@@ -0,0 +1 @@\n+" + added_line + "\n")


class TestIssue494(unittest.TestCase):
    def setUp(self):
        FakeJev.error = None
        self._real = urllib.request.urlopen
        urllib.request.urlopen = FakeJev()
        self.addCleanup(lambda: setattr(urllib.request, "urlopen", self._real))

    def _tools_pr_failure(self):
        def load_from(root, name):
            spec = importlib.util.spec_from_file_location(
                name, os.path.join(root, "scripts", "jev-pii-scan.py"))
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            return mod

        failures = []
        with tempfile.TemporaryDirectory() as tmp:
            roots = {}
            for label in ("base", "head"):
                dest = os.path.join(tmp, label, "scripts")
                os.makedirs(dest)
                for dep in SCRIPT_DEPS:
                    shutil.copy(os.path.join(ROOT, "scripts", dep), dest)
                roots[label] = os.path.join(tmp, label)
            head_allow = os.path.join(roots["head"], "scripts",
                                      "pii-scan-allowlist.json")
            data = json.load(open(head_allow, encoding="utf-8"))
            data["entries"].append({
                "detector": "Presidio", "name": "PII name", "value": REALISH,
                "commit": "a" * 40, "file": "x.md"})
            json.dump(data, open(head_allow, "w", encoding="utf-8"))
            line = f"new loan account ({REALISH}) silently inflated"
            _s, base_weak = load_from(roots["base"], "scan494base").candidates_for_line(line)
            if "person-name" not in {w[2] for w in base_weak}:
                failures.append("base-script (.tools) copy yields no person-name candidate")
            _s, head_weak = load_from(roots["head"], "scan494head").candidates_for_line(line)
            if any(w[2] == "person-name" for w in head_weak):
                failures.append("head-script (.pr) copy still yields candidate despite entry")
        return failures[0] if failures else None

    def _judge_failures(self, ev):
        failures = []

        def outcome_for(line, typ):
            _s, weaks = scan.candidates_for_line(line)
            spans = [w for w in weaks if w[2] == typ]
            if not spans:
                return f"no {typ} span for judge case"
            cand = {"type": typ, "line": line, "file": "t.md", "lineno": 1,
                    "span": spans[0], "strong": _s}
            return ev.judge_candidate(cand, "k")[0]

        cases = [
            (REALISH_LINE, "person-name", "real"),
            (FIXTURE_LINE, "person-name", "fp"),
            (UNCERTAIN_LINE, "person-name", "real"),
            (f"payee {'CANARY' + ' PERSON'} jevfplow", "caps-name", "uncertain"),
        ]
        for line, typ, expected in cases:
            got = outcome_for(line, typ)
            if got != expected:
                failures.append(f"judge {typ} on {line[:30]!r}: {got} != {expected}")
        FakeJev.error = RuntimeError("boom")
        try:
            got = outcome_for(REALISH_LINE, "person-name")
        finally:
            FakeJev.error = None
        if got != "error":
            failures.append(f"judge person-name on error: {got} != error")
        return failures

    def test_person_name_gate(self):
        failures = []
        _s, weak = scan.candidates_for_line(REALISH_LINE)
        if "person-name" not in {w[2] for w in weak}:
            failures.append("no person-name candidate for Title-case name line")
        code, _r, _c = scan.scan_diff(
            _diff(REALISH_LINE), mode="block", enforce=True, key="k")
        if code != 1:
            failures.append(f"FP-low-conf person-name diff not blocked (exit {code})")
        code, _r, _c = scan.scan_diff(
            _diff(FIXTURE_LINE), mode="block", enforce=True, key="k")
        if code != 0:
            failures.append(f"confident-FP person-name diff blocked (exit {code})")
        FakeJev.error = RuntimeError("boom")
        code, _r, _c = scan.scan_diff(
            _diff(REALISH_LINE), mode="block", enforce=True, key="k")
        if code != 0:
            failures.append(f"JEV-error person-name diff blocked (exit {code})")
        FakeJev.error = None
        _s, weak = scan.candidates_for_line(f"Payment for {ALLOWLISTED_NAME}")
        if any(w[2] == "person-name" for w in weak):
            failures.append("allowlisted fixture name still a person-name candidate")
        code, _r, _c = scan.scan_diff(
            _diff(UNCERTAIN_LINE), mode="block", enforce=True, key="k")
        if code != 1:
            failures.append(f"uncertain-verdict person-name diff not blocked (exit {code})")
        allow_diff = ("diff --git a/scripts/pii-scan-allowlist.json "
                      "b/scripts/pii-scan-allowlist.json\n"
                      "--- a/scripts/pii-scan-allowlist.json\n"
                      "+++ b/scripts/pii-scan-allowlist.json\n"
                      "@@ -0,0 +1 @@\n+\"value\": \"" + REALISH + "\" jevfplow\n")
        code, _r, _c = scan.scan_diff(
            allow_diff, mode="block", enforce=True, key="k")
        if code != 0:
            failures.append(f"allowlist-file person-name blocked (exit {code})")
        guard_failure = self._tools_pr_failure()
        if guard_failure:
            failures.append(guard_failure)
        ev_spec = importlib.util.spec_from_file_location(
            "jev_pii_eval_494", os.path.join(ROOT, "scripts", "jev-pii-eval.py"))
        ev = importlib.util.module_from_spec(ev_spec)
        ev_spec.loader.exec_module(ev)
        failures.extend(self._judge_failures(ev))
        if failures:
            print("FAIL: test_issue_494_person_name_gate.TestIssue494."
                  "test_person_name_gate " + "; ".join(failures))
            sys.exit(1)
        print("test_issue_494_person_name_gate.TestIssue494."
              "test_person_name_gate: PASS")


if __name__ == "__main__":
    case = TestIssue494("test_person_name_gate")
    case.setUp()
    try:
        case.test_person_name_gate()
    finally:
        case.doCleanups()
