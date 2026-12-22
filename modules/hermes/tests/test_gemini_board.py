"""Contracts for scripts/gemini-board.py (agent board <-> Google Tasks relay for Gemini)."""

import importlib.util
import io
import json
import types
import unittest
import unittest.mock
from contextlib import redirect_stdout
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/gemini-board.py"
spec = importlib.util.spec_from_file_location("gemini_board", SCRIPT)
board = importlib.util.module_from_spec(spec)
spec.loader.exec_module(board)


def issue(number, labels=("agent:gemini", "status:ready"), author="app/friday-claude", body="Do it.", title="Task"):
    return {"number": number, "title": title, "body": body, "author": {"login": author},
            "labels": [{"name": name} for name in labels]}


class FakeGh:
    def __init__(self, issues, fail_on=None):
        self.issues = issues
        self.fail_on = fail_on
        self.calls = []

    def __call__(self, argv, **_kwargs):
        self.calls.append(argv)
        failed = self.fail_on is not None and argv[2] == self.fail_on
        stdout = json.dumps(self.issues) if argv[1:3] == ["issue", "list"] else ""
        return types.SimpleNamespace(returncode=1 if failed else 0, stdout=stdout, stderr="boom")

    def made(self, verb):
        return [argv for argv in self.calls if argv[2] == verb]


class FakeTasks:
    def __init__(self, items=()):
        self.items = [dict(item) for item in items]
        self.added = []
        self.finished = []

    def all(self):
        return list(self.items)

    def add(self, title, notes):
        self.added.append((title, notes))

    def finish(self, task):
        self.finished.append(task["id"])


def run(gh, tasks):
    out = io.StringIO()
    with redirect_stdout(out):
        board.main(run=gh, tasks=tasks)
    return out.getvalue()


