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
            'Remembered: "360 SAVE BONUS" is Bank Interest',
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

    def test_sheet_answers_are_signed_and_reported(self):
        cases = [
            ("sheet", {"ok": True, "result": "sheet-written", "cells": 5}, "Sheet updated: 5 cells written and checked."),
            ("sheet", {"ok": True, "result": "sheet-failed", "errors": ["B4 not updated: HTTP 500"]},
             "Sheet update failed: B4 not updated: HTTP 500"),
            ("nosheet", {"ok": True, "result": "sheet-refused"}, "Refused: the sheet was not changed."),
        ]
        for action, body, expected in cases:
            gateway, adapter = make_gateway()
            response = MagicMock(status=200)
            response.__enter__.return_value = response
            response.read.return_value = json.dumps(body).encode()
            with patch.object(plugin.urllib.request, "urlopen", return_value=response) as urlopen:
                result = run(make_event(f"/{action}_abcdefgh", platform="dots", user_id="owner"), gateway)
            request = urlopen.call_args.args[0]
            self.assertEqual(result["action"], "skip")
            self.assertEqual(request.full_url, "http://portfolio-tracker:8081/sheet/answer")
            self.assertEqual(request.get_header("X-loan-signature"), plugin.sign_loan(action, "abcdefgh", TOKEN))
            adapter.send.assert_awaited_once_with(CHAT, expected)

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
            "ok": True, "result": "loan", "name": "New Loan",
        })) as call:
            result = run(make_event("/loan_abcdefgh"), self.gateway)
        self.assertEqual(result["action"], "skip")
        call.assert_called_once_with("loan", "abcdefgh", TOKEN)
        self.adapter.send.assert_awaited_once_with(
            CHAT,
            'Counted as a loan: "New Loan" from the next sync; wiki not updated: '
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


class RememberWikiWriteTest(unittest.TestCase):
    """The owner's signed /remember tap writes its one mapping row, so the tracker uses it (#783)."""

    def setUp(self):
        self._tmp, self.wiki = make_wiki()
        self.addCleanup(self._tmp.cleanup)
        patcher = patch.dict(os.environ, {**ENV, "WIKI_PATH": str(self.wiki)}, clear=False)
        patcher.start()
        self.addCleanup(patcher.stop)

    def page(self):
        return (self.wiki / plugin._MAPPING_PAGE).read_text()

    def remember(self, **answer):
        gateway, adapter = make_gateway()
        with patch.object(plugin, "_call_tracker", return_value=(200, {"ok": True, "result": "remembered", **answer})):
            run(make_event("/remember_abc"), gateway)
        return adapter.send.await_args.args[1]

    def test_remember_saves_the_row_and_says_so(self):
        reply = self.remember(descriptor="Gamma Diner", payee="Food", category="Snacks")
        self.assertEqual(reply, 'Remembered: "Gamma Diner" is Food, category Snacks')
        table = self.page().split("## Mappings", 1)[1].split("## Not migrated", 1)[0]
        self.assertIn("| `Gamma Diner` | Food | Snacks | confirmed | owner-remember ", table)
        self.assertIn("Gamma Diner -> Food, category Snacks (added)", (self.wiki / "log.md").read_text())

    def test_remember_does_not_claim_success_when_the_row_is_not_saved(self):
        reply = self.remember(descriptor="A|B", payee="Food")
        self.assertEqual(reply, 'Not active yet: "A|B" is Food could not be saved to the wiki (rejected). '
                                "It stays queued for the weekly wiki digest.")
        self.assertEqual(self.page(), MAPPING_PAGE)

    def test_a_missing_page_is_reported_not_raised(self):
        (self.wiki / plugin._MAPPING_PAGE).unlink()
        self.assertIn("(missing)", self.remember(descriptor="Gamma", payee="Food"))

    def test_a_log_failure_does_not_hide_a_saved_row(self):
        (self.wiki / "log.md").unlink()
        (self.wiki / "log.md").mkdir()
        self.assertEqual(self.remember(descriptor="Gamma", payee="Food"), 'Remembered: "Gamma" is Food')
        self.assertIn("| `Gamma` | Food |", self.page())

    def test_same_mapping_is_a_no_op(self):
        self.assertEqual(plugin._write_wiki_mapping("Alpha Cafe", "Food"), "unchanged")
        self.assertEqual(self.page(), MAPPING_PAGE)

    def test_replace_rules(self):
        self.assertEqual(plugin._write_wiki_mapping("Beta Mart", "Groceries", "Snacks"), "replaced")
        # A payee-only answer for the same payee keeps the override.
        self.assertEqual(plugin._write_wiki_mapping("Beta Mart", "Groceries"), "unchanged")
        self.assertIn("| `Beta Mart` | Groceries | Snacks |", self.page())
        # A new payee with no category clears it.
        self.assertEqual(plugin._write_wiki_mapping("Beta Mart", "Food"), "replaced")
        self.assertIn("| `Beta Mart` | Food |  | confirmed |", self.page())
        self.assertEqual(self.page().count("`Beta Mart`"), 1)

    def test_a_tap_revives_a_rejected_row(self):
        # The tracker ignores rejected rows, so leaving one alone would not be "remembered".
        page = self.wiki / plugin._MAPPING_PAGE
        page.write_text(MAPPING_PAGE.replace("| Food |  | confirmed | L1 |", "| Food |  | rejected | L1 |"))
        self.assertEqual(plugin._write_wiki_mapping("Alpha Cafe", "Food"), "replaced")
        self.assertIn("| `Alpha Cafe` | Food |  | confirmed | owner-remember ", self.page())

    def test_rejects_text_that_would_break_the_table_or_carry_a_secret(self):
        for args in (("A`B", "Food"), ("A\nB", "Food"), ("", "Food"), ("X", "Fo|od"), ("x" * 121, "Food"),
                     ("Zeta password is abc", "Misc"), ("DOB Cafe", "Food"), ("Gamma", "Food", "x maps to y"), ("Gamma", "Food", "Fo|od")):
            self.assertEqual(plugin._write_wiki_mapping(*args), "rejected", args)
        self.assertEqual(self.page(), MAPPING_PAGE)

    def test_forget_never_touches_the_wiki(self):
        gateway, _ = make_gateway()
        before = self.page()
        with patch.object(plugin, "_call_tracker", return_value=(200, {
            "ok": True, "result": "forgotten", "descriptor": "Gamma", "payee": "Food",
        })):
            run(make_event("/forget_abc"), gateway)
        self.assertEqual(self.page(), before)


WALLET_PAGE = """---
title: Wallet notifications
updated: 2026-12-29
---

## Settings

- Automatic booking: off

## Notification kinds

| Notification | App | Action | Account | Other account | Status | Source |
|---|---|---|---|---|---|---|

## Notes

- none
"""
LEARN = {"notification": "Payment: You paid RM# to {merchant}", "app": "com.demo.wallet", "action": "spend",
         "account": "Demo Wallet", "other_account": ""}


class WalletCardTest(unittest.TestCase):
    def setUp(self):
        self._wiki_tmp, self.wiki = make_wiki()
        self.addCleanup(self._wiki_tmp.cleanup)
        self.page = self.wiki / "entities/accounts/wallet-notifications.md"
        self.page.write_text(WALLET_PAGE)
        patcher = patch.dict(os.environ, {**ENV, "WIKI_PATH": str(self.wiki)}, clear=False)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.gateway, self.adapter = make_gateway()

    def answer(self, body, status=200, text="/wallet_abcd2345_1", **source):
        with patch.object(plugin, "_post", return_value=(status, body)) as post:
            self.result = run(make_event(text, **source), self.gateway)
        self.post = post
        return [c.args[1] for c in self.adapter.send.await_args_list]

    def test_the_choice_is_signed_and_the_kind_is_learned(self):
        replies = self.answer({"status": "processed", "messages": ["RM12.30 logged"], "learn": LEARN})
        self.assertEqual(self.result["action"], "skip")
        # The signature is shared with modules/expense-tracker/tests/notification.test.js.
        self.assertEqual(self.post.call_args.args[1:4], (
            {"id": "abcd2345", "choice": 1}, "X-Learning-Signature",
            "2086e7290b7b13fae8681df52a1af8e7c9d93aac0dd939885aa25b5363bbc697"))
        self.assertEqual(replies[0], "RM12.30 logged")
        self.assertIn("Learned", replies[1])
        page = self.page.read_text()
        self.assertRegex(page, r"\|---\|\n\| `Payment: You paid RM# to \{merchant\}` \| com\.demo\.wallet \| spend "
                               r"\| Demo Wallet \|  \| confirmed \| owner-tap [\d-]+ \|\n\n## Notes")
        self.assertIn("Automatic booking: off", page)

    def test_a_later_answer_replaces_the_row(self):
        self.answer({"status": "processed", "learn": LEARN})
        self.answer({"status": "skipped", "learn": {**LEARN, "action": "skip", "account": ""}})
        self.assertEqual(self.page.read_text().count("com.demo.wallet"), 1)
        self.assertIn("| skip |", self.page.read_text())

    def test_unsafe_cells_and_a_missing_page_are_reported_not_written(self):
        self.assertEqual(plugin._write_wallet_row({**LEARN, "account": "A | B"}), "rejected")
        self.page.unlink()
        self.assertIn("could not be saved", self.answer({"status": "processed", "learn": LEARN})[-1])

    def test_failures_and_repeats_are_said_plainly(self):
        self.assertIn("/wallet_abcd2345_1", self.answer({"status": "failed"})[-1])
        self.assertIn("expired", self.answer({"status": "invalid", "reason": "expired"})[-1])
        self.assertIn("already answered", self.answer({"status": "processed", "replay": True, "learn": LEARN})[-1])
        self.assertNotIn("com.demo.wallet", self.page.read_text())

    def test_only_the_owner_may_answer(self):
        self.assertEqual(self.answer({}, chat_id="999"), [])
        self.post.assert_not_called()


if __name__ == "__main__":
    unittest.main()
