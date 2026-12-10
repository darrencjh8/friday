"""Contracts for the /remember_<id> and /forget_<id> pre-dispatch hook (#723)."""

import asyncio
import importlib.util
import tempfile
import json
import os
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

PLUGIN_PATH = Path(__file__).resolve().parents[1] / "plugins/learning-commands/__init__.py"
spec = importlib.util.spec_from_file_location("learning_commands_plugin", PLUGIN_PATH)
plugin = importlib.util.module_from_spec(spec)
spec.loader.exec_module(plugin)

TOKEN = "123:test-token"
CHAT = "4242"
# Shared with modules/expense-tracker/tests/learning-commands-723.test.js.
VECTOR = ("remember", "ABCDEFGH", "a7f29839a966ef459f6f18be8b620e8319b0c31ad43894aed11ff1c9c5a1e9d8")
ENV = {"TELEGRAM_BOT_TOKEN": TOKEN, "TELEGRAM_HOME_CHANNEL": CHAT, "TELEGRAM_ALLOWED_USERS": "4242,77"}


def make_event(text, platform="telegram", chat_id=CHAT, user_id="4242"):
    source = SimpleNamespace(platform=SimpleNamespace(value=platform), chat_id=chat_id, user_id=user_id)
    return SimpleNamespace(text=text, source=source)


def make_gateway():
    adapter = MagicMock()
    adapter.send = AsyncMock()
    gateway = MagicMock()
    gateway._delivery_adapter_for.return_value = adapter
    return gateway, adapter


def run(event, gateway):
    return asyncio.run(plugin._on_pre_gateway_dispatch(event=event, gateway=gateway, session_store=None))


MAPPING_PAGE = """---
title: Merchant to payee mappings
created: 2026-10-11
updated: 2026-10-11
type: entity
---

# Merchant to payee mappings

## Mappings

| Merchant key | Payee | Category override | Status | Source |
|---|---|---|---|---|
| `Alpha Cafe` | Food |  | confirmed | L1 |
| `Beta Mart` | Groceries |  | confirmed | L2 |

## Not migrated

- nothing
"""


def make_wiki():
    tmp = tempfile.TemporaryDirectory()
    root = Path(tmp.name)
    (root / "entities/accounts").mkdir(parents=True)
    (root / "entities/accounts/merchant-payee-mappings.md").write_text(MAPPING_PAGE)
    (root / "log.md").write_text("# Log\n")
    return tmp, root


