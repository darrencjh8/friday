"""The phone's announced look reaches web/desktop without re-pairing.

The main dot's species/palette/accessory are chosen in the phone app, but the
pairing snapshot frozen in a browser/desktop is never updated. The phone now
announces its look in ``hello`` and in ``look`` frames; the gateway stores the
last valid one (on disk, like the language), puts it in ``welcome`` and relays
changes to the other apps. Only the phone may announce one: a browser client
carries a web session id.

Run: python3 -m unittest modules/tests/test_dots_look_sync.py
"""

import asyncio
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_issue_271_quoted_reply as harness  # noqa: E402

NOVA = {"species": "nova", "palette": "sky", "accessory": "none"}
GALET = {"species": "galet", "palette": "tangerine", "accessory": "winged_cap"}


class TestLookSync(unittest.TestCase):
    setUp = harness.TestQuotedReply.setUp
    tearDown = harness.TestQuotedReply.tearDown
    _capture = harness.TestQuotedReply._capture
    _frame = harness.TestQuotedReply._frame

    def _prepare(self):
        a = self.adapter
        a._look = None
        a._look_file = Path(self.tmp.name) / "app_look"
        a._agent_name = "Friday"
        a._agent_id = "a1"
        a._activities = {}
        a._dots_payload = lambda: []
        a._clients[self.ws] = {}

    def _frames(self, ws=None):
        return [json.loads(text) for text in (ws or self.ws).sent]

    def _hello(self, look):
        asyncio.run(self.adapter._on_frame({"type": "hello", "last_seq": 0, "look": look}, self.ws))

    def test_hello_look_is_stored_and_rides_welcome(self):
        self._prepare()
        self._hello(NOVA)
        self.assertEqual(self.adapter._look, NOVA)
        welcome = next(f for f in self._frames() if f["type"] == "welcome")
        self.assertEqual(welcome["look"], NOVA)
        self.assertEqual(json.loads(self.adapter._look_file.read_text()), NOVA)

    def test_look_frame_relays_to_others_only_when_changed(self):
        self._prepare()
        other = harness._FakeWs()
        self.adapter._clients[other] = {}
        self._hello(NOVA)
        self.ws.sent.clear()
        other.sent.clear()
        asyncio.run(self.adapter._on_frame({"type": "look", "look": GALET}, self.ws))
        self.assertEqual(self.adapter._look, GALET)
        self.assertEqual([f for f in self._frames(other) if f["type"] == "look"],
                         [{"type": "look", "look": GALET}])
        self.assertEqual(self._frames(), [])  # the announcer is not echoed back
        asyncio.run(self.adapter._on_frame({"type": "look", "look": GALET}, self.ws))
        self.assertEqual(len([f for f in self._frames(other) if f["type"] == "look"]), 1)

    def test_every_colour_of_the_app_is_accepted(self):
        for palette in ("tangerine", "bubblegum", "sky", "lime", "sun", "grape", "pastel-brown"):
            look = {**NOVA, "palette": palette}
            self.assertEqual(harness._load_adapter()._clean_look(look), look)

    def test_invalid_look_keeps_the_previous_one(self):
        self._prepare()
        other = harness._FakeWs()
        self.adapter._clients[other] = {}
        self._hello(NOVA)
        other.sent.clear()
        for bad in ({"species": "bogus", "palette": "sky", "accessory": "none"},
                    {"species": "galet"}, "nova", None, 42):
            asyncio.run(self.adapter._on_frame({"type": "look", "look": bad}, self.ws))
            self.assertEqual(self.adapter._look, NOVA)
        self.assertEqual([f for f in self._frames(other) if f["type"] == "look"], [])

    def test_a_browser_client_cannot_announce_a_look(self):
        self._prepare()
        self.adapter._clients[self.ws] = {"web": "s1"}
        self._hello(GALET)
        self.assertIsNone(self.adapter._look)
        welcome = next(f for f in self._frames() if f["type"] == "welcome")
        self.assertIsNone(welcome["look"])


if __name__ == "__main__":
    unittest.main()
