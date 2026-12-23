"""Contract tests for the persona-board-stale-check daily cron seed (#202)."""

import json
import re
import shlex
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SEED = (ROOT / "modules/hermes/50-seed-defaults").read_text(encoding="utf-8")


def seed_block():
    blocks = re.findall(r"<<'PYEOF'[^\n]*\n(.*?)\nPYEOF", SEED, re.DOTALL)
    return next(block for block in blocks if "BOARD_STALE_PROMPT" in block)


def run_block(block, jobs_path):
    runnable = block.replace("/opt/data/cron/jobs.json", str(jobs_path))
    return subprocess.run(["python3", "-c", runnable], text=True, capture_output=True)


class PersonaBoardStaleCronTest(unittest.TestCase):
    def test_seeds_daily_job_idempotently(self):
        block = seed_block()
        with tempfile.TemporaryDirectory() as tmp:
            jobs_path = Path(tmp) / "cron" / "jobs.json"
            jobs_path.parent.mkdir()
            jobs_path.write_text('{"jobs": []}', encoding="utf-8")
            first = run_block(block, jobs_path)
            self.assertEqual(first.returncode, 0, first.stderr)
            second = run_block(block, jobs_path)
            self.assertEqual(second.returncode, 0, second.stderr)
            jobs = json.loads(jobs_path.read_text(encoding="utf-8"))["jobs"]
            self.assertEqual(len(jobs), 1)
            job = jobs[0]
            self.assertEqual(job["name"], "persona-board-stale-check")
            self.assertEqual(job["schedule"]["expr"], "15 9 * * *")
            self.assertEqual(job["deliver"], "local")
            self.assertTrue(job["enabled"])
            self.assertIn('"prompt": BOARD_STALE_PROMPT,', block)

    def test_seed_preserves_dashboard_fields_and_migrates_prompt(self):
        block = seed_block()
        with tempfile.TemporaryDirectory() as tmp:
            jobs_path = Path(tmp) / "cron" / "jobs.json"
            jobs_path.parent.mkdir()
            jobs_path.write_text(json.dumps({"jobs": [{
                "id": "existing", "name": "persona-board-stale-check",
                "deliver": "slack", "enabled": False,
                "schedule": {"kind": "cron", "expr": "0 6 * * *"},
                "prompt": "old prompt",
            }]}), encoding="utf-8")
            result = run_block(block, jobs_path)
            self.assertEqual(result.returncode, 0, result.stderr)
            job = json.loads(jobs_path.read_text(encoding="utf-8"))["jobs"][0]
            self.assertEqual(job["schedule"]["expr"], "0 6 * * *")
            self.assertFalse(job["enabled"])
            self.assertEqual(job["deliver"], "slack")
            self.assertNotEqual(job["prompt"], "old prompt")
            self.assertTrue(job["prompt"].startswith("Daily stale-board check"))

    def test_seed_refuses_corrupt_jobs_file(self):
        block = seed_block()
        with tempfile.TemporaryDirectory() as tmp:
            jobs_path = Path(tmp) / "cron" / "jobs.json"
            jobs_path.parent.mkdir()
            jobs_path.write_text("{not json", encoding="utf-8")
            runnable = block.replace("/opt/data/cron/jobs.json", str(jobs_path))
            result = subprocess.run(
                ["sh", "-c", f"python3 -c {shlex.quote(runnable)} || true"],
                text=True, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("refusing to replace corrupt cron jobs file", result.stderr)
            self.assertEqual(jobs_path.read_text(encoding="utf-8"), "{not json")

    def test_prompt_rules(self):
        match = re.search(r'BOARD_STALE_PROMPT = """(.*?)"""', SEED, re.DOTALL)
        self.assertIsNotNone(match)
        prompt = match.group(1)
        for required in (
            "Never close or reopen an issue",
            "pending test on ...",
            "done except the pending test",
            "open-by-design",
            "pull_request",
            "merged_at",
            "pulls/",
            "falls through",
            "recheck each later rule against the updated labels",
            "excluding your own stale-check comments",
            "Friday stale-check:",
            "flag:",
            "already appears after the latest non-stale-check comment",
            "Gemini picked this up",
            "updated_at",
            "first line of your reply exactly [CRON_FAILURE]",
            "comes after it",
            "Never reply [SILENT] after a failed step.",
            "Reply exactly [SILENT] when nothing changes",
            "remove every other status:* label present, set agent:muse (replacing any other agent:* label) and status:ready",
            "Apart from rule 1, never change agent: labels",
            "remove every other status:* label present when setting status:backlog",
        ):
            self.assertIn(required, prompt)
        positions = [prompt.index(marker) for marker in (
            "1. Completion", "2. Contradiction", "3. Self-dependency", "4. Flags")]
        self.assertEqual(positions, sorted(positions))


if __name__ == "__main__":
    unittest.main()
