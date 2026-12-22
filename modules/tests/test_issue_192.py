"""Seeded cron jobs date every Google Task they create (issue #192).

The proactive-tick prompt used to date a task only when the email stated the
date, so most mail-derived to-dos were created with no due date and never
showed in the calendar. wiki-due-reminders already dates every task it creates;
the second test pins that so a later change cannot silently un-date that path.
"""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SEED = Path(__file__).resolve().parents[2] / "modules" / "hermes" / "50-seed-defaults"
HELPER = Path(__file__).resolve().parents[2] / "modules" / "hermes" / "scripts" / "wiki-reminder-tasks.py"
BLOCK_MARKER = "# Seed proactive-tick cron job"


def proactive_tick_block() -> str:
    """Return the proactive-tick seeding block exactly as the image runs it."""
    text = SEED.read_text(encoding="utf-8")
    start = text.index("python3 <<'PYEOF' || true\n", text.index(BLOCK_MARKER))
    start += len("python3 <<'PYEOF' || true\n")
    code = text[start:text.index("\nPYEOF", start)]
    return code


def seed_proactive_tick(jobs_path: Path) -> subprocess.CompletedProcess:
    """Run the seeding block against a throwaway jobs file."""
    block = proactive_tick_block().replace(
        "/opt/data/cron/jobs.json", str(jobs_path))
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin")}
    return subprocess.run([sys.executable, "-c", block],
                          env=env, text=True, capture_output=True)


def seeded_prompt(jobs_path: Path) -> str:
    data = json.loads(jobs_path.read_text(encoding="utf-8"))
    jobs = data.get("jobs", []) if isinstance(data, dict) else data
    job = next(j for j in jobs if j.get("name") == "proactive-tick")
    return job["prompt"]


class TestIssue192(unittest.TestCase):
    def test_proactive_tick_dates_every_created_task(self):
        with tempfile.TemporaryDirectory() as tmp:
            jobs_path = Path(tmp) / "jobs.json"
            jobs_path.write_text(json.dumps({"jobs": []}))
            result = seed_proactive_tick(jobs_path)
            self.assertEqual(result.returncode, 0, result.stderr)
            prompt = seeded_prompt(jobs_path)
        track = next(
            line for line in prompt.splitlines()
            if line.startswith("4. Track:"))
        self.assertIn("entities/friday-agent.md", track)
        self.assertIn("`scheduledDate` set to the due date", track)
        # The old rule dated a task only when the email stated a date;
        # that is what left most tasks undated.
        self.assertNotIn("only when the email states the date", prompt)
        # Mail without a stated due date gets no task (it stays in Gmail),
        # so there is no `Today:` fallback; `Today:` only resolves
        # relative dates.
        self.assertIn("Today:", track)
        self.assertIn("no stated due date", track)
        self.assertNotIn("otherwise use the `Today:` date", track)

    def test_wiki_due_reminders_helper_always_dates_tasks(self):
        spec = importlib.util.spec_from_file_location("wiki_reminder_tasks", HELPER)
        helper = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(helper)
        with mock.patch.object(helper, "task_list", lambda: "Planned"), \
                mock.patch.object(helper.google_mcp, "list_id", lambda title: "L"), \
                mock.patch.object(helper.google_mcp, "call") as call:
            helper.create_task("Pay card bill", "note", "2027-01-05")
        self.assertEqual(call.call_args.args[:2], ("tasks", "create_task"))
        self.assertEqual(call.call_args.args[2]["scheduledDate"], "2027-01-05")


if __name__ == "__main__":
    unittest.main()
