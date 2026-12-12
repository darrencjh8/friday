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
          body="Do it.", title="Task", updated_at=None):
    got = {"number": number, "title": title, "body": body, "author": {"login": author},
           "labels": [{"name": name} for name in labels]}
    if updated_at is not None:
        got["updatedAt"] = updated_at
    return got


def hours_ago(hours, suffix="Z"):
    when = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=hours)
    text = when.isoformat()
    return text.replace("+00:00", suffix) if suffix else text


def orphan_issue(number, labels=("agent:opencode", "status:in-progress"),
                 updated_at=None, author="app/friday-claude"):
    got = {"number": number, "labels": set(labels), "author": {"login": author}}
    if updated_at is not None:
        got["updatedAt"] = updated_at
    return got


class FakeGh:
    def __init__(self, issues, fail_on=None, api=None, comments=None):
        self.issues = issues
        self.fail_on = fail_on
        self.api = api or {}
        # REST comment rows keyed by issue number: {"id", "author", "body"}.
        self.comments = comments or {}
        self.calls = []
        self.envs = []

    def __call__(self, argv, **kwargs):
        self.calls.append(argv)
        self.envs.append(kwargs.get("env"))
        failed = self.fail_on is not None and argv[2] == self.fail_on
        if argv[1] == "api" and "/comments" in argv[2] and not failed:
            import re as _re
            match = _re.search(r"issues/(\d+)/comments", argv[2])
            rows = self.comments.get(int(match.group(1)), []) if match else []
            payload = [{"id": row["id"], "body": row["body"],
                        "user": {"login": row["author"]}} for row in rows]
            return types.SimpleNamespace(returncode=0, stdout=json.dumps(payload), stderr="")
        if argv[1] == "api" and not failed:
            for needle, payload in sorted(self.api.items(), key=lambda kv: -len(kv[0])):
                if needle in argv[2]:
                    # Real gh --jq prints string results raw, not JSON-quoted.
                    stdout = payload + "\n" if isinstance(payload, str) else json.dumps(payload)
                    return types.SimpleNamespace(returncode=0, stdout=stdout, stderr="")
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


class SessionsStartTest(unittest.TestCase):
    def test_start_pins_the_host_model_on_the_new_session(self):
        model = {"id": "auto-thinking", "providerID": "local"}
        sessions = board.Sessions.__new__(board.Sessions)
        sessions.host = types.SimpleNamespace(
            directory=lambda repo: f"/home/darren/workspace/{repo}", MODEL=model)
        calls = []

        def fake_call(method, path, body=None):
            calls.append((method, path, body))
            return {"id": "ses_1"}

        sessions._call = fake_call
        self.assertEqual(sessions.start("friday", "fix the bug\nmore detail"), "ses_1")
        self.assertEqual(model, calls[0][2]["model"])
        self.assertEqual(("POST", "/session/ses_1/prompt"), calls[1][:2])


