import io
import json
import os
import sys
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parents[1] / "plugins" / "dots"))
import device_link


class Answer(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class DeviceLinkTest(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, {"DOTS_ROUTER_KEY": "machine-key", "DOTS_ROUTER_URL": ""})
        env.start()
        self.addCleanup(env.stop)

    def test_a_new_link_carries_the_public_router_and_the_code(self):
        seen = []

        def urlopen(request, timeout):
            seen.append(request)
            return Answer(json.dumps({"code": "ABCDE23456", "expires_in": 300}).encode())

        with patch.object(device_link.urllib.request, "urlopen", urlopen):
            link = device_link.new_link()
        self.assertEqual("http://codex-router:4100/manager/api/devices/code", seen[0].full_url)
        self.assertEqual("POST", seen[0].get_method())
        self.assertEqual("Bearer machine-key", seen[0].get_header("Authorization"))
        self.assertEqual({"router": "https://router.fridayos.fyi", "code": "ABCDE23456"}, link)

    def test_without_the_key_nothing_is_asked(self):
        with patch.dict(os.environ, {"DOTS_ROUTER_KEY": ""}), \
                patch.object(device_link.urllib.request, "urlopen", side_effect=AssertionError("called")):
            with self.assertRaisesRegex(device_link.LinkError, "DOTS_ROUTER_KEY"):
                device_link.new_link()

    def test_a_router_refusal_shows_its_message(self):
        body = io.BytesIO(json.dumps({"error": {"message": "manager writes are disabled"}}).encode())
        error = urllib.error.HTTPError("http://x", 503, "no", {}, body)
        with patch.object(device_link.urllib.request, "urlopen", side_effect=error):
            with self.assertRaisesRegex(device_link.LinkError, "manager writes are disabled"):
                device_link.new_link()

    def test_the_update_token_needs_both_halves(self):
        with patch.dict(os.environ, {"DOTS_UPDATE_CLIENT_ID": "abc.access", "DOTS_UPDATE_CLIENT_SECRET": "s3cret"}):
            self.assertEqual({"id": "abc.access", "secret": "s3cret"}, device_link.update_token())
        for env in ({"DOTS_UPDATE_CLIENT_ID": "abc.access", "DOTS_UPDATE_CLIENT_SECRET": ""},
                    {"DOTS_UPDATE_CLIENT_ID": "", "DOTS_UPDATE_CLIENT_SECRET": "s3cret"}):
            with patch.dict(os.environ, env):
                self.assertIsNone(device_link.update_token())

if __name__ == "__main__":
    unittest.main()
