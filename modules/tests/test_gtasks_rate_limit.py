"""gtasks._api waits and retries when Google answers with a rate-limit error.

The monthly clear job sends one DELETE per completed task back to back; a
quotaExceeded 403 in the middle used to fail the whole run until next month.
"""

import importlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parents[1] / "hermes" / "scripts"))


class _Response:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self):
        return b"{}"


class _HTTPError(Exception):
    def __init__(self, code, reason):
        super().__init__("HTTP %d" % code)
        self.code = code
        self.reason_ = reason

    def read(self):
        return json.dumps({"error": {"code": self.code, "message": self.reason_,
                                     "errors": [{"reason": self.reason_}]}}).encode()


class RateLimitRetryTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        patcher = mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": tmp.name})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.gtasks = importlib.reload(importlib.import_module("gtasks"))
        self.gtasks._save_token({"access_token": "a", "refresh_token": "r", "expiry": 9e12,
                                 "client_id": "c", "client_secret": "s"})

    def call(self, failures):
        calls = []

        def urlopen(req, timeout=None):
            calls.append(req)
            if failures:
                raise failures.pop(0)
            return _Response()

        with mock.patch("urllib.request.urlopen", urlopen), \
                mock.patch.object(self.gtasks.time, "sleep") as slept:
            result = self.gtasks._api("DELETE", "/lists/l/tasks/t")
        return result, calls, slept

    def test_quota_exceeded_is_retried(self):
        result, calls, slept = self.call([_HTTPError(403, "quotaExceeded"),
                                          _HTTPError(429, "rateLimitExceeded")])
        self.assertEqual(result, {})
        self.assertEqual(len(calls), 3)
        self.assertEqual(slept.call_count, 2)

    def test_gives_up_after_bounded_retries(self):
        with self.assertRaises(RuntimeError):
            self.call([_HTTPError(403, "quotaExceeded") for _ in range(20)])

    def test_other_403_is_not_retried(self):
        with self.assertRaises(RuntimeError):
            _, calls, _ = self.call([_HTTPError(403, "forbidden")])
        # forbidden means scope or disabled API: retrying cannot help


if __name__ == "__main__":
    unittest.main()
