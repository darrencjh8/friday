"""The 1st-of-month SGD to MYR allocation proposal job is seeded and keeps dashboard edits."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SEED = Path(__file__).resolve().parents[1] / "hermes" / "50-seed-defaults"


def seed_block():
    text = SEED.read_text(encoding="utf-8")
    start = text.index("python3 <<'PYEOF' || true\n", text.index("# Seed sgd-myr-monthly"))
    start += len("python3 <<'PYEOF' || true\n")
    return text[start:text.index("\nPYEOF", start)]


class SgdMyrMonthlySeedTest(unittest.TestCase):
    def test_seeds_proposal_job_and_keeps_dashboard_edits(self):
        with tempfile.TemporaryDirectory() as tmp:
            jobs = Path(tmp) / "jobs.json"
            block = seed_block().replace("/opt/data/cron/jobs.json", str(jobs))
            subprocess.run([sys.executable, "-c", block], check=True, capture_output=True)
            job = json.loads(jobs.read_text())["jobs"][0]
            self.assertEqual(
                (job["name"], job["schedule"]["expr"], job["deliver"], job["skills"], job["enabled"]),
                ("sgd-myr-monthly", "0 9 1 * *", "dots", ["sgd-myr-monthly"], True),
            )
            self.assertIs(job["attach_to_session"], True)
            self.assertNotIn("no_agent", job)
            # Proposal only: the prompt must forbid writes before approval.
            self.assertIn("Do not write anything", job["prompt"])

            data = json.loads(jobs.read_text())
            data["jobs"][0]["enabled"] = False
            data["jobs"][0]["schedule"] = {"kind": "cron", "expr": "0 10 1 * *", "display": "x"}
            data["jobs"][0]["prompt"] = "stale"
            jobs.write_text(json.dumps(data))
            subprocess.run([sys.executable, "-c", block], check=True, capture_output=True)
            after = json.loads(jobs.read_text())["jobs"]
            self.assertEqual(len(after), 1)
            self.assertFalse(after[0]["enabled"])
            self.assertEqual(after[0]["schedule"]["expr"], "0 10 1 * *")
            self.assertIn("Do not write anything", after[0]["prompt"])


if __name__ == "__main__":
    unittest.main()
