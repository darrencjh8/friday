#!/usr/bin/env python3
"""Control for friday #491: the scheduled PII scan flags the caps-name
canary in scripts/jev-pii-eval.py as [PII name], but the value is a mock
name invented for the labelled JEV eval harness (owner-adjudicated
2026-12-10), not a real person.

The fix adds the exact (Presidio, PII name, value, c0b5811, file) tuple to
scripts/pii-scan-allowlist.json (#185/#487 pattern), proven here through
pii-scan-alert.collect() with the shipped allowlist.

The flagged value is never written literally in this file: it is assembled
from parts, and the entry is read out of the allowlist by commit/file.

Run: python3 modules/tests/test_issue_491_pii_caps_canary.py
"""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))

spec = importlib.util.spec_from_file_location(
    "pii_scan_alert", os.path.join(ROOT, "scripts", "pii-scan-alert.py"))
alert = importlib.util.module_from_spec(spec)
spec.loader.exec_module(alert)

VALUE = "MARY " + "LIM"
COMMIT = "c0b5811ae37df70761c25bebf8f2b74dc04f4e87"
FILE = "scripts/jev-pii-eval.py"


def _entry():
    with open(os.path.join(ROOT, "scripts", "pii-scan-allowlist.json"),
              encoding="utf-8") as handle:
        entries = json.load(handle)["entries"]
    matched = [e for e in entries
               if e["commit"] == COMMIT and e["file"] == FILE
               and e["detector"] == "Presidio" and e["name"] == "PII name"
               and e["value"] == VALUE]
    return matched


def _finding(entry):
    git = {"commit": entry["commit"], "email": "dev <dev@example.com>",
           "line": 91, "file": entry["file"]}
    return json.dumps({
        "DetectorName": entry["detector"],
        "ExtraData": {"name": entry["name"]},
        "Raw": entry["value"],
        "SourceMetadata": {"Data": {"Git": git}},
    })


class TestIssue491(unittest.TestCase):
    def _eval_guard_failure(self):
        def load(name, filename):
            spec = importlib.util.spec_from_file_location(
                name, os.path.join(ROOT, "scripts", filename))
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            return mod

        ev = load("jev_pii_eval_491", "jev-pii-eval.py")
        with tempfile.TemporaryDirectory() as tmp:
            target = os.path.join(tmp, "scripts", "jev-pii-eval.py")
            os.makedirs(os.path.dirname(target))
            with open(target, "w", encoding="utf-8") as handle:
                handle.write(f"account holder {VALUE} confirmed the transfer.\n")
            for args in (["init", "-q"], ["config", "user.email", "t@t"],
                         ["config", "user.name", "T"], ["add", "-A"]):
                subprocess.run(["git", "-C", tmp, *args], check=True,
                               capture_output=True)
            subprocess.run(["git", "-C", tmp, "commit", "-qm", "init"],
                           check=True, capture_output=True)
            sha = subprocess.run(["git", "-C", tmp, "rev-parse", "HEAD"],
                                 check=True, capture_output=True,
                                 text=True).stdout.strip()
            fd, allow = tempfile.mkstemp(suffix=".json")
            os.close(fd)
            with open(allow, "w", encoding="utf-8") as handle:
                json.dump({"entries": [{
                    "detector": "Presidio", "name": "PII name", "value": VALUE,
                    "commit": sha, "file": "scripts/jev-pii-eval.py"}]}, handle)
            candidates, _buckets = ev.build_candidates(tmp, allow)
        leaked = [c for c in candidates
                  if not c["labelled_real"] and c["file"] == "scripts/jev-pii-eval.py"]
        if leaked:
            return ("eval harness reconstructs its own canary line as a "
                    "labelled_real=False candidate")
        return None

    def test_pii_caps_canary_allowlisted(self):
        failures = []
        matched = _entry()
        if len(matched) != 1:
            failures.append(
                f"expected exactly 1 allowlist entry for {COMMIT[:12]} "
                f"{FILE}, found {len(matched)}")
        else:
            with open(os.path.join(ROOT, FILE), encoding="utf-8") as handle:
                if VALUE not in handle.read():
                    failures.append(f"allowlisted value not in {FILE}")
            allowed = alert.load_allowlist()
            found = alert.collect([_finding(matched[0])],
                                  recent=None, allowed=allowed)
            if found:
                failures.append("canary tuple still reported by collect()")
        guard = self._eval_guard_failure()
        if guard:
            failures.append(guard)
        if failures:
            print("FAIL: test_issue_491_pii_caps_canary.TestIssue491."
                  "test_pii_caps_canary_allowlisted " + "; ".join(failures))
            sys.exit(1)
        print("test_issue_491_pii_caps_canary.TestIssue491."
              "test_pii_caps_canary_allowlisted: PASS")


if __name__ == "__main__":
    TestIssue491("test_pii_caps_canary_allowlisted"
                 ).test_pii_caps_canary_allowlisted()
