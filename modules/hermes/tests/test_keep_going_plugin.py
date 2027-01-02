"""Contracts for keep-going: the goal is set for this chat, is judged in the same turn, and never replaces an active one."""

import importlib.util
import json
import sys
import time
import unittest
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import patch

PLUGIN_PATH = Path(__file__).resolve().parents[1] / "plugins/keep-going/__init__.py"
spec = importlib.util.spec_from_file_location("keep_going_plugin", PLUGIN_PATH)
plugin = importlib.util.module_from_spec(spec)
spec.loader.exec_module(plugin)


class KeepGoingTest(unittest.TestCase):
    def setUp(self):
        self.saved = saved = {}

        class Manager:
            def __init__(self, session_id):
                self.session_id, self.state = session_id, saved.get(session_id)

            def is_active(self):
                return self.state is not None and self.state.status == "active"

            def set(self, goal, max_turns, contract):
                self.state = SimpleNamespace(goal=goal, status="active", created_at=time.time(),
                                             max_turns=max_turns, contract=contract)
                return self.state

        goals = ModuleType("hermes_cli.goals")
        goals.GoalManager, goals.GoalContract, goals.save_goal = Manager, SimpleNamespace, saved.__setitem__
        patcher = patch.dict(sys.modules, {"hermes_cli": ModuleType("hermes_cli"), "hermes_cli.goals": goals})
        patcher.start()
        self.addCleanup(patcher.stop)

    def call(self, session_id="s1", **args):
        return json.loads(plugin._keep_going(args, session_id=session_id, task_id="t"))

    def test_sets_a_bounded_goal_dated_before_the_running_turn(self):
        turn_received_at = time.time() - 3600
        self.assertEqual(self.call(job="Do all parts", done_when="Every part is checked")["status"], "set")
        goal = self.saved["s1"]
        self.assertEqual((goal.goal, goal.contract.verification), ("Do all parts", "Every part is checked"))
        self.assertLess(goal.created_at, turn_received_at)
        self.assertEqual(goal.max_turns, plugin._MAX_TURNS)

    def test_keeps_an_active_goal_and_replaces_a_paused_one(self):
        self.call(job="First", done_when="x")
        self.assertEqual(self.call(job="Second", done_when="x"), {"status": "already_set", "goal": "First"})
        self.saved["s1"].status = "paused"
        self.assertEqual(self.call(job="Second", done_when="x")["status"], "set")

    def test_refuses_an_empty_job_or_a_call_outside_a_chat(self):
        self.assertIn("error", self.call(job=" ", done_when="x"))
        self.assertIn("error", self.call(session_id="", job="a", done_when="x"))
        self.assertEqual(self.saved, {})

    def test_is_in_the_image_and_named_in_the_instructions(self):
        root = PLUGIN_PATH.parents[2]
        self.assertIn("COPY plugins/keep-going/ /opt/hermes/plugins/keep-going/", (root / "Dockerfile").read_text())
        self.assertIn("keep_going", (root / "SOUL.md.template").read_text())


if __name__ == "__main__":
    unittest.main()
