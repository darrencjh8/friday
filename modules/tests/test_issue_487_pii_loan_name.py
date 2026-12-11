#!/usr/bin/env python3
"""Control for friday #487: the scheduled PII scan flagged a real
loan-account name (#482) and re-flagged a synthetic person-name fixture.

The fix scrubs the real account name from every tracked HEAD file (it must
not be allowlisted: suppression would hide a real leak), and adds the two
exact synthetic-fixture tuples from commit c0b5811 to
scripts/pii-scan-allowlist.json so collect() stops reporting them.

Neither flagged value is in this file, even split into parts: this repository
is public, so a value rebuilt from parts is still a leak. The scrub check reads
the real values from the git-ignored local pattern file
(scripts/.pii-patterns.local.json, see scripts/pii_patterns.py) and is skipped
where that file is absent, as in CI. The fixture tuples are read out of the
allowlist.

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

sys.path.insert(0, os.path.join(ROOT, "scripts"))
import pii_patterns  # noqa: E402
TEXT_EXT = {".py", ".js", ".mjs", ".cjs", ".ts", ".json", ".yaml", ".yml",
            ".md", ".txt", ".sh", ".toml", ".html", ""}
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


def _local_forbidden():
    """Real values from the git-ignored local pattern file, or None if absent.
    Add the #482 loan-account name and its old balance there to cover them."""
    try:
        values = pii_patterns.load()["forbidden"]
    except pii_patterns.PatternsMissing:
        return None
    # Single words and very short numbers match too much unrelated text.
    return [v for v in values
            if pii_patterns.bucket(v) in ("name", "digits", "email")
            or (pii_patterns.bucket(v) == "short" and len(v) >= 5)]


def _value_patterns(value):
    if value.isdigit():
        return [r"(?<![0-9])" + re.escape(value) + r"(?![0-9])"]
    words = value.split()
    pats = [re.escape(value)]
    if len(words) > 1:
        pats.append(r"(?:\\n|\s)+".join(re.escape(w) for w in words))
    return pats


def _tracked_files_with(values):
    files = subprocess.run(["git", "ls-files"], cwd=ROOT, check=True,
                           capture_output=True, text=True).stdout.split()
    patterns = [p for v in values for p in _value_patterns(v)]
    hits = []
    for path in files:
        if os.path.splitext(path)[1] not in TEXT_EXT:
            continue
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
    def test_real_values_scrubbed_and_not_allowlisted(self):
        forbidden = _local_forbidden()
        if forbidden is None:
            self.skipTest("local pattern file absent; real values are never "
                          "committed, so this check runs only where it exists")
        hits = _tracked_files_with(forbidden)
        self.assertEqual(hits, [], "real value still in tracked files: "
                         + ", ".join(hits))
        self.assertFalse(any(e["value"] in forbidden for e in _entries()),
                         "a real value must not be allowlisted")

    def test_pii_loan_name_scrubbed_and_fixture_allowlisted(self):
        failures = []
        entries = _entries()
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
