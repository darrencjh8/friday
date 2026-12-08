"""Contracts for scripts/opencode-board.py (agent board <-> laptop opencode relay).

Mirrors test_gemini_board.py: the bridge copies task text to opencode sessions
and opencode replies back to the issue. Production values travel only in the
opencode session prompt (owner's laptop, authenticated); issue comments carry
pointers and PII-gated replies, never raw values.
"""

import importlib.util
import io
import json
import types
import unittest
from contextlib import redirect_stdout
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/opencode-board.py"
spec = importlib.util.spec_from_file_location("opencode_board", SCRIPT)
board = importlib.util.module_from_spec(spec)
spec.loader.exec_module(board)


def issue(number, labels=("agent:opencode", "status:ready"), author="app/friday-claude",
          body="Do it.", title="Task"):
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


class FakeSessions:
    """Stands in for the laptop opencode server: {session_id: (reply, done)}."""

    def __init__(self, states=None):
        self.states = dict(states or {})
        self.started = []
        self.counter = 0

    def start(self, repo, task):
        self.counter += 1
        session_id = f"ses_{self.counter}"
        self.states[session_id] = ("", False)
        self.started.append((repo, task))
        return session_id

    def read(self, session_id):
        return self.states.get(session_id, ("", False))


def run(gh, sessions, files=None, fetch=None):
    out = io.StringIO()
    with redirect_stdout(out):
        board.main(run=gh, sessions=sessions,
                   state=dict(files) if files is not None else {}, fetch=fetch)
    return out.getvalue()


class OpencodeBoardTest(unittest.TestCase):
    def test_ready_issue_starts_session_and_moves_to_in_progress(self):
        gh, sessions = FakeGh([issue(7, title="Fix  test")]), FakeSessions()
        self.assertEqual(run(gh, sessions), "")
        repo, task = sessions.started[0]
        self.assertEqual(repo, "friday")
        self.assertIn("Fix test", task)
        self.assertIn("<!-- agent:opencode -->", task)
        self.assertIn("Opencode picked this up", gh.made("comment")[0][-1])
        edit = gh.made("edit")[0]
        self.assertIn("status:in-progress", edit)
        self.assertEqual(edit[edit.index("--remove-label") + 1], "status:ready")

    def test_repo_trailer_selects_checkout(self):
        gh = FakeGh([issue(7, body="Do it.\nrepo: codex-router")])
        sessions = FakeSessions()
        run(gh, sessions)
        self.assertEqual(sessions.started[0][0], "codex-router")

    def test_absolute_path_repo_is_rejected_to_default(self):
        gh = FakeGh([issue(7, body="Do it.\nrepo: /etc/passwd")])
        sessions = FakeSessions()
        run(gh, sessions)
        self.assertEqual(sessions.started[0][0], "friday")

    def test_issue_from_outside_the_board_is_not_started(self):
        gh, sessions = FakeGh([issue(8, author="stranger")]), FakeSessions()
        run(gh, sessions)
        self.assertEqual(sessions.started, [])
        self.assertEqual(gh.made("edit"), [])

    def test_done_session_posts_gated_reply_and_closes(self):
        gh = FakeGh([issue(7, labels=("agent:opencode", "status:in-progress"))])
        sessions = FakeSessions({"ses_1": ("fixed the null check, tests green", True)})
        self.assertEqual(run(gh, sessions, files={"7": "ses_1"}), "")
        body = gh.made("comment")[0][-1]
        self.assertTrue(body.startswith("Opencode reply: fixed the null check"))
        self.assertIn("<!-- agent:opencode -->", body)
        self.assertIn("status:done", gh.made("edit")[0])
        self.assertEqual(len(gh.made("close")), 1)

    def test_reply_with_personal_details_is_withheld(self):
        gh = FakeGh([issue(7, labels=("agent:opencode", "status:in-progress"))])
        sessions = FakeSessions({"ses_1": ("called +65 8123 4567 about the bill", True)})
        out = run(gh, sessions, files={"7": "ses_1"})
        body = gh.made("comment")[0][-1]
        self.assertIn("withheld", body)
        self.assertNotIn("8123", body)
        self.assertEqual(gh.made("close"), [])
        self.assertIn("friday-persona#7", out)

    def test_bundle_goes_to_session_prompt_not_the_issue(self):
        gh = FakeGh([issue(7, body="Check balances.\nprod-data: actual-balances")])
        sessions = FakeSessions()
        run(gh, sessions, fetch=lambda: {"lines": ["prod-data-line"]})
        _, task = sessions.started[0]
        self.assertIn("prod-data-line", task)
        for argv in gh.made("comment"):
            self.assertNotIn("prod-data-line", argv[-1])

    def test_oversize_bundle_trims_lists_instead_of_dying(self):
        big = {"cron": [{"name": f"job-{i:03d}", "enabled": True} for i in range(200)]}
        self.assertLess(len(json.dumps(big)), 60000)  # guard: fixture really is big
        bundle = board.build_bundle(["cron"], fetch=lambda: big)
        text = json.dumps(bundle)
        self.assertLessEqual(len(text), board.BUNDLE_MAX)
        self.assertIn("trimmed to 5 of 200", text)

    def test_session_kept_when_the_reply_cannot_be_posted(self):
        gh = FakeGh([issue(7, labels=("agent:opencode", "status:in-progress"))], fail_on="comment")
        sessions = FakeSessions({"ses_1": ("done", True)})
        state = {"7": "ses_1"}
        with self.assertRaises(RuntimeError):
            board.main(run=gh, sessions=sessions, state=state)
        self.assertEqual(state.get("7"), "ses_1")

    def test_quiet_run_prints_nothing(self):
        self.assertEqual(run(FakeGh([]), FakeSessions()), "")


if __name__ == "__main__":
    unittest.main()
