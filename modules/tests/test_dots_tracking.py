"""Tracking: activity_snapshot carries friday's trackers, and tracker_action runs its `tracker` CLI."""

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


if __name__ == "__main__":
    unittest.main()
