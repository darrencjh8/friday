#!/usr/bin/env python3
"""Control for friday #487: the scheduled PII scan flagged a real
loan-account name (#482) and re-flagged a synthetic person-name fixture.

The fix scrubs the real account name from every tracked HEAD file (it must
not be allowlisted: suppression would hide a real leak), and adds the two
exact synthetic-fixture tuples from commit c0b5811 to
scripts/pii-scan-allowlist.json so collect() stops reporting them.

Neither flagged value is written literally in this file: the real name is
assembled from parts, and the fixture tuples are read out of the allowlist.

Run: python3 modules/tests/test_issue_487_pii_loan_name.py
"""
import importlib.util
import json
import os
import re
import subprocess
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))

spec = importlib.util.spec_from_file_location(
    "pii_scan_alert", os.path.join(ROOT, "scripts", "pii-scan-alert.py"))
alert = importlib.util.module_from_spec(spec)
spec.loader.exec_module(alert)

REAL_NAME = "Mari " + "Loan"
REAL_NAME_SPLIT = "Mari" + "\\nLoan"
# Old balance tokens, assembled from parts; matched with digit boundaries so
# unrelated digit runs containing these digits as a substring do not trip.
OLD_BALANCE_TOKENS = ["44" + ",400", "444" + "0000", "444" + "00"]
FIXTURE_COMMIT = "c0b5811ae37df70761c25bebf8f2b74dc04f4e87"
FIXTURE_FILES = {
    "modules/tests/test_jev_pii_eval.py",
    "scripts/test-pii-scan-alert.py",
}


def _entries():
    with open(os.path.join(ROOT, "scripts", "pii-scan-allowlist.json"),
              encoding="utf-8") as handle:
        return json.load(handle)["entries"]


def _finding(entry):
    git = {"commit": entry["commit"], "email": "dev <dev@example.com>",
           "line": 1, "file": entry["file"]}
    return json.dumps({
        "DetectorName": entry["detector"],
        "ExtraData": {"name": entry["name"]},
        "Raw": entry["value"],
        "SourceMetadata": {"Data": {"Git": git}},
    })


def _tracked_files_with_real_name():
    files = subprocess.run(["git", "ls-files"], cwd=ROOT, check=True,
                           capture_output=True, text=True).stdout.split()
    patterns = [re.escape(REAL_NAME), re.escape(REAL_NAME_SPLIT)] + [
        r"(?<![0-9])" + re.escape(t) + r"(?![0-9])"
        for t in OLD_BALANCE_TOKENS]
    hits = []
    for path in files:
        try:
            with open(os.path.join(ROOT, path), encoding="utf-8",
                      errors="ignore") as handle:
                text = handle.read()
        except OSError:
            continue
        if any(re.search(p, text) for p in patterns):
            hits.append(path)
    return hits


class TestIssue487(unittest.TestCase):
    def test_pii_loan_name_scrubbed_and_fixture_allowlisted(self):
        failures = []
        hits = _tracked_files_with_real_name()
        if hits:
            failures.append(
                "real account name still in tracked files: " + ", ".join(hits))
        entries = _entries()
        if any(e["value"] == REAL_NAME for e in entries):
            failures.append("real account name must not be allowlisted")
        fixture = [e for e in entries
                   if e["commit"] == FIXTURE_COMMIT
                   and e["file"] in FIXTURE_FILES
                   and e["detector"] == "Presidio"
                   and e["name"] == "PII name"]
        if {e["file"] for e in fixture} != FIXTURE_FILES or len(fixture) != 2:
            failures.append(
                f"expected exactly the two fixture files for "
                f"{FIXTURE_COMMIT[:12]}, found "
                f"{sorted(e['file'] for e in fixture)}")
        else:
            for entry in fixture:
                named = os.path.join(ROOT, entry["file"])
                with open(named, encoding="utf-8") as handle:
                    if entry["value"] not in handle.read():
                        failures.append(
                            f"allowlisted value not in {entry['file']}")
            allowed = alert.load_allowlist()
            found = alert.collect([_finding(e) for e in fixture],
                                  recent=None, allowed=allowed)
            if found:
                failures.append("fixture tuples still reported by collect()")
        if failures:
            print("FAIL: test_issue_487_pii_loan_name.TestIssue487."
                  "test_pii_loan_name_scrubbed_and_fixture_allowlisted "
                  + "; ".join(failures))
            sys.exit(1)
        print("test_issue_487_pii_loan_name.TestIssue487."
              "test_pii_loan_name_scrubbed_and_fixture_allowlisted: PASS")


if __name__ == "__main__":
    TestIssue487(
        "test_pii_loan_name_scrubbed_and_fixture_allowlisted"
    ).test_pii_loan_name_scrubbed_and_fixture_allowlisted()
