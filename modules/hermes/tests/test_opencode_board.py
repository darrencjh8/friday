"""Contracts for scripts/opencode-board.py (agent board <-> laptop opencode relay).

Mirrors test_gemini_board.py: the bridge copies task text to opencode sessions
and opencode replies back to the issue. Production values travel only in the
opencode session prompt (owner's laptop, authenticated); issue comments carry
pointers and PII-gated replies, never raw values.
"""

import datetime
import importlib.util
import io
import json
import os
import re
import types
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/opencode-board.py"
spec = importlib.util.spec_from_file_location("opencode_board", SCRIPT)
board = importlib.util.module_from_spec(spec)
spec.loader.exec_module(board)


def issue(number, labels=("agent:opencode", "status:ready"), author="app/friday-claude",
          body="Do it.", title="Task"):
    return {"number": number, "title": title, "body": body, "author": {"login": author},
            "labels": [{"name": name} for name in labels]}


class FakeGh:
    def __init__(self, issues, fail_on=None, api=None):
        self.issues = issues
        self.fail_on = fail_on
        self.api = api or {}
        self.calls = []
        self.envs = []

    def __call__(self, argv, **kwargs):
        self.calls.append(argv)
        self.envs.append(kwargs.get("env"))
        failed = self.fail_on is not None and argv[2] == self.fail_on
        if argv[1] == "api" and not failed:
            for needle, payload in sorted(self.api.items(), key=lambda kv: -len(kv[0])):
                if needle in argv[2]:
                    return types.SimpleNamespace(returncode=0, stdout=json.dumps(payload), stderr="")
            return types.SimpleNamespace(returncode=0, stdout="null", stderr="")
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


def run(gh, sessions, files=None, fetch=None, mint=lambda: None):
    out = io.StringIO()
    with redirect_stdout(out):
        board.main(run=gh, sessions=sessions,
                   state=dict(files) if files is not None else {}, fetch=fetch, mint=mint)
    return out.getvalue()


