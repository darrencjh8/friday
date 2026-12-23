"""Dots offer cards: a Remember/Forget tap is answered even while Friday is mid-turn.

Runs inside the Hermes image (the adapter imports gateway internals):
    python3 -m unittest /path/to/test_dots_offer_card.py
"""

import asyncio
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

sys.path.append("/opt/hermes")
from plugins.platforms.dots.adapter import DotsAdapter  # noqa: E402


def tap(card_id, hook_result):
    adapter = object.__new__(DotsAdapter)
    adapter._history = MagicMock()
    adapter._history.get.return_value = {"type": "approval", "chat": "owner"}
    adapter._push = AsyncMock()
    adapter.handle_message = AsyncMock()
    adapter._source = lambda chat, *_args: SimpleNamespace(chat_id=chat, user_id="owner")
    adapter._activities = {}
    adapter.send = AsyncMock()
    adapter.gateway_runner = MagicMock()
    adapter.gateway_runner._hm_pre_gateway_dispatch_hook = AsyncMock(return_value=hook_result)
    asyncio.run(adapter._on_approval({"approval_id": card_id, "choice": "once"}))
    return adapter


class OfferCardTap(unittest.TestCase):
    def test_remember_answered_by_the_plugin_never_reaches_the_agent(self):
        # A busy session would take the tap as a steer, which skips pre_gateway_dispatch.
        adapter = tap("learn_tssdh96w", None)
        event = adapter.gateway_runner._hm_pre_gateway_dispatch_hook.await_args.args[0]
        self.assertEqual(event.text, "/remember_tssdh96w")
        adapter.handle_message.assert_not_awaited()

    def test_remember_the_plugin_lets_through_still_goes_to_the_agent(self):
        adapter = tap("learn_tssdh96w", object())
        self.assertEqual(adapter.handle_message.await_args.args[0].text, "/remember_tssdh96w")

    def test_loan_answered_by_the_plugin_never_reaches_the_agent(self):
        # #482: a loan tap while Friday is mid-turn must run the plugin hook,
        # or /loan_<id> steers the turn and nobody can sign the answer.
        adapter = tap("loan_abc12345", None)
        event = adapter.gateway_runner._hm_pre_gateway_dispatch_hook.await_args.args[0]
        self.assertEqual(event.text, "/loan_abc12345")
        adapter.handle_message.assert_not_awaited()

    def test_loan_the_plugin_lets_through_still_goes_to_the_agent(self):
        adapter = tap("loan_abc12345", object())
        self.assertEqual(adapter.handle_message.await_args.args[0].text, "/loan_abc12345")

    def test_sheet_approval_never_reaches_the_agent(self):
        adapter = tap("sheet_abc12345", None)
        event = adapter.gateway_runner._hm_pre_gateway_dispatch_hook.await_args.args[0]
        self.assertEqual(event.text, "/sheet_abc12345")
        adapter.handle_message.assert_not_awaited()

    def test_buy_goes_to_the_agent(self):
        adapter = tap("muse_12", None)
        adapter.gateway_runner._hm_pre_gateway_dispatch_hook.assert_not_awaited()
        self.assertIn("friday-os#12 is approved", adapter.handle_message.await_args.args[0].text)


class ResendCardTap(unittest.TestCase):
    def test_resend_tap_rewrites_to_preserved_request(self):
        rewritten = SimpleNamespace(text="the original long request")
        adapter = tap("resend_abcd1234", rewritten)
        event = adapter.gateway_runner._hm_pre_gateway_dispatch_hook.await_args.args[0]
        self.assertEqual(event.text, "/resend_abcd1234")
        self.assertEqual(adapter.handle_message.await_args.args[0].text,
                         "the original long request")

    def test_discard_tap_answered_by_plugin(self):
        adapter = object.__new__(DotsAdapter)
        adapter._history = MagicMock()
        adapter._history.get.return_value = {"type": "approval", "chat": "owner"}
        adapter._push = AsyncMock()
        adapter.handle_message = AsyncMock()
        adapter._source = lambda chat, *_args: SimpleNamespace(chat_id=chat, user_id="owner")
        adapter._activities = {}
        adapter.send = AsyncMock()
        adapter.gateway_runner = MagicMock()
        adapter.gateway_runner._hm_pre_gateway_dispatch_hook = AsyncMock(return_value=None)
        asyncio.run(adapter._on_approval({"approval_id": "resend_abcd1234", "choice": "deny"}))
        event = adapter.gateway_runner._hm_pre_gateway_dispatch_hook.await_args.args[0]
        self.assertEqual(event.text, "/discard_abcd1234")
        adapter.handle_message.assert_not_awaited()

    def test_resend_tap_while_busy_keeps_card_tappable(self):
        adapter = tap("resend_abcd1234", SimpleNamespace(text="x"))
        # tap() already ran idle; now busy:
        adapter._activities = {"owner": "thinking"}
        adapter._history.update.reset_mock()
        adapter.gateway_runner._hm_pre_gateway_dispatch_hook.reset_mock()
        asyncio.run(adapter._on_approval({"approval_id": "resend_abcd1234", "choice": "once"}))
        adapter._history.update.assert_not_called()
        adapter.gateway_runner._hm_pre_gateway_dispatch_hook.assert_not_awaited()
        adapter.send.assert_awaited()


if __name__ == "__main__":
    unittest.main()
