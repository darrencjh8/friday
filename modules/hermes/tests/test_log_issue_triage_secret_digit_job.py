"""All-digit hex job IDs must not block cron publication (review M1)."""

import importlib.util
import json
import unittest
from pathlib import Path
from unittest.mock import patch

PLUGIN_PATH = Path(__file__).resolve().parents[1] / "plugins/log-issue-triage/__init__.py"
spec = importlib.util.spec_from_file_location("log_issue_triage_secret_digit_job", PLUGIN_PATH)
triage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(triage)

# Already listed in scripts/pii-synthetic-numbers.txt at base, so the
# literal itself never trips the PII scans.
JOB_ID = "1234567890123"


class SecretDigitJobTest(unittest.TestCase):
    def setUp(self):
        triage._CRON_FINDINGS.clear()
        self.addCleanup(triage._CRON_FINDINGS.clear)

    def _publish(self, finding):
        triage._CRON_FINDINGS[finding["finding_id"]] = finding
        url = "https://github.com/darrencjh8/friday-persona/issues/1000"
        captured = {}

        def fake_run(args, **kwargs):
            if args[:3] == ["gh", "issue", "list"]:
                return {"ok": True, "returncode": 0, "stdout": "[]", "stderr": ""}
            if args[:3] == ["gh", "issue", "create"]:
                captured["title"] = args[args.index("--title") + 1]
                captured["body"] = Path(args[args.index("--body-file") + 1]).read_text(encoding="utf-8")
                return {"ok": True, "returncode": 0, "stdout": url + "\n", "stderr": ""}
            if args[:3] == ["gh", "issue", "view"]:
                # Real _run redacts stdout; simulate that on the JSON payload.
                stdout = json.dumps({
                    "number": 1000, "title": captured["title"],
                    "body": captured["body"], "url": url,
                })
                return {"ok": True, "returncode": 0,
                        "stdout": triage._SECRET_RE.sub("[REDACTED]", stdout), "stderr": ""}
            raise AssertionError(args)

        with patch.object(triage, "_run", side_effect=fake_run):
            result = triage._publish_cron_failure({"finding_id": finding["finding_id"]})
        return result, captured, url

    def _finding(self, **overrides):
        finding = {
            "finding_id": "a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4",
            "job_id": JOB_ID,
            "job_name": "digit-job",
            "kind": "invocation_late",
            "detail": "execution started more than five minutes after its scheduled instant",
            "observed_at": "2026-12-10T10:30:57.188765+00:00",
            "schedule": {"display": "every day 3:30am", "expr": "30 3 * * *", "kind": "cron"},
        }
        finding.update(overrides)
        return finding

    def test_cron_publication_allows_all_digit_job_id(self):
        result, captured, url = self._publish(self._finding())
        self.assertEqual(result["status"], "verified")
        self.assertEqual(result["url"], url)
        self.assertIn(JOB_ID, captured["body"])

    def test_cron_publication_allows_job_name_equal_to_all_digit_job_id(self):
        # Nameless jobs fall back to job_id as job_name (_cron_health).
        result, captured, _ = self._publish(self._finding(job_name=JOB_ID))
        self.assertEqual(result["status"], "verified")
        self.assertIn(JOB_ID, captured["title"])

    def test_cron_publication_blocks_secret_after_keyword_job_name(self):
        # A job named exactly a filter keyword must not mask the keyword
        # branch in schedule text (review round 3, L1).
        finding = self._finding(
            job_name="token",
            schedule={"display": "token: hunter2secretvalue daily", "kind": "cron"},
        )
        result, captured, _ = self._publish(finding)
        self.assertEqual(result["status"], "blocked")
        self.assertNotIn("body", captured)

    def test_cron_publication_blocks_phone_prefixed_by_job_id_in_schedule(self):
        for display in (
            f"call {JOB_ID}4 daily",
            f"call {JOB_ID}-345 daily",
            f"call {JOB_ID}_345 daily",
            f"call {JOB_ID}.345 daily",
            f"call {JOB_ID}/345 daily",
            f"call {JOB_ID}+345 daily",
            f"call {JOB_ID} 345 daily",
            f"call 345 {JOB_ID} daily",
            f"call 345  {JOB_ID} daily",
            f"call {JOB_ID} -345 daily",
            f"call 345- {JOB_ID} daily",
            f"call {JOB_ID}: -345 daily",
            f"call 345: {JOB_ID} daily",
            f"call (345) {JOB_ID} daily",
            f"call (345){JOB_ID} daily",
            f"call {JOB_ID} (345) daily",
            f"call {JOB_ID} _345 daily",
            f"call 345_ {JOB_ID} daily",
            f"call 345, {JOB_ID} daily",
            f"call 345#{JOB_ID} daily",
            f"call {JOB_ID}#345 daily",
            f"call 345={JOB_ID} daily",
            f"call {JOB_ID}=345 daily",
            f"call 345\t{JOB_ID} daily",
            f"call 345\n{JOB_ID} daily",
            f'call 345"{JOB_ID} daily',
            f"call 345 ext {JOB_ID} daily",
            f"call 345 x {JOB_ID} daily",
            f"call {JOB_ID} ext 345 daily",
            f"call 345 ext foo {JOB_ID} daily",
            f"call {JOB_ID} ext foo 345 daily",
            f"call 345 — ext {JOB_ID} daily",
        ):
            with self.subTest(display=display):
                finding = self._finding(schedule={"display": display, "kind": "cron"})
                result, captured, _ = self._publish(finding)
                self.assertEqual(result["status"], "blocked")
                self.assertNotIn("body", captured)

    def test_cron_publication_blocks_phone_in_detail_across_tab(self):
        # Detail is published verbatim (schedule is JSON-escaped), so literal
        # tab/dash separators reach _masked exactly as written.
        for detail in (
            f"call 345\t{JOB_ID} daily",
            f"call 345—{JOB_ID} daily",
            f"call {JOB_ID}—345 daily",
            f"call 345 — {JOB_ID} daily",
            f"call 345–{JOB_ID} daily",
            f'call 345"{JOB_ID} daily',
            f"call 345 ext {JOB_ID} daily",
            f"call {JOB_ID} ext 345 daily",
            f"call 345 ext foo {JOB_ID} daily",
            f"call {JOB_ID} ext foo 345 daily",
            f"call 345 — ext {JOB_ID} daily",
        ):
            with self.subTest(detail=detail):
                finding = self._finding(detail=detail)
                result, captured, _ = self._publish(finding)
                self.assertEqual(result["status"], "blocked")
                self.assertNotIn("body", captured)

    def test_cron_publication_blocks_phone_with_quoted_word_after_job_id(self):
        # R11-M1: a quote after one word token (ext" 345) stopped the old
        # neighbour scan and masked the ID, hiding the longer digit run.
        for display in (
            'call ' + JOB_ID + ' ext" 345 daily',
            "call " + JOB_ID + " 'ext' 345 daily",
            'call ' + JOB_ID + ' `ext` 345 daily',
        ):
            with self.subTest(display=display):
                finding = self._finding(schedule={"display": display, "kind": "cron"})
                result, captured, _ = self._publish(finding)
                self.assertEqual(result["status"], "blocked")
                self.assertNotIn("body", captured)



if __name__ == "__main__":
    unittest.main()