class OpencodeBoardTest(unittest.TestCase):
    def test_ready_issue_starts_session_and_moves_to_in_progress(self):
        gh, sessions = FakeGh([issue(7, title="Fix  test")]), FakeSessions()
        self.assertEqual(run(gh, sessions), "")
        repo, task = sessions.started[0]
        self.assertEqual(repo, "friday")
        self.assertIn("Fix test", task)
        self.assertIn("<!-- agent:opencode -->", task)
        self.assertIn("hermes-wiki", task)
        self.assertIn("index.md", task)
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

    def test_reply_keeps_evidence_above_the_reply_marker(self):
        # Opencode writes the evidence first and the short REPLY: summary last.
        # Relaying only the text after the marker dropped the evidence the
        # board (and Muse) then demanded again, which cost a whole fresh
        # session per reopen on #151.
        gh = FakeGh([issue(7, labels=("agent:opencode", "status:in-progress"))])
        text = "| Mirror | drift |\n| SRS | true |\n\nREPLY: all mirrors reported"
        sessions = FakeSessions({"ses_1": (text, True)})
        run(gh, sessions, files={"7": "ses_1"})
        body = gh.made("comment")[0][-1]
        self.assertIn("| SRS | true |", body)
        self.assertIn("all mirrors reported", body)
        self.assertNotIn("REPLY:", body)

    def test_reply_with_personal_details_is_withheld(self):
        gh = FakeGh([issue(7, labels=("agent:opencode", "status:in-progress"))])
        sessions = FakeSessions({"ses_1": ("called +65 8123 4567 about the bill", True)})
        out = run(gh, sessions, files={"7": "ses_1"})
        body = gh.made("comment")[0][-1]
        self.assertIn("withheld", body)
        self.assertNotIn("8123", body)
        self.assertEqual(gh.made("close"), [])
        self.assertIn("friday-persona#7", out)

    def test_done_reply_clears_mapping(self):
        gh = FakeGh([issue(7, labels=("agent:opencode", "status:in-progress"))])
        sessions = FakeSessions({"ses_1": ("fixed it, tests green", True)})
        state = {"7": "ses_1"}
        with redirect_stdout(io.StringIO()):
            board.main(run=gh, sessions=sessions, state=state, mint=lambda: None)
        self.assertEqual(state, {})
        self.assertIn("status:done", gh.made("edit")[0])
        self.assertEqual(len(gh.made("close")), 1)

    def test_blocked_reply_stays_open_escalates_and_clears(self):
        gh = FakeGh([issue(7, labels=("agent:opencode", "status:in-progress"))])
        sessions = FakeSessions({"ses_1": ("BLOCKED: no route to host", True)})
        state = {"7": "ses_1"}
        with redirect_stdout(io.StringIO()) as out:
            board.main(run=gh, sessions=sessions, state=state, mint=lambda: None)
        self.assertEqual(state, {})
        body = gh.made("comment")[0][-1]
        self.assertIn("Opencode blocked", body)
        self.assertIn("no route to host", body)
        self.assertEqual(gh.made("close"), [])
        edit = gh.made("edit")[0]
        self.assertIn("needs-darren", edit)
        self.assertIn("status:in-review", edit)
        self.assertIn("friday-persona#7", out.getvalue())

    def test_session_task_routes_code_changes_to_dev_loop(self):
        task = board.session_task({"number": 7, "title": "Fix it", "body": "Do it."}, {})
        self.assertIn("dev-loop", task)
        self.assertIn("self-review", task)

    def test_stale_done_mapping_discards_and_starts_fresh(self):
        # The #151 loop: mapping points at a long-done session while the
        # issue was reopened to ready. The stale reply must not be reposted;
        # the mapping is dropped and a fresh session starts with the current
        # body in the same run.
        gh = FakeGh([issue(7, labels=("agent:opencode", "status:ready"))])
        sessions = FakeSessions({"ses_0": ("old reply", True)})
        state = {"7": "ses_0"}
        with redirect_stdout(io.StringIO()):
            board.main(run=gh, sessions=sessions, state=state, mint=lambda: None)
        self.assertEqual(state, {"7": {"session": "ses_1", "started": state["7"]["started"], "alerted": False}})
        self.assertEqual(len(sessions.started), 1)
        for argv in gh.made("comment"):
            self.assertNotIn("old reply", argv[-1])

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
        self.assertEqual(state.get("7", {}).get("session"), "ses_1")

    def test_quiet_run_prints_nothing(self):
        self.assertEqual(run(FakeGh([]), FakeSessions()), "")

    def test_bot_token_reaches_gh_calls(self):
        gh = FakeGh([issue(7)])
        run(gh, FakeSessions(), mint=lambda: "ghs_fake")
        self.assertTrue(gh.envs)
        self.assertTrue(all(env and env.get("GH_TOKEN") == "ghs_fake" for env in gh.envs))

    def test_no_token_means_ambient_auth(self):
        gh = FakeGh([issue(7)])
        run(gh, FakeSessions(), mint=lambda: None)
        self.assertTrue(all(env is None for env in gh.envs))

    def test_configured_but_failing_mint_aborts_loudly(self):
        def mint():
            raise RuntimeError("opencode-bot-token.sh failed: boom")
        with self.assertRaises(RuntimeError):
            board.main(run=FakeGh([]), sessions=FakeSessions(),
                       state={}, mint=mint)

    @patch.dict(os.environ, {"OPENCODE_BOT_APP_ID": "",
                             "OPENCODE_BOT_INSTALLATION_ID": "",
                             "OPENCODE_BOT_PRIVATE_KEY": "",
                             "OPENCODE_BOT_KEY_FILE": "",
                             "OPENCODE_BOT_ENV_FILE": "/nonexistent-bot-env"},
                clear=False)
    def test_mint_returns_none_when_nothing_configured(self):
        self.assertIsNone(board.mint_bot_token())

    @patch.dict(os.environ, {"OPENCODE_BOT_APP_ID": "1000001",
                             "OPENCODE_BOT_INSTALLATION_ID": "2000002",
                             "OPENCODE_BOT_PRIVATE_KEY": "not-a-key",
                             "OPENCODE_BOT_KEY_FILE": "",
                             "OPENCODE_BOT_ENV_FILE": "/nonexistent-bot-env"},
                clear=False)
    def test_mint_raises_when_configured_but_broken(self):
        with self.assertRaises(RuntimeError):
            board.mint_bot_token()

    def test_review_issue_stands_down_when_head_already_reviewed(self):
        body = "Review please.\nhttps://github.com/darrencjh8/friday/pull/450"
        gh = FakeGh([issue(9, body=body)],
                    api={"pulls/450": "abc123",
                         "pulls/450/reviews": [{"state": "APPROVED", "commit_id": "abc123"}]})
        sessions = FakeSessions()
        self.assertEqual(run(gh, sessions), "")
        self.assertEqual(sessions.started, [])
        comment = gh.made("comment")[0][-1]
        self.assertIn("stood down", comment)
        self.assertIn("abc123", comment)
        self.assertIn("status:done", gh.made("edit")[0])
        self.assertEqual(len(gh.made("close")), 1)

    def test_review_issue_starts_when_head_has_no_review(self):
        body = "Review please.\nhttps://github.com/darrencjh8/friday/pull/450"
        gh = FakeGh([issue(9, body=body)],
                    api={"pulls/450/reviews": [{"state": "COMMENTED", "commit_id": "abc123"}]})
        sessions = FakeSessions()
        run(gh, sessions)
        self.assertEqual(len(sessions.started), 1)

    def test_stale_review_on_old_head_does_not_block(self):
        body = "Review please.\nhttps://github.com/darrencjh8/friday/pull/450"
        gh = FakeGh([issue(9, body=body)],
                    api={"pulls/450": "newhead",
                         "pulls/450/reviews": [{"state": "APPROVED", "commit_id": "oldhead"}]})
        sessions = FakeSessions()
        run(gh, sessions)
        self.assertEqual(len(sessions.started), 1)

    def test_approval_line_passes_through_verbatim_with_linked_pr(self):
        body = "Review please.\nhttps://github.com/darrencjh8/friday/pull/450"
        gh = FakeGh([issue(9, labels=("agent:opencode", "status:in-progress"), body=body)])
        sessions = FakeSessions({"ses_1": ("looks good, tests green\nOpencode approved at " + "a" * 40, True)})
        run(gh, sessions, files={"9": "ses_1"})
        comment = gh.made("comment")[0][-1]
        self.assertIn("Opencode approved at " + "a" * 40, comment)
        self.assertIn("status:done", gh.made("edit")[0])

    def test_empty_reply_stays_open(self):
        gh = FakeGh([issue(7, labels=("agent:opencode", "status:in-progress"))])
        sessions = FakeSessions({"ses_1": ("", True)})
        state = {"7": {"session": "ses_1", "started": "2026-12-08T00:00:00+00:00", "alerted": False}}
        with redirect_stdout(io.StringIO()) as out:
            board.main(run=gh, sessions=sessions, state=state, mint=lambda: None,
                       notify=lambda text: None)
        self.assertEqual(state, {})
        body = gh.made("comment")[0][-1]
        self.assertIn("empty", body)
        self.assertEqual(gh.made("close"), [])
        self.assertEqual([e for e in gh.made("edit") if "status:done" in e], [])
        self.assertIn("friday-persona#7", out.getvalue())

    def test_whitespace_only_reply_stays_open(self):
        gh = FakeGh([issue(7, labels=("agent:opencode", "status:in-progress"))])
        sessions = FakeSessions({"ses_1": ("  \n  ", True)})
        state = {"7": {"session": "ses_1", "started": "2026-12-08T00:00:00+00:00", "alerted": False}}
        with redirect_stdout(io.StringIO()):
            board.main(run=gh, sessions=sessions, state=state, mint=lambda: None,
                       notify=lambda text: None)
        self.assertEqual(state, {})
        self.assertEqual(gh.made("close"), [])

    def test_approval_line_dropped_without_linked_pr(self):
        gh = FakeGh([issue(9, labels=("agent:opencode", "status:in-progress"))])
        sessions = FakeSessions({"ses_1": ("fine\nOpencode approved at " + "b" * 40, True)})
        run(gh, sessions, files={"9": "ses_1"})
        comment = gh.made("comment")[0][-1]
        self.assertNotIn("Opencode approved at", comment)
        self.assertIn("dropped", comment)
        self.assertIn("status:done", gh.made("edit")[0])
        self.assertEqual(len(gh.made("close")), 1)

    def test_stuck_session_alerts_once_with_metadata_only(self):
        old = (datetime.datetime.now(datetime.timezone.utc)
            - datetime.timedelta(minutes=200)).isoformat()
        gh = FakeGh([issue(7, labels=("agent:opencode", "status:in-progress"))])
        sessions = FakeSessions({"ses_1": ("", False)})
        state = {"7": {"session": "ses_1", "started": old, "alerted": False}}
        notified = []
        with redirect_stdout(io.StringIO()) as out:
            board.main(run=gh, sessions=sessions, state=state, mint=lambda: None,
                       notify=notified.append)
        self.assertEqual(len(notified), 1)
        # Exact shape: metadata only. A reply mentioning the prod bundle
        # would fail this match, so a leak cannot slip through a substring
        # check.
        self.assertRegex(notified[0],
                         r"^Opencode session stuck on friday-persona#7: "
                         r"session ses_1 started \d+ min ago with no reply\.$")
        self.assertTrue(state["7"]["alerted"])
        self.assertIn("friday-persona#7", out.getvalue())
        self.assertEqual(gh.made("comment"), [])
        self.assertEqual(gh.made("close"), [])

    def test_stuck_alert_does_not_repeat(self):
        old = (datetime.datetime.now(datetime.timezone.utc)
            - datetime.timedelta(minutes=200)).isoformat()
        gh = FakeGh([issue(7, labels=("agent:opencode", "status:in-progress"))])
        sessions = FakeSessions({"ses_1": ("", False)})
        state = {"7": {"session": "ses_1", "started": old, "alerted": True}}
        notified = []
        with redirect_stdout(io.StringIO()):
            board.main(run=gh, sessions=sessions, state=state, mint=lambda: None,
                       notify=notified.append)
        self.assertEqual(notified, [])

    def test_fresh_session_is_quiet(self):
        recent = (datetime.datetime.now(datetime.timezone.utc)
            - datetime.timedelta(minutes=5)).isoformat()
        gh = FakeGh([issue(7, labels=("agent:opencode", "status:in-progress"))])
        sessions = FakeSessions({"ses_1": ("", False)})
        state = {"7": {"session": "ses_1", "started": recent, "alerted": False}}
        notified = []
        with redirect_stdout(io.StringIO()) as out:
            board.main(run=gh, sessions=sessions, state=state, mint=lambda: None,
                       notify=notified.append)
        self.assertEqual(notified, [])
        self.assertEqual(out.getvalue(), "")
        self.assertFalse(state["7"]["alerted"])

    def test_legacy_string_mapping_migrates_without_alert(self):
        gh = FakeGh([issue(7, labels=("agent:opencode", "status:in-progress"))])
        sessions = FakeSessions({"ses_1": ("", False)})
        state = {"7": "ses_1"}
        notified = []
        with redirect_stdout(io.StringIO()):
            board.main(run=gh, sessions=sessions, state=state, mint=lambda: None,
                       notify=notified.append)
        self.assertEqual(notified, [])
        self.assertEqual(state["7"]["session"], "ses_1")
        self.assertFalse(state["7"]["alerted"])

    def test_done_session_needs_no_watch_alert(self):
        gh = FakeGh([issue(7, labels=("agent:opencode", "status:in-progress"))])
        sessions = FakeSessions({"ses_1": ("all good", True)})
        old = (datetime.datetime.now(datetime.timezone.utc)
            - datetime.timedelta(minutes=200)).isoformat()
        state = {"7": {"session": "ses_1", "started": old, "alerted": False}}
        notified = []
        with redirect_stdout(io.StringIO()):
            board.main(run=gh, sessions=sessions, state=state, mint=lambda: None,
                       notify=notified.append)
        self.assertEqual(notified, [])
        self.assertEqual(state, {})


    def test_webhook_notify_posts_v2_signed_message(self):
        calls = {}

        class FakeResponse:
            status = 200

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        def fake_urlopen(request, timeout=None):
            calls["url"] = request.full_url
            calls["headers"] = dict(request.header_items())
            calls["body"] = request.data
            return FakeResponse()

        with patch.dict(os.environ, {"NOTIFY_URL": "http://127.0.0.1:1/hook",
                                     "HERMES_WEBHOOK_SECRET": "s3cret",
                                     "HERMES_HOME": "/nonexistent",
                                     "HOME": "/nonexistent"}):
            with patch.object(board.urllib.request, "urlopen", fake_urlopen):
                board.webhook_notify("hello")
        lowered = {key.lower(): value for key, value in calls["headers"].items()}
        self.assertEqual(calls["url"], "http://127.0.0.1:1/hook")
        self.assertEqual(calls["body"], b'{"message": "hello"}')
        self.assertIn("x-webhook-signature", lowered)
        self.assertIn("x-webhook-timestamp", lowered)
        self.assertIn("x-webhook-signature-v2", lowered)

    def test_unparseable_started_is_reset_not_silent(self):
        gh = FakeGh([issue(7, labels=("agent:opencode", "status:in-progress"))])
        sessions = FakeSessions({"ses_1": ("", False)})
        state = {"7": {"session": "ses_1", "started": "not-a-date", "alerted": False}}
        notified = []
        with redirect_stdout(io.StringIO()):
            board.main(run=gh, sessions=sessions, state=state, mint=lambda: None,
                       notify=notified.append)
        self.assertEqual(notified, [])
        started = state["7"]["started"]
        datetime.datetime.fromisoformat(started)  # must be a valid timestamp now
        self.assertNotEqual(started, "not-a-date")


    def test_stuck_threshold_defaults_and_rejects_garbage(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("OPENCODE_BOARD_STUCK_MINUTES", None)
            self.assertEqual(board._stuck_after_minutes(), 90)
        with patch.dict(os.environ, {"OPENCODE_BOARD_STUCK_MINUTES": "abc"}):
            self.assertEqual(board._stuck_after_minutes(), 90)
        with patch.dict(os.environ, {"OPENCODE_BOARD_STUCK_MINUTES": "-5"}):
            self.assertGreaterEqual(board._stuck_after_minutes(), 1)
        with patch.dict(os.environ, {"OPENCODE_BOARD_STUCK_MINUTES": "30"}):
            self.assertEqual(board._stuck_after_minutes(), 30)

    def test_profile_env_value_strips_quotes_and_export(self):
        import tempfile
        with tempfile.TemporaryDirectory() as home:
            with open(os.path.join(home, ".env"), "w") as handle:
                handle.write('HERMES_WEBHOOK_SECRET=stale\n')
                handle.write('export HERMES_WEBHOOK_SECRET="abc123"\n')
                handle.write("OTHER=1\n")
            with patch.dict(os.environ, {"HERMES_HOME": home}, clear=False):
                with patch.dict(os.environ, {}, clear=False):
                    if "HERMES_WEBHOOK_SECRET" in os.environ:
                        del os.environ["HERMES_WEBHOOK_SECRET"]
                    self.assertEqual(board._profile_env_value("HERMES_WEBHOOK_SECRET"), "abc123")
                    self.assertEqual(board._profile_env_value("MISSING_KEY"), "")


if __name__ == "__main__":
    unittest.main()
