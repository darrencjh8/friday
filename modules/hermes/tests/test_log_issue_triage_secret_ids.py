"""Hex job/finding IDs must not trip the sensitive-data digit-run branch.

Regression: wiki-repo-docs job_id 8962846c8370 blocked scheduler publication
because its leading 7 digits matched the standalone digit-run pattern.
"""

import importlib.util
import json
import unittest
from pathlib import Path
from unittest.mock import patch

PLUGIN_PATH = Path(__file__).resolve().parents[1] / "plugins/log-issue-triage/__init__.py"
spec = importlib.util.spec_from_file_location("log_issue_triage_secret_ids", PLUGIN_PATH)
triage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(triage)


class SecretHexIdTest(unittest.TestCase):
    def setUp(self):
        triage._CRON_FINDINGS.clear()
        self.addCleanup(triage._CRON_FINDINGS.clear)

    def test_cron_publication_allows_hex_job_id(self):
        finding = {
            "finding_id": "fd431cec89e7abb6e3cd06510423a287",
            "job_id": "8962846c8370",
            "job_name": "wiki-repo-docs",
            "kind": "invocation_late",
            "detail": "execution started more than five minutes after its scheduled instant",
            "observed_at": "2026-12-10T10:30:57.188765+00:00",
            "schedule": {"display": "every day 3:30am", "expr": "30 3 * * *", "kind": "cron"},
        }
        triage._CRON_FINDINGS[finding["finding_id"]] = finding
        url = "https://github.com/darrencjh8/friday-persona/issues/999"
        captured = {}

        def fake_run(args, **kwargs):
            if args[:3] == ["gh", "issue", "list"]:
                return {"ok": True, "returncode": 0, "stdout": "[]", "stderr": ""}
            if args[:3] == ["gh", "issue", "create"]:
                captured["body"] = Path(args[args.index("--body-file") + 1]).read_text(encoding="utf-8")
                return {"ok": True, "returncode": 0, "stdout": url + "\n", "stderr": ""}
            if args[:3] == ["gh", "issue", "view"]:
                return {"ok": True, "returncode": 0, "stdout": json.dumps({
                    "number": 999, "title": "[cron] wiki-repo-docs: invocation_late",
                    "body": captured["body"], "url": url,
                }), "stderr": ""}
            raise AssertionError(args)

        with patch.object(triage, "_run", side_effect=fake_run):
            result = triage._publish_cron_failure({"finding_id": finding["finding_id"]})
        self.assertEqual(result["status"], "verified")
        self.assertEqual(result["url"], url)

    def test_secret_re_still_blocks_standalone_digit_runs(self):
        self.assertIsNotNone(triage._SECRET_RE.search("Contact 2025550123"))
        self.assertIsNotNone(triage._SECRET_RE.search("Contact +1-202-555-0123"))
        self.assertIsNone(triage._SECRET_RE.search("Job: `wiki-repo-docs` (`8962846c8370`)"))
        self.assertIsNone(triage._SECRET_RE.search("Job: `deadbeef1234567890`"))
        self.assertIsNone(triage._SECRET_RE.search("ID: `2e3c807ee4bf2a7a9912669fdbb01001`"))


if __name__ == "__main__":
    unittest.main()