class LearningCommandsPluginTest(unittest.TestCase):
    def setUp(self):
        self._wiki_tmp, self.wiki = make_wiki()
        self.addCleanup(self._wiki_tmp.cleanup)
        patcher = patch.dict(os.environ, {**ENV, "WIKI_PATH": str(self.wiki)}, clear=False)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.gateway, self.adapter = make_gateway()

    def page(self):
        return (self.wiki / "entities/accounts/merchant-payee-mappings.md").read_text()

    def test_signature_matches_the_javascript_vector(self):
        action, offer_id, signature = VECTOR
        self.assertEqual(plugin.sign(action, offer_id, TOKEN), signature)
        self.assertEqual(plugin.sign(action, offer_id.lower(), TOKEN), signature)

    def test_register_hooks_pre_gateway_dispatch(self):
        ctx = MagicMock()
        plugin.register(ctx)
        ctx.register_hook.assert_called_once_with("pre_gateway_dispatch", plugin._on_pre_gateway_dispatch)

    def test_command_regex(self):
        for text in ("/remember_abc123", "/forget_a", "/remember_abc123@MyBot", "/forget_abc \n"):
            self.assertTrue(plugin._COMMAND_RE.match(text), text)
        for text in ("/remember_", "/remember_ABC", "/remember_" + "a" * 17, "/remember_abc extra",
                     "remember_abc", "/confirm_abc", "/remember_a-b", "hi /remember_abc"):
            self.assertIsNone(plugin._COMMAND_RE.match(text), text)

    def test_command_calls_tracker_with_signed_request_and_skips(self):
        with patch.object(plugin, "_call_tracker", return_value=(200, {
            "ok": True, "result": "remembered", "descriptor": "360 SAVE BONUS", "payee": "Bank Interest",
        })) as call:
            result = run(make_event("/remember_abcdefgh"), self.gateway)
        self.assertEqual(result["action"], "skip")
        call.assert_called_once_with("remember", "abcdefgh", TOKEN)
        self.adapter.send.assert_awaited_once_with(
            CHAT,
            'Remembered: "360 SAVE BONUS" is Bank Interest; wiki not updated: '
            'requires an agent:hermes board issue with source, what was checked live, and when',
        )

    def test_request_headers_and_body(self):
        captured = {}

        class Response:
            status = 200

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def read(self):
                return b'{"ok": true}'

        def fake_urlopen(request, timeout):
            captured["url"] = request.full_url
            captured["headers"] = {k.lower(): v for k, v in request.header_items()}
            captured["body"] = json.loads(request.data)
            return Response()

        with patch.object(plugin.urllib.request, "urlopen", fake_urlopen):
            plugin._call_tracker("remember", "abcdefgh", TOKEN)
        self.assertEqual(captured["url"], "http://expense-tracker:8080/learning/answer")
        self.assertEqual(captured["body"], {"id": "ABCDEFGH", "action": "remember"})
        self.assertEqual(captured["headers"]["x-learning-signature"], VECTOR[2])

    def test_url_override(self):
        with patch.dict(os.environ, {"LEARNING_ANSWER_URL": "http://localhost:9/x"}):
            captured = {}

            def fake_urlopen(request, timeout):
                captured["url"] = request.full_url
                raise OSError("down")

            with patch.object(plugin.urllib.request, "urlopen", fake_urlopen):
                with self.assertRaises(OSError):
                    plugin._call_tracker("forget", "abc", TOKEN)
        self.assertEqual(captured["url"], "http://localhost:9/x")

    def test_loan_signature_matches_the_javascript_vector(self):
        # Shared with modules/portfolio-tracker/tests/loan-jev-482.test.js (#482).
        self.assertEqual(
            plugin.sign_loan("loan", "abc12345", "test-token"),
            "b8c7e3e4d8976c97c688b3851d4ed7ce0f287169ddbdd8bf652226aaee1f7e57",
        )
        self.assertEqual(
            plugin.sign_loan("loan", "ABC12345", "test-token"),
            plugin.sign_loan("loan", "abc12345", "test-token"),
        )

    def test_loan_command_regex(self):
        for text in ("/loan_abc12345", "/notloan_a", "/loan_abc12345@MyBot"):
            self.assertTrue(plugin._COMMAND_RE.match(text), text)
        for text in ("/loan_", "/loan_ABC", "/notaloan_abc"):
            self.assertIsNone(plugin._COMMAND_RE.match(text), text)

    def test_loan_request_headers_and_body(self):
        captured = {}

        class Response:
            status = 200

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def read(self):
                return b'{"ok": true}'

        def fake_urlopen(request, timeout):
            captured["url"] = request.full_url
            captured["headers"] = {k.lower(): v for k, v in request.header_items()}
            captured["body"] = json.loads(request.data)
            return Response()

        with patch.object(plugin.urllib.request, "urlopen", fake_urlopen):
            plugin._call_tracker("loan", "abcdefgh", TOKEN)
        self.assertEqual(captured["url"], "http://portfolio-tracker:8081/loan/answer")
        self.assertEqual(captured["body"], {"id": "ABCDEFGH", "action": "loan"})
        self.assertEqual(captured["headers"]["x-loan-signature"], plugin.sign_loan("loan", "abcdefgh", TOKEN))

    def test_loan_url_override(self):
        with patch.dict(os.environ, {"LOAN_ANSWER_URL": "http://localhost:9/loan"}):
            captured = {}

            def fake_urlopen(request, timeout):
                captured["url"] = request.full_url
                raise OSError("down")

            with patch.object(plugin.urllib.request, "urlopen", fake_urlopen):
                with self.assertRaises(OSError):
                    plugin._call_tracker("notloan", "abc", TOKEN)
        self.assertEqual(captured["url"], "http://localhost:9/loan")

    def test_loan_command_calls_tracker_and_replies(self):
        with patch.object(plugin, "_call_tracker", return_value=(200, {
            "ok": True, "result": "loan", "name": "Mari Loan",
        })) as call:
            result = run(make_event("/loan_abcdefgh"), self.gateway)
        self.assertEqual(result["action"], "skip")
        call.assert_called_once_with("loan", "abcdefgh", TOKEN)
        self.adapter.send.assert_awaited_once_with(
            CHAT,
            'Counted as a loan: "Mari Loan" from the next sync; wiki not updated: '
            'requires an agent:hermes board issue with source, what was checked live, and when',
        )

    def test_forget_and_expired_and_failure_replies(self):
        cases = [
            ("/forget_abc", (200, {"ok": True, "result": "forgotten", "descriptor": "X", "payee": "Y"}),
             'Not remembered: "X"'),
            ("/remember_abc", (404, {"ok": False, "reason": "expired"}), plugin._EXPIRED),
            ("/remember_abc", (500, {"ok": False, "reason": "not_saved"}), plugin._FAILED),
            ("/remember_abc", (403, {"ok": False}), plugin._FAILED),
        ]
        for text, tracker, expected in cases:
            gateway, adapter = make_gateway()
            with patch.object(plugin, "_call_tracker", return_value=tracker):
                self.assertEqual(run(make_event(text), gateway)["action"], "skip")
            adapter.send.assert_awaited_once_with(CHAT, expected)

    def test_tracker_error_replies_and_does_not_raise(self):
        with patch.object(plugin, "_call_tracker", side_effect=OSError("down")):
            result = run(make_event("/remember_abc"), self.gateway)
        self.assertEqual(result["action"], "skip")
        self.adapter.send.assert_awaited_once_with(CHAT, plugin._FAILED)

    def test_reply_failure_does_not_raise(self):
        self.adapter.send.side_effect = RuntimeError("telegram down")
        with patch.object(plugin, "_call_tracker", return_value=(200, {"ok": True, "result": "forgotten"})):
            self.assertEqual(run(make_event("/forget_abc"), self.gateway)["action"], "skip")

    def test_dots_owner_command_is_answered_in_dots(self):
        with patch.object(plugin, "_call_tracker", return_value=(200, {
            "ok": True, "result": "forgotten", "descriptor": "X", "payee": "Y",
        })) as call:
            result = run(make_event("/forget_abc", platform="dots", chat_id="owner", user_id="owner"), self.gateway)
        self.assertEqual(result["action"], "skip")
        call.assert_called_once_with("forget", "abc", TOKEN)
        self.adapter.send.assert_awaited_once_with("owner", 'Not remembered: "X"')

    def test_everything_else_passes_through_without_calling_the_tracker(self):
        events = [
            make_event("hello"),
            make_event("/remember_abc", platform="slack"),
            make_event("/remember_abc", platform="dots", chat_id="owner", user_id="someone"),
            make_event("/remember_abc", chat_id="999"),
            make_event("/remember_abc", user_id="555"),
            make_event("/remember_abc extra"),
            make_event(None),
            SimpleNamespace(),
        ]
        with patch.object(plugin, "_call_tracker") as call:
            for event in events:
                self.assertIsNone(run(event, self.gateway), event)
        call.assert_not_called()
        self.adapter.send.assert_not_awaited()

    def test_unconfigured_env_passes_through(self):
        for missing in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_HOME_CHANNEL", "TELEGRAM_ALLOWED_USERS"):
            env = {k: v for k, v in ENV.items() if k != missing}
            with patch.dict(os.environ, env, clear=False):
                os.environ.pop(missing, None)
                with patch.object(plugin, "_call_tracker") as call:
                    self.assertIsNone(run(make_event("/remember_abc"), self.gateway), missing)
                call.assert_not_called()