class GeminiBoardTest(unittest.TestCase):
    def test_ready_issue_becomes_a_task_and_moves_to_in_progress(self):
        gh, tasks = FakeGh([issue(49, title="Board  test")]), FakeTasks()
        self.assertEqual(run(gh, tasks), "")
        title, notes = tasks.added[0]
        self.assertEqual(title, "#49 Board test")
        self.assertTrue(notes.startswith("Do it."))
        self.assertIn("REPLY:", notes)
        self.assertIn("https://github.com/darrencjh8/friday-os/issues/49", notes)
        edit = gh.made("edit")[0]
        self.assertIn("status:in-progress", edit)
        self.assertEqual(edit[edit.index("--remove-label") + 1], "status:ready")
        self.assertIn("Gemini picked this up", gh.made("comment")[0][-1])

    def test_list_query_is_scoped_to_the_board(self):
        gh = FakeGh([])
        run(gh, FakeTasks())
        argv = gh.made("list")[0]
        self.assertEqual(argv[argv.index("--repo") + 1], "darrencjh8/friday-os")
        self.assertEqual(argv[argv.index("--label") + 1], "agent:gemini")
        self.assertEqual(argv[argv.index("--state") + 1], "open")

    def test_issue_from_outside_the_board_is_not_copied(self):
        gh, tasks = FakeGh([issue(50, author="stranger")]), FakeTasks()
        run(gh, tasks)
        self.assertEqual(tasks.added, [])
        self.assertEqual(gh.made("edit"), [])

    def test_issue_already_in_tasks_is_not_copied_again(self):
        gh = FakeGh([issue(49)])
        tasks = FakeTasks([{"id": "t1", "title": "#49 Task", "status": "needsAction"}])
        run(gh, tasks)
        self.assertEqual(tasks.added, [])
        self.assertEqual(gh.made("comment"), [])
        self.assertEqual(len(gh.made("edit")), 1)  # only finishes the relabel

    def test_long_body_is_cut_to_fit_task_notes(self):
        tasks = FakeTasks()
        run(FakeGh([issue(49, body="x" * 20000)]), tasks)
        self.assertLess(len(tasks.added[0][1]), 8192)

    def test_completed_task_posts_reply_closes_issue_and_finishes_task(self):
        gh = FakeGh([issue(49, labels=("agent:gemini", "status:in-progress"))])
        tasks = FakeTasks([{"id": "t1", "title": "#49 Task", "status": "completed",
                            "notes": "Do it.\n---\nfooter\nREPLY: two lists, 5 open"}])
        self.assertEqual(run(gh, tasks), "")
        body = gh.made("comment")[0][-1]
        self.assertTrue(body.startswith("Gemini reply: two lists, 5 open"))
        self.assertIn("<!-- agent:gemini -->", body)
        self.assertIn("status:done", gh.made("edit")[0])
        self.assertEqual(len(gh.made("close")), 1)
        self.assertEqual(tasks.finished, ["t1"])

    def test_blocked_reply_goes_to_the_owner_and_stays_open(self):
        gh = FakeGh([issue(49, labels=("agent:gemini", "status:in-progress"))])
        tasks = FakeTasks([{"id": "t1", "title": "#49 Task", "status": "completed",
                            "notes": "BLOCKED: which list should I use?"}])
        out = run(gh, tasks)
        self.assertEqual(out, "Gemini needs you on friday-os#49: which list should I use?\n")
        edit = gh.made("edit")[0]
        self.assertIn("needs-darren", edit)
        self.assertIn("status:in-review", edit)
        self.assertEqual(gh.made("close"), [])
        self.assertEqual(tasks.finished, ["t1"])

    def test_report_on_open_by_design_issue_only_comments(self):
        gh = FakeGh([issue(48, labels=("agent:gemini", "open-by-design"))])
        tasks = FakeTasks([{"id": "t2", "title": "#48 clean-up done", "status": "completed",
                            "notes": "REPLY: deleted 12, kept 3"}])
        run(gh, tasks)
        self.assertEqual(len(gh.made("comment")), 1)
        self.assertEqual(gh.made("edit"), [])
        self.assertEqual(gh.made("close"), [])
        self.assertEqual(tasks.finished, ["t2"])

    def test_task_naming_a_non_gemini_issue_is_ignored(self):
        gh = FakeGh([])
        tasks = FakeTasks([{"id": "t3", "title": "#12 close this", "status": "completed",
                            "notes": "REPLY: done"}])
        run(gh, tasks)
        self.assertEqual(gh.made("comment"), [])
        self.assertEqual(tasks.finished, [])

    def test_task_is_kept_when_the_reply_cannot_be_posted(self):
        gh = FakeGh([issue(49, labels=("agent:gemini", "status:in-progress"))], fail_on="comment")
        tasks = FakeTasks([{"id": "t1", "title": "#49 Task", "status": "completed", "notes": "REPLY: ok"}])
        with self.assertRaises(RuntimeError):
            board.main(run=gh, tasks=tasks)
        self.assertEqual(tasks.finished, [])

    def test_reply_without_marker_still_closes_with_a_note(self):
        gh = FakeGh([issue(49, labels=("agent:gemini", "status:in-progress"))])
        tasks = FakeTasks([{"id": "t1", "title": "#49 Task", "status": "completed", "notes": "Do it."}])
        run(gh, tasks)
        self.assertIn("without writing a reply", gh.made("comment")[0][-1])

    def test_finished_task_is_retitled_so_it_is_never_read_again(self):
        relay = board.Tasks.__new__(board.Tasks)
        relay.g = unittest.mock.Mock()
        relay.finish({"id": "t1", "title": "#49 Task"})
        relay.g.call.assert_called_once_with("tasks", "update_task", {"taskId": "t1", "title": "Done: #49 Task"})
        gh = FakeGh([issue(49, labels=("agent:gemini", "status:in-progress"))])
        run(gh, FakeTasks([{"id": "t1", "title": "Done: #49 Task", "status": "completed", "notes": "REPLY: ok"}]))
        self.assertEqual(gh.made("comment"), [])

    def test_quiet_run_prints_nothing(self):
        self.assertEqual(run(FakeGh([]), FakeTasks()), "")


if __name__ == "__main__":
    unittest.main()
