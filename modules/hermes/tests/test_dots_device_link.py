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
        self.assertEqual("https://router.fridayos.fyi", link["router"])
        self.assertEqual("dotshermes://link?router=https%3A%2F%2Frouter.fridayos.fyi&code=ABCDE23456", link["link"])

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
                device_link.devices()

    def test_an_odd_device_id_is_refused_before_the_router(self):
        with patch.object(device_link.urllib.request, "urlopen", side_effect=AssertionError("called")):
            with self.assertRaises(device_link.LinkError):
                device_link.revoke("../code")

    def test_the_qr_code_is_svg(self):
        try:
            import qrcode  # noqa: F401  (Hermes ships it; skip where it is missing)
        except ImportError:
            self.skipTest("qrcode not installed")
        self.assertIn("<svg", device_link.qr_svg("dotshermes://link?code=X"))


if __name__ == "__main__":
    unittest.main()
