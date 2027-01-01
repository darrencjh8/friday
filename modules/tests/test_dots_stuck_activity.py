"""The apps stop showing Friday at work once her turn is over.

Three ways left them on "Thinking…" with nothing running, until her next turn:

- Hermes stops its typing refresh only after ``on_processing_complete``, so a last
  ``send_typing`` can land on a chat that just went idle;
- a restart in the middle of a tool left that tool "running" in the history;
- a tool called by a script has no id, so its end is never reported; outside a turn
  nothing closed it.

Run: python3 -m unittest modules/tests/test_dots_stuck_activity.py
"""

import asyncio
import json
import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_issue_271_quoted_reply as harness  # noqa: E402


class TestStuckActivity(unittest.TestCase):
    setUp = harness.TestQuotedReply.setUp
    tearDown = harness.TestQuotedReply.tearDown
    _capture = harness.TestQuotedReply._capture

    def _prepare(self):
        a = self.adapter
        a._activities, a._open_turns, a._tool_started, a._turns = {}, {}, {}, {}
        a._room_waiters, a._voice_turns = {}, set()
        a._log_timing = lambda *args, **kwargs: None
        a._clients[self.ws] = {}
        self.mod.SendResult = types.SimpleNamespace

        async def complete(_self, event, outcome):
            return None
        base = type(a).__mro__[1]
        if not hasattr(base, "on_processing_complete"):
            base.on_processing_complete = complete
            self.addCleanup(delattr, base, "on_processing_complete")
        return a

    def _event(self, message_id="m1"):
        return types.SimpleNamespace(message_id=message_id, source=types.SimpleNamespace(chat_id="owner"))

    def _states(self):
        frames = [json.loads(text) for text in self.ws.sent]
        return [f["state"] for f in frames if f["type"] == "activity"]

    def test_a_typing_refresh_after_the_turn_does_not_restart_thinking(self):
        a = self._prepare()

        async def turn():
            await a.on_processing_start(self._event())
            await a.send_typing("owner")
            await a.on_processing_complete(self._event(), None)
            await a.send_typing("owner")  # the last tick of Hermes' refresh
        asyncio.run(turn())
        self.assertEqual(self._states(), ["thinking", "idle"])

    def test_typing_still_shows_thinking_between_two_parts_of_a_turn(self):
        a = self._prepare()

        async def turn():
            await a.on_processing_start(self._event())
            await a._set_activity("owner", "idle")  # a first part was finalized
            await a.send_typing("owner")
        asyncio.run(turn())
        self.assertEqual(self._states(), ["thinking", "idle", "thinking"])

    def test_a_follow_up_ending_leaves_the_outer_turn_open(self):
        a = self._prepare()

        async def turn():
            await a.on_processing_start(self._event("outer"))
            await a.on_processing_start(self._event("inner"))
            await a.on_processing_complete(self._event("inner"), None)
            await a.send_typing("owner")
            await a.on_processing_complete(self._event("outer"), None)
            await a.send_typing("owner")
        asyncio.run(turn())
        self.assertEqual(self._states(), ["thinking", "idle", "thinking", "idle"])

    def test_an_edit_after_the_turn_keeps_idle(self):
        a = self._prepare()
        a._history.add({"type": "message", "id": "r1", "role": "agent", "text": "a", "final": False})
        asyncio.run(a.edit_message("owner", "r1", "ab"))
        self.assertEqual(self._states(), [])
        self.assertEqual(a._history.get("r1")["text"], "ab")

    def test_a_tool_cut_off_by_a_restart_is_closed(self):
        a = self._prepare()
        for tool, state in (("cut", "running"), ("mine", "running"), ("old", "done")):
            a._history.add({"type": "tool", "id": tool, "state": state})
        a._tool_started = {"mine": 0.0}
        a._close_cut_off_tools()
        self.assertEqual([a._history.get(t)["state"] for t in ("cut", "mine", "old")], ["error", "running", "done"])

    def _start_tool(self, call_id):
        asyncio.run(self.adapter.tool_started(call_id, "web_search", {}, "owner"))
        frame = json.loads(self.ws.sent[-1])
        return frame["id"], self.adapter._history.get(frame["id"])["state"]

    def test_a_script_call_outside_a_turn_is_never_left_running(self):
        a = self._prepare()
        _, state = self._start_tool("")
        self.assertEqual(state, "done")
        self.assertEqual(a._tool_started, {})

    def test_a_script_call_in_a_turn_runs_until_the_turn_ends(self):
        a = self._prepare()
        asyncio.run(a.on_processing_start(self._event()))
        tool, state = self._start_tool("")
        self.assertEqual(state, "running")
        asyncio.run(a.on_processing_complete(self._event(), None))
        self.assertEqual(a._history.get(tool)["state"], "done")

    def test_a_call_with_an_id_outside_a_turn_runs_until_it_ends(self):
        a = self._prepare()
        self.assertEqual(self._start_tool("call-1"), ("call-1", "running"))
        asyncio.run(a.tool_finished("call-1", failed=False))
        self.assertEqual(a._history.get("call-1")["state"], "done")


if __name__ == "__main__":
    unittest.main()
