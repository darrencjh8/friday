"""The monthly cron deletes completed Google Tasks (issue #129).

A completed wiki reminder dated today or later is kept: the daily reminder
job dedups on its marker and would otherwise create it again.
"""

import contextlib
import datetime
import importlib.util
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERMES = Path(__file__).resolve().parents[1] / "hermes"
SCRIPTS = HERMES / "scripts"
SEED = HERMES / "50-seed-defaults"
sys.path.insert(0, str(SCRIPTS))
import google_mcp  # noqa: E402

TODAY = datetime.date(2026, 11, 1)


def load_clear():
    spec = importlib.util.spec_from_file_location("gtasks_clear", SCRIPTS / "gtasks-clear-completed.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def seed_block():
    text = SEED.read_text(encoding="utf-8")
    start = text.index("python3 <<'PYEOF' || true\n", text.index("# Seed gtasks-clear-completed"))
    start += len("python3 <<'PYEOF' || true\n")
    return text[start:text.index("\nPYEOF", start)]


def run(lists, refuse=None):
    """Run the cron over {list id: tasks}; return (deleted ids, calls, stdout)."""
    calls = []

    def call(server, tool, args=None, endpoint="v1self"):
        calls.append((tool, args, endpoint))
        if tool == "list_task_lists":
            return {"taskLists": [{"id": i, "title": i} for i in lists]}
        if tool == "list_tasks":
            return {"tasks": lists[args["filter"]["taskListId"]]}
        if refuse:
            raise refuse
        return {}

    out = io.StringIO()
    with mock.patch.object(google_mcp, "call", call), contextlib.redirect_stdout(out):
        load_clear().main(today=TODAY)
    return [args["taskId"] for tool, args, _ in calls if tool == "delete_task"], calls, out.getvalue()


def done(task_id, **extra):
    return {"id": task_id, "completed": True, **extra}


def marker(date):
    return "Pay it\nwiki-reminder-marker:bill:card:%s" % date


class DeleteCompletedTest(unittest.TestCase):
    def test_deletes_completed_tasks_of_every_list_and_keeps_open_ones(self):
        deleted, calls, out = run({"A": [done("a1"), {"id": "open"}], "B": [done("b1")]})
        self.assertEqual(deleted, ["a1", "b1"])
        self.assertEqual(out, "")
        self.assertEqual({args["filter"]["state"] for tool, args, _ in calls if tool == "list_tasks"}, {"ALL"})
        self.assertEqual({endpoint for tool, _, endpoint in calls if tool == "delete_task"}, {"v1"})

    def test_keeps_completed_reminder_dated_today_or_later(self):
        deleted, _, _ = run({"L": [done("past", description=marker("2026-10-31")),
                                   done("today", description=marker("2026-11-01")),
                                   done("later", description=marker("2026-12-05")),
                                   done("bad", description=marker("someday"))]})
        self.assertEqual(deleted, ["past"])

    def test_keeps_completed_parent_with_open_subtask(self):
        self.assertEqual(run({"L": [done("parent"), {"id": "child", "parentTaskId": "parent"}]})[0], [])

    def test_keeps_completed_parent_of_kept_reminder(self):
        self.assertEqual(run({"L": [done("parent"), done("child", parentTaskId="parent",
                                                         description=marker("2026-12-05"))]})[0], [])

    def test_asks_the_user_once_when_google_wants_approval(self):
        deleted, _, out = run({"L": [done("a"), done("b")]}, refuse=google_mcp.NeedsApproval("x"))
        self.assertEqual(deleted, ["a"])  # tried once, then stopped
        self.assertTrue(out.startswith("2 completed Google Tasks"))
        self.assertEqual(len(out.splitlines()), 1)

    def test_other_errors_fail_the_run(self):
        with self.assertRaises(RuntimeError):
            run({"L": [done("a")]}, refuse=RuntimeError("boom"))


class SeedTest(unittest.TestCase):
    def test_seeds_monthly_no_agent_job_and_keeps_dashboard_edits(self):
        with tempfile.TemporaryDirectory() as tmp:
            jobs = Path(tmp) / "jobs.json"
            block = seed_block().replace("/opt/data/cron/jobs.json", str(jobs))
            subprocess.run([sys.executable, "-c", block], check=True, capture_output=True)
            job = json.loads(jobs.read_text())["jobs"][0]
            self.assertEqual((job["name"], job["script"], job["no_agent"], job["schedule"]["expr"], job["deliver"]),
                             ("gtasks-clear-completed", "gtasks-clear-completed.py", True, "0 7 1 * *", "dots"))
            self.assertIs(job["attach_to_session"], True)
            data = json.loads(jobs.read_text())
            data["jobs"][0]["enabled"] = False
            data["jobs"][0]["script"] = "old.py"
            data["jobs"][0]["attach_to_session"] = False
            jobs.write_text(json.dumps(data))
            subprocess.run([sys.executable, "-c", block], check=True, capture_output=True)
            jobs_after = json.loads(jobs.read_text())["jobs"]
            self.assertEqual(len(jobs_after), 1)
            self.assertFalse(jobs_after[0]["enabled"])
            self.assertEqual(jobs_after[0]["script"], "gtasks-clear-completed.py")
            self.assertIs(jobs_after[0]["attach_to_session"], True)


if __name__ == "__main__":
    unittest.main()
