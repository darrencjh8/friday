"""Tracking: activity_snapshot carries friday's trackers, and tracker_action runs its `tracker` CLI."""

import asyncio
import json
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))
import test_issue_271_quoted_reply as harness  # noqa: E402


def done(stdout="", code=0, stderr=""):
    return subprocess.CompletedProcess([], code, stdout, stderr)


class TestTracking(unittest.TestCase):
    def setUp(self):
        self.mod = harness._load_adapter()

    def commands(self, frame):
        with mock.patch.object(self.mod.subprocess, "run", return_value=done("{}")) as run:
            self.mod._tracker_action(frame)
        return [call.args[0] for call in run.call_args_list]

    def test_list_and_unreadable(self):
        with mock.patch.object(self.mod.subprocess, "run", return_value=done(json.dumps([{"id": "trip"}]))) as run:
            self.assertEqual(self.mod._trackers(), [{"id": "trip"}])
        self.assertEqual(run.call_args.args[0], ["tracker", "list"])
        with mock.patch.object(self.mod.subprocess, "run", side_effect=FileNotFoundError):
            self.assertIsNone(self.mod._trackers())

    def test_owner_actions(self):
        self.assertEqual(self.commands({"id": "trip", "status": "active"}), [["tracker", "status", "trip", "active"]])
        self.assertEqual(self.commands({"id": "trip", "step": "permit", "status": "done"}), [["tracker", "step", "trip", "permit", "done"]])

    def test_bad_frames_run_nothing(self):
        for frame in ({}, {"id": "--all", "status": "active"}, {"id": "trip", "status": "done"}, {"step": "permit", "status": "done"},
                      {"id": "trip", "step": "a b", "status": "done"}, {"id": "trip", "step": "permit", "status": "active"}):
            with self.subTest(frame=frame):
                self.assertEqual(self.commands(frame), [])


class TestSuggestions(unittest.TestCase):
    """The Suggestions page: cards in the snapshot, and Start, Later and Dismiss."""

    def setUp(self):
        self.mod = harness._load_adapter()

    def press(self, frame, activity="idle", result=None, fails=None):
        adapter = object.__new__(self.mod.DotsAdapter)
        adapter._activities = {"owner": activity}
        adapter._history = mock.MagicMock()
        adapter._history.add.side_effect = lambda event: {**event, "seq": 1}
        adapter._clients = {"phone": {}, "pc": {}}
        adapter._source = lambda chat, *_: chat
        adapter._channel_prompt = lambda _chat: None
        adapter._activity_snapshot = mock.AsyncMock(return_value={"type": "activity_snapshot"})
        adapter._push = mock.AsyncMock()
        adapter.handle_message = mock.AsyncMock(side_effect=fails)
        result = result or done(json.dumps({"id": "filter", "title": "I can find a filter", "offer": "secret words"}))
        with mock.patch.object(self.mod.subprocess, "run", return_value=result) as run:
            try:
                asyncio.run(adapter._on_suggestion(frame, "phone"))
            except RuntimeError:
                pass
        self.pushed = [call.args[0] for call in adapter._push.await_args_list]
        self.ran = [call.args[0][1:] for call in run.call_args_list]
        return adapter

    def error(self):
        return next(f["error"] for f in self.pushed if f["type"] == "suggestion_result")

    def test_start_sends_only_the_id_and_shows_the_title(self):
        adapter = self.press({"id": "filter", "action": "start"})
        self.assertEqual(self.ran, [["suggestion", "filter", "start"]])
        self.assertIsNone(self.error())
        sent = adapter.handle_message.await_args.args[0].text
        self.assertIn("`filter`", sent)
        self.assertNotIn("secret words", sent)
        self.assertNotIn("I can find a filter", sent)
        self.assertEqual([f["text"] for f in self.pushed if f["type"] == "message"], ["Start: I can find a filter"] * 2)

    def test_start_while_busy_changes_nothing(self):
        adapter = self.press({"id": "filter", "action": "start"}, activity="thinking")
        self.assertEqual((self.ran, self.error()), ([], "busy"))
        adapter.handle_message.assert_not_awaited()

    def test_later_and_dismiss_work_while_busy_and_start_no_turn(self):
        for action in ("later", "dismiss"):
            adapter = self.press({"id": "filter", "action": action}, activity="thinking")
            self.assertEqual((self.ran, self.error()), ([["suggestion", "filter", action]], None))
            adapter.handle_message.assert_not_awaited()

    def test_an_answered_card_starts_nothing(self):
        adapter = self.press({"id": "filter", "action": "start"}, result=done(code=1, stderr="tracker: filter is started"))
        self.assertEqual(self.error(), "gone")
        adapter.handle_message.assert_not_awaited()

    def test_a_start_that_never_reached_the_agent_reopens_the_card(self):
        self.press({"id": "filter", "action": "start"}, fails=RuntimeError("down"))
        self.assertEqual(self.ran[-1], ["suggestion", "filter", "reopen"])

    def test_bad_frames_run_nothing(self):
        for frame in ({}, {"id": "--all", "action": "start"}, {"id": "filter", "action": "done"}, {"id": "filter"}):
            self.press(frame)
            self.assertEqual((self.ran, self.pushed), ([], []))


if __name__ == "__main__":
    unittest.main()
