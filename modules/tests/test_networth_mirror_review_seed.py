"""The monthly net worth mirror review job is seeded and keeps dashboard edits."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SEED = Path(__file__).resolve().parents[1] / "hermes" / "50-seed-defaults"


def seed_block():
    text = SEED.read_text(encoding="utf-8")
    start = text.index("python3 <<'PYEOF' || true\n", text.index("# Seed networth-mirror-review"))
    start += len("python3 <<'PYEOF' || true\n")
    return text[start:text.index("\nPYEOF", start)]


def run_block(jobs_path):
    block = seed_block().replace("/opt/data/cron/jobs.json", str(jobs_path))
    subprocess.run([sys.executable, "-c", block], check=True, capture_output=True)


class NetworthMirrorReviewSeedTest(unittest.TestCase):
    def test_seeds_review_job_and_keeps_dashboard_edits(self):
        with tempfile.TemporaryDirectory() as tmp:
            jobs = Path(tmp) / "jobs.json"
            run_block(jobs)
            job = json.loads(jobs.read_text())["jobs"][0]
            self.assertEqual(
                (job["name"], job["schedule"]["expr"], job["deliver"], job["skills"], job["enabled"]),
                ("networth-mirror-review", "5 9 1 * *", "dots", ["networth-mirrors", "llm-wiki"], True),
            )
            self.assertIs(job["attach_to_session"], True)
            self.assertEqual(job["context_from"], ["self"])
            self.assertNotIn("no_agent", job)
            # Proposal only: the prompt must forbid writes before approval.
            self.assertIn("Do not write anything", job["prompt"])
            self.assertIn("[CRON_FAILURE]", job["prompt"])
            self.assertIn("[SILENT]", job["prompt"])
            self.assertIn("Never reply [SILENT] after a failed step", job["prompt"])
            self.assertIn("`complete` is false", job["prompt"])
            self.assertIn("`errors`", job["prompt"])

            data = json.loads(jobs.read_text())
            data["jobs"][0]["enabled"] = False
            data["jobs"][0]["schedule"] = {"kind": "cron", "expr": "0 10 1 * *", "display": "x"}
            data["jobs"][0]["prompt"] = "stale"
            jobs.write_text(json.dumps(data))
            run_block(jobs)
            after = json.loads(jobs.read_text())["jobs"]
            self.assertEqual(len(after), 1)
            self.assertFalse(after[0]["enabled"])
            self.assertEqual(after[0]["schedule"]["expr"], "0 10 1 * *")
            self.assertIn("Do not write anything", after[0]["prompt"])

    def test_second_run_is_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            jobs = Path(tmp) / "jobs.json"
            run_block(jobs)
            first = json.loads(jobs.read_text())["jobs"]
            run_block(jobs)
            second = json.loads(jobs.read_text())["jobs"]
            self.assertEqual(len(second), 1)
            self.assertEqual(second[0]["id"], first[0]["id"])

    def test_corrupt_jobs_file_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            jobs = Path(tmp) / "jobs.json"
            jobs.write_text("{not json", encoding="utf-8")
            block = seed_block().replace("/opt/data/cron/jobs.json", str(jobs))
            result = subprocess.run([sys.executable, "-c", block], capture_output=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(jobs.read_text(encoding="utf-8"), "{not json")

    def test_no_duplicate_job_on_reboot(self):
        with tempfile.TemporaryDirectory() as tmp:
            jobs = Path(tmp) / "jobs.json"
            jobs.write_text(json.dumps({"jobs": [{
                "id": "keep-me", "name": "networth-mirror-review", "enabled": True, "deliver": "dots",
                "schedule": {"kind": "cron", "expr": "0 10 1 * *", "display": "dashboard"},
                "schedule_display": "dashboard",
            }]}))
            run_block(jobs)
            after = json.loads(jobs.read_text())["jobs"]
            self.assertEqual(len(after), 1)
            self.assertEqual(after[0]["id"], "keep-me")
            self.assertEqual(after[0]["schedule"]["expr"], "0 10 1 * *")

    def test_bill_plan_step_in_prompt(self):
        with tempfile.TemporaryDirectory() as tmp:
            jobs = Path(tmp) / "jobs.json"
            run_block(jobs)
            prompt = json.loads(jobs.read_text())["jobs"][0]["prompt"]
            for fragment in (
                "plan.duplicates",
                "plan.bills",
                '"Confirmed separate"',
                "variable",
                "amounts about 3x",
                "Never edit a bill",
                "plan.duplicates` was present",
                "no new bill-plan finding is open",
                "no bill is unverified",
                "Do not write anything",
                "[CRON_FAILURE]",
                "[SILENT]",
                "Never reply [SILENT] after a failed step",
                "`complete` is false",
                "`errors`",
                "diff/ok/fx/drift/expected",
                "`expected` is \"market\" or \"fx\"",
                "do not ask for evidence",
            ):
                self.assertIn(fragment, prompt)

    def test_skill_keys_expected_not_drift_only(self):
        skill = (Path(__file__).resolve().parents[1] / "hermes" / "skills"
                 / "networth-mirrors" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("`expected`", skill)
        self.assertIn("non-expected mismatch only", skill)
        self.assertNotIn("(non-drift mismatch only)", skill)

    def test_slack_deliver_preserved(self):
        with tempfile.TemporaryDirectory() as tmp:
            jobs = Path(tmp) / "jobs.json"
            jobs.write_text(json.dumps({"jobs": [{
                "id": "keep-me", "name": "networth-mirror-review", "enabled": True, "deliver": "slack",
                "schedule": {"kind": "cron", "expr": "5 9 1 * *", "display": "1st of the month 9:05am"},
                "schedule_display": "1st of the month 9:05am",
            }]}))
            run_block(jobs)
            after = json.loads(jobs.read_text())["jobs"]
            self.assertEqual(len(after), 1)
            self.assertEqual(after[0]["deliver"], "slack")


if __name__ == "__main__":
    unittest.main()
