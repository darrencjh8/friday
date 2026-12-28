"""Dots offer cards: a Remember/Forget tap is answered even while Friday is mid-turn.
Wallet cards: the phone's payment notifications reach the tracker, whose question comes back as a card.

Runs inside the Hermes image (the adapter imports gateway internals):
    python3 -m unittest /path/to/test_dots_offer_card.py
"""

import asyncio
import base64
import io
import json
import os
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

sys.path.append("/opt/hermes")
from plugins.platforms.dots import adapter as adapter_module  # noqa: E402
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


# -- Wallet notifications --

VECTOR = "ec8f380d5a7775f1d505403ac8e7a9c75e98ecba9c4a5fea4f3b7b85477541b7"
FRAME = {"type": "notification", "id": "note-00000001", "app": "com.demo.wallet", "label": "Demo Wallet",
         "title": "Payment", "text": "You paid RM12.30 to Kopi Stall", "posted_at": "2026-12-29T14:03:00+08:00"}
QUESTION = "RM12.30 at Kopi Stall. How should I book it?"
ASK = QUESTION + "\nAnswer /wallet_abcd2345: Spending from Demo Wallet | Ignore this kind | Not now"


def make(web=None):
    adapter = object.__new__(DotsAdapter)
    events = {}
    adapter._history = MagicMock()
    adapter._history.get.side_effect = events.get
    adapter._history.add.side_effect = lambda e: events.setdefault(e["id"], e)
    adapter._history.update.side_effect = lambda i, **f: events[i].update(f)
    adapter._push = AsyncMock()
    adapter._notify = MagicMock()
    adapter._known = lambda chat: chat or "owner"
    adapter._turns = {}
    adapter._log_timing = MagicMock()
    adapter._activity_of = lambda _chat: "idle"
    adapter._room_parts = lambda _chat: None
    adapter.platform = SimpleNamespace(value="dots")
    adapter._source = lambda chat, *_a: SimpleNamespace(chat_id=chat, user_id="owner")
    adapter.handle_message = AsyncMock()
    adapter.gateway_runner = MagicMock()
    adapter.gateway_runner._hm_pre_gateway_dispatch_hook = AsyncMock(return_value=None)
    ws = object()
    adapter._clients = {ws: {"web": web}}
    return adapter, ws, events


def deliver(result, web=None, events=None):
    adapter, ws, stored = make(web)
    stored.update(events or {})
    with patch.object(adapter_module, "_process_notification", side_effect=[result]) as call:
        asyncio.run(adapter._on_notification(FRAME, ws))
    return adapter, stored, call, adapter._push.await_args.args[0]


class Notification(unittest.TestCase):
    def test_the_question_becomes_a_card_and_the_phone_is_told(self):
        _adapter, events, call, last = deliver({"status": "needs_confirmation", "messages": [ASK]})
        self.assertEqual(call.call_args.args[1]["text"], FRAME["text"])
        card = events["wallet_abcd2345"]
        self.assertEqual(card["question"], QUESTION)
        self.assertEqual(card["choices"], ["Spending from Demo Wallet", "Ignore this kind", "Not now"])
        self.assertEqual(last, {"type": "notification", "id": FRAME["id"], "ok": True})

    def test_a_browser_may_not_send_one(self):
        _adapter, _events, call, last = deliver({}, web="session")
        call.assert_not_called()
        self.assertFalse(last["ok"])

    def test_a_failure_is_not_acknowledged_so_the_phone_sends_again(self):
        for result in ({"status": "failed", "reason": "error"}, OSError("down")):
            self.assertFalse(deliver(result)[3]["ok"])

    def test_a_repeated_failure_is_told_once(self):
        failed = {"status": "failed", "reason": "error", "messages": ["Failed to insert RM12.30"]}
        with patch.object(DotsAdapter, "_failed_notes", set()):
            self.assertEqual(len(deliver(failed)[1]), 1)
            self.assertEqual(len(deliver(failed)[1]), 0)

    def test_a_replay_only_shows_a_card_that_never_arrived(self):
        replay = {"status": "needs_confirmation", "replay": True, "messages": ["RM1 logged", ASK]}
        self.assertEqual(list(deliver(replay)[1]), ["wallet_abcd2345"])
        adapter, *_ = deliver(replay, events={"wallet_abcd2345": {"id": "wallet_abcd2345"}})
        adapter._history.add.assert_not_called()

    def test_a_choice_is_answered_once_by_the_plugin(self):
        adapter, _ws, events = make()
        asyncio.run(adapter.send("owner", ASK))
        for choice in ("Something else", "Ignore this kind", "Not now"):
            asyncio.run(adapter._on_wallet("wallet_abcd2345", choice))
        hook = adapter.gateway_runner._hm_pre_gateway_dispatch_hook
        hook.assert_awaited_once()
        self.assertEqual(hook.await_args.args[0].text, "/wallet_abcd2345_1")
        self.assertEqual(events["wallet_abcd2345"]["answered"], "Ignore this kind")
        adapter.handle_message.assert_not_awaited()

    def test_the_request_is_signed_over_the_notification(self):
        sent = {}

        def urlopen(request, timeout):
            sent.update(body=json.loads(request.data), headers=dict(request.header_items()))
            return io.BytesIO(b'{"status": "skipped"}')

        # Shared with modules/expense-tracker/tests/notification.test.js.
        with patch.dict(os.environ, {"HERMES_WEBHOOK_SECRET": "test-secret"}), \
                patch.object(adapter_module.urllib.request, "urlopen", urlopen):
            adapter_module._process_notification("note-00000001", {"app": "a"})
        self.assertEqual(json.loads(base64.b64decode(sent["body"]["evidence"]["notification_b64"])), {"app": "a"})
        self.assertEqual(sent["headers"]["X-process-signature"], VECTOR)


if __name__ == "__main__":
    unittest.main()
