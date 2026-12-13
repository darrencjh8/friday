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


def answering(payload, seen=None):
    def urlopen(request, timeout):
        if seen is not None:
            seen.append(request)
        return Answer(json.dumps(payload).encode())
    return urlopen


class DeviceLinkTest(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, {"DOTS_LINK_GATEWAY_KEY": "gateway-key"})
        env.start()
        self.addCleanup(env.stop)

    def test_a_new_link_comes_from_dots_link_with_the_update_token(self):
        seen = []
        payload = {"pair": "https://link.fridayos.fyi", "code": "ABCDE23456", "update": {"id": "abc.access", "secret": "s3cret"}}
        with patch.object(device_link.urllib.request, "urlopen", answering(payload, seen)):
            link = device_link.new_link()
        self.assertEqual("http://dots-link:8791/gateway/code", seen[0].full_url)
        self.assertEqual("POST", seen[0].get_method())
        self.assertEqual("Bearer gateway-key", seen[0].get_header("Authorization"))
        self.assertEqual(payload, link)

    def test_a_partial_update_token_is_dropped(self):
        payload = {"pair": "https://link.fridayos.fyi", "code": "ABCDE23456", "update": {"id": "abc.access"}}
        with patch.object(device_link.urllib.request, "urlopen", answering(payload)):
            self.assertEqual({"pair": "https://link.fridayos.fyi", "code": "ABCDE23456"}, device_link.new_link())

    def test_without_the_key_nothing_is_asked(self):
        with patch.dict(os.environ, {"DOTS_LINK_GATEWAY_KEY": ""}), \
                patch.object(device_link.urllib.request, "urlopen", side_effect=AssertionError("called")):
            with self.assertRaisesRegex(device_link.LinkError, "DOTS_LINK_GATEWAY_KEY"):
                device_link.new_link()

    def test_a_refusal_or_an_empty_answer_is_an_error(self):
        error = urllib.error.HTTPError("http://x", 401, "no", {}, io.BytesIO(b"{}"))
        with patch.object(device_link.urllib.request, "urlopen", side_effect=error):
            with self.assertRaisesRegex(device_link.LinkError, "HTTP 401"):
                device_link.new_link()
        with patch.object(device_link.urllib.request, "urlopen", answering({"pair": "https://x"})):
            with self.assertRaisesRegex(device_link.LinkError, "no code"):
                device_link.new_link()


if __name__ == "__main__":
    unittest.main()