class ChatWikiGateTest(unittest.TestCase):
    """Chat learning commands never bypass the board-only wiki rule."""

    def setUp(self):
        self._tmp, self.wiki = make_wiki()
        self.addCleanup(self._tmp.cleanup)
        patcher = patch.dict(os.environ, {**ENV, "WIKI_PATH": str(self.wiki)}, clear=False)
        patcher.start()
        self.addCleanup(patcher.stop)

    def page(self):
        return (self.wiki / "entities/accounts/merchant-payee-mappings.md").read_text()

    def test_remember_reply_requires_a_proven_board_request(self):
        gateway, adapter = make_gateway()
        before = self.page()
        with patch.object(plugin, "_call_tracker", return_value=(200, {
            "ok": True, "result": "remembered", "descriptor": "A|B", "payee": "Food",
        })):
            run(make_event("/remember_abc"), gateway)
        adapter.send.assert_awaited_once_with(
            CHAT,
            'Remembered: "A|B" is Food; wiki not updated: requires an agent:hermes board issue '
            'with source, what was checked live, and when',
        )
        self.assertEqual(self.page(), before)

    def test_remember_reply_keeps_the_category_without_a_wiki_write(self):
        gateway, adapter = make_gateway()
        before = self.page()
        with patch.object(plugin, "_call_tracker", return_value=(200, {
            "ok": True, "result": "remembered", "descriptor": "Gamma Diner", "payee": "Food", "category": "Snacks",
        })):
            run(make_event("/remember_abc"), gateway)
        adapter.send.assert_awaited_once_with(
            CHAT,
            'Remembered: "Gamma Diner" is Food, category Snacks; wiki not updated: '
            'requires an agent:hermes board issue with source, what was checked live, and when',
        )
        self.assertEqual(self.page(), before)

    def test_forget_never_touches_the_wiki(self):
        gateway, _ = make_gateway()
        before = self.page()
        with patch.object(plugin, "_call_tracker", return_value=(200, {
            "ok": True, "result": "forgotten", "descriptor": "Gamma", "payee": "Food",
        })):
            run(make_event("/forget_abc"), gateway)
        self.assertEqual(self.page(), before)


if __name__ == "__main__":
    unittest.main()