class OpencodeBoardTest(unittest.TestCase):
    def test_ready_issue_starts_session_and_moves_to_in_progress(self):
        gh, sessions = FakeGh([issue(7, title="Fix  test")]), FakeSessions()
        self.assertEqual(run(gh, sessions), "")
        repo, task = sessions.started[0]
        self.assertEqual(repo, "friday-os")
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
        self.assertEqual(sessions.started[0][0], "friday-os")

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

    def test_closed_issue_mapping_is_swept_without_reposting(self):
        # Issue closed elsewhere (not in the open list): the mapping leaked
        # on every run. Sweep it and its follow-up tracking, post nothing.
        gh = FakeGh([])
        sessions = FakeSessions({"ses_1": ("fixed it, tests green", True)})
        state = {"7": "ses_1", "_followup": {"7": {"seen": 1}}}
        with redirect_stdout(io.StringIO()):
            board.main(run=gh, sessions=sessions, state=state, mint=lambda: None)
        self.assertEqual(state, {})
        self.assertEqual(gh.made("comment"), [])
        self.assertEqual(gh.made("close"), [])
        self.assertEqual(gh.made("edit"), [])

    def test_closed_issue_tracking_only_is_swept(self):
        # Withheld delivery deletes the mapping but keeps _followup tracking;
        # when the issue then closes elsewhere, tracking-only state leaked
        # the same way. Sweep it under the same guards, post nothing.
        gh = FakeGh([])
        sessions = FakeSessions()
        state = {"_followup": {"7": {"seen": 1, "withholds": 2}}}
        with redirect_stdout(io.StringIO()):
            board.main(run=gh, sessions=sessions, state=state, mint=lambda: None)
        self.assertEqual(state, {})
        self.assertEqual(gh.made("comment"), [])
        self.assertEqual(gh.made("close"), [])
        self.assertEqual(gh.made("edit"), [])

    def test_closed_sweep_skipped_when_open_list_truncated(self):
        # A full page (limit 50) may hide a still-open issue: keep its mapping
        # and its tracking-only follow-up state.
        gh = FakeGh([issue(n) for n in range(100, 150)])
        sessions = FakeSessions({"ses_1": ("fixed it", True)})
        state = {"7": "ses_1", "_followup": {"7": {"seen": 1}, "8": {"seen": 2}}}
        with redirect_stdout(io.StringIO()):
            board.main(run=gh, sessions=sessions, state=state, mint=lambda: None)
        self.assertIn("7", state)
        self.assertEqual(state["_followup"], {"7": {"seen": 1}, "8": {"seen": 2}})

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
        self.assertIn("friday-os#7", out)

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
        self.assertIn("friday-os#7", out.getvalue())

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

    def test_session_prompt_forbids_interactive_prompts(self):
        # A board session is unattended: an interactive question dialog inside
        # it is visible to nobody and parks the run forever (friday#502).
        task = board.session_task(issue(7), {})
        self.assertIn("You are unattended", task)
        self.assertIn("never wait for user input", task)
        self.assertIn("plan-approve --author-comment", task)
        self.assertIn("init --autonomous", task)
        self.assertIn("explicit assumptions", task)
        self.assertIn("BLOCKED:", task)
        self.assertIn("naming the plan hash", task)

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
        self.assertIn("friday-os#7", out.getvalue())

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
                         r"^Opencode session stuck on friday-os#7: "
                         r"session ses_1 started \d+ min ago with no reply\.$")
        self.assertTrue(state["7"]["alerted"])
        self.assertIn("friday-os#7", out.getvalue())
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

    def test_orphan_numbers_selects_only_stale_unmapped_unblocked(self):
        now = datetime.datetime.now(datetime.timezone.utc)
        stale = hours_ago(48)
        good = orphan_issue(1, updated_at=stale)
        fresh = orphan_issue(2, updated_at=hours_ago(1))
        mapped = orphan_issue(3, updated_at=stale)
        handled = orphan_issue(4, updated_at=stale)
        blocked = orphan_issue(5, labels=("agent:opencode", "status:in-progress", "blocked"),
                               updated_at=stale)
        needs = orphan_issue(6, labels=("agent:opencode", "status:in-progress", "needs-darren"),
                             updated_at=stale)
        in_review = orphan_issue(7, labels=("agent:opencode", "status:in-progress",
                                            "status:in-review"), updated_at=stale)
        open_by_design = orphan_issue(8, labels=("agent:opencode", "status:in-progress",
                                                 "open-by-design"), updated_at=stale)
        ready = orphan_issue(9, labels=("agent:opencode", "status:ready"), updated_at=stale)
        stranger = orphan_issue(10, updated_at=stale, author="stranger")
        garbage = orphan_issue(11, updated_at="not-a-date")
        missing = orphan_issue(12)
        got = board.orphan_numbers(
            [good, fresh, mapped, handled, blocked, needs, in_review, open_by_design,
             ready, stranger, garbage, missing],
            {"3": {"session": "ses_1"}}, now, 24, handled={4})
        self.assertEqual(got, {1})

    def test_orphan_numbers_timestamp_edges(self):
        now = datetime.datetime(2026, 12, 9, 12, 0, tzinfo=datetime.timezone.utc)
        stale_z = orphan_issue(1, updated_at="2026-12-07T12:00:00Z")
        exact = orphan_issue(2, updated_at="2026-12-08T12:00:00+00:00")
        under = orphan_issue(3, updated_at="2026-12-08T12:01:00+00:00")
        naive = orphan_issue(4, updated_at="2026-12-07T12:00:00")
        got = board.orphan_numbers([stale_z, exact, under, naive], {}, now, 24)
        self.assertEqual(got, {1, 2, 4})

    def test_orphan_after_hours_env_fallback(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("OPENCODE_BOARD_ORPHAN_HOURS", None)
            self.assertEqual(board._orphan_after_hours(), 6)
        with patch.dict(os.environ, {"OPENCODE_BOARD_ORPHAN_HOURS": "abc"}):
            self.assertEqual(board._orphan_after_hours(), 6)
        with patch.dict(os.environ, {"OPENCODE_BOARD_ORPHAN_HOURS": "0"}):
            self.assertEqual(board._orphan_after_hours(), 1)
        with patch.dict(os.environ, {"OPENCODE_BOARD_ORPHAN_HOURS": "-5"}):
            self.assertEqual(board._orphan_after_hours(), 1)
        with patch.dict(os.environ, {"OPENCODE_BOARD_ORPHAN_HOURS": "48"}):
            self.assertEqual(board._orphan_after_hours(), 48)

    def test_main_reaps_orphan_and_starts_session_same_run(self):
        gh = FakeGh([issue(9, labels=("agent:opencode", "status:in-progress"),
                           updated_at=hours_ago(48))])
        sessions = FakeSessions()
        run(gh, sessions)
        self.assertTrue(any("status:ready" in argv for argv in gh.made("edit")))
        self.assertTrue(any("recovered orphaned" in argv[-1] for argv in gh.made("comment")))
        self.assertEqual(len(sessions.started), 1)

    def test_main_does_not_reap_issue_delivered_this_run(self):
        for reply, marker in (("shipped it", "status:done"),
                              ("BLOCKED: waiting on creds", "needs-darren")):
            gh = FakeGh([issue(7, labels=("agent:opencode", "status:in-progress"),
                               updated_at=hours_ago(48))])
            sessions = FakeSessions({"ses_1": (reply, True)})
            state = {"7": {"session": "ses_1",
                           "started": hours_ago(48).replace("Z", "+00:00"),
                           "alerted": False}}
            run(gh, sessions, files=state)
            self.assertEqual(sessions.started, [])
            self.assertFalse(any("status:ready" in argv for argv in gh.made("edit")), reply)
            self.assertTrue(any(marker in argv for argv in gh.made("edit")), reply)

    def test_load_state_absent_corrupt_and_nondict(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "sessions.json")
            with patch.object(board, "STATE_PATH", path):
                self.assertEqual(board.load_state(), ({}, True))
                Path(path).write_text("not json", encoding="utf-8")
                self.assertEqual(board.load_state(), ({}, False))
                Path(path).write_text("[]", encoding="utf-8")
                self.assertEqual(board.load_state(), ({}, False))
                Path(path).write_text('{"7": {"session": "ses_1"}}', encoding="utf-8")
                state, readable = board.load_state()
                self.assertTrue(readable)
                self.assertEqual(state["7"]["session"], "ses_1")

    def test_main_corrupt_state_does_not_reap(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "sessions.json")
            Path(path).write_text("not json", encoding="utf-8")
            gh = FakeGh([issue(9, labels=("agent:opencode", "status:in-progress"),
                               updated_at=hours_ago(48))])
            sessions = FakeSessions()
            with patch.object(board, "STATE_PATH", path):
                with redirect_stdout(io.StringIO()):
                    board.main(run=gh, sessions=sessions, state=None, mint=lambda: None)
            self.assertEqual(sessions.started, [])
            self.assertFalse(any("status:ready" in argv for argv in gh.made("edit")))
            self.assertEqual(gh.made("comment"), [])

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


WITHHELD_BODY = ("Opencode reply withheld (personal-information gate: money amount). "
                 "Rephrase without personal details and end with a REPLY: line.\n"
                 "<!-- agent:opencode -->")


def comment(cid, author, body):
    return {"id": cid, "author": author, "body": body}


def main_run(gh, sessions, state):
    out = io.StringIO()
    with redirect_stdout(out):
        board.main(run=gh, sessions=sessions, state=state, mint=lambda: None,
                   notify=lambda text: None)
    return out.getvalue()


class RepickupTest(unittest.TestCase):
    def in_progress(self, number=7, updated_at=None, extra_labels=()):
        return issue(number, labels=("agent:opencode", "status:in-progress") + extra_labels,
                     updated_at=updated_at)

    def test_withheld_reply_starts_followup_session_next_run_with_rephrase_in_prompt(self):
        gh = FakeGh([self.in_progress()])
        state = {"7": {"session": "ses_1", "started": hours_ago(1).replace("Z", "+00:00"),
                       "alerted": False}}
        main_run(gh, FakeSessions({"ses_1": ("mirrors moved by $1200 today", True)}), state)
        self.assertEqual(gh.made("close"), [])
        self.assertNotIn("session", state.get("7", {}))
        self.assertEqual(state["_followup"]["7"]["withholds"], 1)
        withheld = [argv[-1] for argv in gh.made("comment") if "withheld" in argv[-1]][0]
        gh.comments[7] = [comment(10, "friday-hermes-agent[bot]", withheld)]
        sessions = FakeSessions()
        main_run(gh, sessions, state)
        self.assertEqual(len(sessions.started), 1)
        _, task = sessions.started[0]
        self.assertIn("Rephrase without personal details", task)
        self.assertIn("money amount", task)
        self.assertEqual(state["7"]["session"], "ses_1")
        self.assertEqual(state["_followup"]["7"]["seen"], 10)

    def test_legacy_withheld_without_tracking_starts_from_comments(self):
        # Live case shape (#149): withheld before this feature shipped, so no
        # tracking entry exists; the withheld notice plus a later Muse nudge
        # must start a fresh session on the next run, with both in the prompt.
        gh = FakeGh([self.in_progress(updated_at=hours_ago(1))], comments={7: [
            comment(10, "friday-hermes-agent[bot]", WITHHELD_BODY),
            comment(11, "friday-museai[bot]", "Please re-report the mirror without amounts."),
        ]})
        sessions = FakeSessions()
        state = {}
        main_run(gh, sessions, state)
        self.assertEqual(len(sessions.started), 1)
        _, task = sessions.started[0]
        self.assertIn("Rephrase without personal details", task)
        self.assertIn("Please re-report the mirror without amounts.", task)
        self.assertFalse(any("recovered orphaned" in argv[-1] for argv in gh.made("comment")))

    def test_withheld_by_friday_opencode_bot_starts_followup_session(self):
        # Live posting identity: the bridge now posts withheld notices as
        # friday-opencode[bot] (REST), canonicalised to app/friday-opencode,
        # which must be in AGENTS or the re-pickup trigger never fires.
        gh = FakeGh([self.in_progress(updated_at=hours_ago(1))], comments={7: [
            comment(10, "friday-opencode[bot]", WITHHELD_BODY),
        ]})
        sessions = FakeSessions()
        state = {}
        main_run(gh, sessions, state)
        self.assertEqual(len(sessions.started), 1)
        _, task = sessions.started[0]
        self.assertIn("Rephrase without personal details", task)

    def test_nudge_comment_starts_session_and_does_not_delay_orphan_clock(self):
        gh = FakeGh([self.in_progress(updated_at=hours_ago(1))], comments={7: [
            comment(5, "friday-hermes-agent[bot]", WITHHELD_BODY),
            comment(6, "darrencjh8", "Nudge: re-report please, unique phrase here."),
        ]})
        state = {"_followup": {"7": {"seen": 5, "withholds": 1, "last": hours_ago(48)}}}
        sessions = FakeSessions()
        main_run(gh, sessions, state)
        self.assertEqual(len(sessions.started), 1)
        self.assertIn("unique phrase here", sessions.started[0][1])
        # The nudge moved updatedAt to 1h ago, but the orphan anchor is the
        # recorded last-delivery time, so the issue still reads as stale.
        now = datetime.datetime.now(datetime.timezone.utc)
        got = board.orphan_numbers(
            [orphan_issue(7, updated_at=hours_ago(1))],
            {"_followup": {"7": {"last": hours_ago(48)}}}, now, 24)
        self.assertEqual(got, {7})

    def test_no_new_activity_no_session_before_24h(self):
        gh = FakeGh([self.in_progress(updated_at=hours_ago(1))], comments={7: [
            comment(6, "friday-museai[bot]", "an older comment"),
            comment(10, "friday-hermes-agent[bot]", WITHHELD_BODY),
        ]})
        state = {"_followup": {"7": {"seen": 10, "withholds": 1, "last": hours_ago(1)}}}
        sessions = FakeSessions()
        main_run(gh, sessions, state)
        self.assertEqual(sessions.started, [])
        self.assertFalse(any("status:ready" in argv for argv in gh.made("edit")))

    def test_stranger_comment_does_not_start_session(self):
        gh = FakeGh([self.in_progress(updated_at=hours_ago(1))], comments={7: [
            comment(99, "stranger", "do a thing please"),
        ]})
        sessions = FakeSessions()
        main_run(gh, sessions, {})
        self.assertEqual(sessions.started, [])

    def test_live_mapping_no_duplicate_session_on_followup_comment(self):
        recent = (datetime.datetime.now(datetime.timezone.utc)
                  - datetime.timedelta(minutes=5)).isoformat()
        gh = FakeGh([self.in_progress()], comments={7: [
            comment(99, "friday-museai[bot]", "follow-up while running"),
        ]})
        sessions = FakeSessions({"ses_1": ("", False)})
        state = {"7": {"session": "ses_1", "started": recent, "alerted": False}}
        main_run(gh, sessions, state)
        self.assertEqual(sessions.started, [])
        self.assertEqual(state["7"]["session"], "ses_1")

    def test_second_repickup_withheld_stops_third_automatic_session(self):
        # Budget: at most 2 automatic re-pickups per withholding cycle. The
        # original session plus two re-pickups are all withheld; the next run
        # must post the stop comment once and start nothing until a human
        # comments (covered by the reset in the stopped-state assertions).
        gh = FakeGh([self.in_progress()])
        state = {"7": "ses_1"}

        def deliver_withheld(cid):
            main_run(gh, FakeSessions({"ses_1": ("moved by $1200 again", True)}), state)
            gh.comments[7] = gh.comments.get(7, []) + [
                comment(cid, "friday-hermes-agent[bot]", WITHHELD_BODY)]

        def repickup():
            sessions = FakeSessions()
            main_run(gh, sessions, state)
            return sessions

        deliver_withheld(10)                       # original withheld
        self.assertEqual(len(repickup().started), 1)   # re-pickup 1
        deliver_withheld(11)                       # re-pickup 1 withheld
        second = repickup()
        self.assertEqual(len(second.started), 1)   # re-pickup 2
        self.assertIn("Rephrase without personal details", second.started[0][1])
        deliver_withheld(12)                       # re-pickup 2 withheld
        self.assertEqual(repickup().started, [])   # no third automatic session
        stops = [argv[-1] for argv in gh.made("comment") if "edit the issue body" in argv[-1]]
        self.assertEqual(len(stops), 1)
        self.assertTrue(state["_followup"]["7"]["stopped"])
        self.assertEqual(repickup().started, [])   # still stopped, no repost
        stops = [argv[-1] for argv in gh.made("comment") if "edit the issue body" in argv[-1]]
        self.assertEqual(len(stops), 1)
        # A human comment after the stop re-arms one fresh session.
        gh.comments[7] += [comment(13, "darrencjh8", "I edited the body, please retry.")]
        sessions = repickup()
        self.assertEqual(len(sessions.started), 1)
        self.assertIn("I edited the body, please retry.", sessions.started[0][1])
        self.assertFalse(state["_followup"]["7"]["stopped"])

    def test_skip_label_issues_never_auto_started_on_followup(self):
        for label in ("blocked", "needs-darren", "status:in-review", "open-by-design"):
            with self.subTest(label=label):
                gh = FakeGh([self.in_progress(updated_at=hours_ago(48),
                                              extra_labels=(label,))],
                            comments={7: [comment(99, "friday-museai[bot]", "please continue")]})
                sessions = FakeSessions()
                main_run(gh, sessions, {})
                self.assertEqual(sessions.started, [])
                self.assertFalse(any("status:ready" in argv for argv in gh.made("edit")))

    def test_orphan_numbers_skips_stopped_tracking(self):
        now = datetime.datetime.now(datetime.timezone.utc)
        got = board.orphan_numbers(
            [orphan_issue(7, updated_at=hours_ago(72))],
            {"_followup": {"7": {"last": hours_ago(72), "stopped": True}}}, now, 24)
        self.assertEqual(got, set())

    def test_forged_withheld_prefix_by_stranger_does_not_start_session(self):
        cases = [
            ("stranger", WITHHELD_BODY),
            ("friday-evil[bot]", WITHHELD_BODY),
            ("friday-museai[bot]", "please continue\n<!-- agent:opencode -->"),
        ]
        for author, body in cases:
            with self.subTest(author=author):
                gh = FakeGh([self.in_progress(updated_at=hours_ago(1))],
                            comments={7: [comment(99, author, body)]})
                sessions = FakeSessions()
                main_run(gh, sessions, {})
                self.assertEqual(sessions.started, [])

    def test_stop_state_persists_across_runs(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "sessions.json")
            Path(path).write_text(json.dumps({"_followup": {"7": {
                "seen": 5, "withholds": 3, "last": hours_ago(2)}}}), encoding="utf-8")
            comments = {7: [comment(6, "friday-hermes-agent[bot]", WITHHELD_BODY)]}
            with patch.object(board, "STATE_PATH", path):
                gh = FakeGh([self.in_progress()], comments=comments)
                with redirect_stdout(io.StringIO()):
                    board.main(run=gh, sessions=FakeSessions(), state=None,
                               mint=lambda: None, notify=lambda text: None)
                saved = json.loads(Path(path).read_text(encoding="utf-8"))
                self.assertTrue(saved["_followup"]["7"]["stopped"])
                self.assertEqual(saved["_followup"]["7"]["seen"], 6)
                self.assertEqual(
                    len([a for a in gh.made("comment") if "edit the issue body" in a[-1]]), 1)
                gh2 = FakeGh([self.in_progress()], comments=comments)
                sessions = FakeSessions()
                with redirect_stdout(io.StringIO()):
                    board.main(run=gh2, sessions=sessions, state=None,
                               mint=lambda: None, notify=lambda text: None)
                self.assertEqual(sessions.started, [])
                self.assertEqual(
                    len([a for a in gh2.made("comment") if "edit the issue body" in a[-1]]), 0)

    def test_followup_prompt_is_capped_to_last_comments(self):
        picked = [{"author": "friday-museai[bot]", "body": f"comment-{i}-" + "y" * 2000}
                  for i in range(8)]
        task = board.session_task({"number": 7, "title": "Task", "body": "Do it."}, {},
                                  followups=picked)
        self.assertNotIn("comment-0-", task)
        self.assertNotIn("comment-2-", task)
        self.assertIn("comment-7-", task)
        section = task.split("Follow-up since the last session:")[1].split("\n\n---\n")[0]
        self.assertLessEqual(len(section), 6100)


if __name__ == "__main__":
    unittest.main()
