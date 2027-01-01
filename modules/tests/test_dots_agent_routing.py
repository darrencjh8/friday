"""Jev picks the default agent (Friday, Muse, Claude or Google) for a typed or spoken request.

The routing rules come from a wiki page at runtime (no-hardcode, friday-os#93); here a
temporary page stands in for it and Jev is faked by patching urllib in the adapter.
Ported from hermes-dots tests/test_agent_routing.py.

Run from the repo root: python -m unittest modules/tests/test_dots_agent_routing.py -v
"""

import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_issue_271_quoted_reply as harness  # noqa: E402

mod = harness._load_adapter()


def answer(choice, confidence=0.9):
    body = json.dumps({"answers": {"intent": {"choice": choice, "confidence": confidence,
                                              "probabilities": {choice: confidence, "other": 0.05}}}})
    return mock.patch.object(mod.urllib.request, "urlopen", return_value=io.BytesIO(body.encode()))


PAGE = """# Default agent routing

Intro line that is not a rule.

- **Friday (Hermes):** anything personal.
- **Muse:** shopping.
- **Claude:** coding and finance work.
- **Google:** general questions.
- **When unsure:** Friday.
"""


class TestAgentRouting(unittest.TestCase):
    def setUp(self):
        self.wiki = tempfile.TemporaryDirectory()
        page = Path(self.wiki.name) / mod.ROUTING_PAGE
        page.parent.mkdir(parents=True)
        page.write_text(PAGE)
        patcher = mock.patch.dict(os.environ, {"WIKI_PATH": self.wiki.name})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.wiki.cleanup)

    def test_rules_are_read_from_the_wiki_page(self):
        self.assertEqual(mod._routing_rules(),
                         {"friday": "anything personal.", "muse": "shopping.",
                          "claude": "coding and finance work.", "google": "general questions."})

    def test_missing_page_means_no_rules(self):
        with mock.patch.dict(os.environ, {"WIKI_PATH": "/nonexistent"}):
            self.assertEqual(mod._routing_rules(), {})

    def test_typed_request_offers_only_the_agents(self):
        with answer(mod.INTENT_MUSE) as urlopen:
            self.assertEqual(mod._jev_intent("cheapest airpods", [], "k", mod._routing_rules(), typed=True), {"agent": "muse"})
        sent = json.loads(urlopen.call_args.args[0].data)
        criteria = sent["questions"]["intent"]["criteria"]
        self.assertEqual(set(criteria), {mod.INTENT_ASK, mod.INTENT_MUSE, mod.INTENT_CLAUDE, mod.INTENT_GOOGLE})
        self.assertIn("shopping.", criteria[mod.INTENT_MUSE])
        self.assertIn("anything personal.", criteria[mod.INTENT_ASK])
        self.assertTrue(sent["state"].startswith("Typed request"))

    def test_spoken_request_keeps_apps_and_adds_agents(self):
        with answer(mod.INTENT_GOOGLE) as urlopen:
            self.assertEqual(mod._jev_intent("how tall is everest", ["Spotify"], "k", mod._routing_rules()), {"agent": "google"})
        criteria = json.loads(urlopen.call_args.args[0].data)["questions"]["intent"]["criteria"]
        self.assertEqual(set(criteria), {"Spotify", mod.INTENT_ASK, mod.INTENT_MISSING, mod.INTENT_SLEEP,
                                         mod.INTENT_MUSE, mod.INTENT_CLAUDE, mod.INTENT_GOOGLE})

    def test_a_claude_rule_alone_routes_typed_requests(self):
        with answer(mod.INTENT_CLAUDE):
            self.assertEqual(mod._jev_intent("fix my python script", [], "k", {"claude": "coding."}, typed=True), {"agent": "claude"})

    def test_claude_without_a_rule_is_friday(self):
        with answer(mod.INTENT_CLAUDE):
            self.assertEqual(mod._jev_intent("fix my python script", [], "k", {"muse": "shopping."}, typed=True), {"ask": True})

    def test_unsure_pick_is_friday(self):
        with answer(mod.INTENT_MUSE, confidence=0.5):
            self.assertTrue(mod._jev_intent("airpods", [], "k", mod._routing_rules(), typed=True)["ask"])

    def test_typed_without_rules_does_not_call_jev(self):
        with mock.patch.object(mod.urllib.request, "urlopen") as urlopen:
            self.assertTrue(mod._jev_intent("airpods", [], "k", {}, typed=True)["ask"])
        urlopen.assert_not_called()

    def test_without_rules_spoken_routing_is_unchanged(self):
        with answer("Spotify") as urlopen:
            self.assertEqual(mod._jev_intent("music", ["Spotify"], "k", {}), {"app": "Spotify"})
        criteria = json.loads(urlopen.call_args.args[0].data)["questions"]["intent"]["criteria"]
        self.assertNotIn(mod.INTENT_MUSE, criteria)


if __name__ == "__main__":
    unittest.main()
