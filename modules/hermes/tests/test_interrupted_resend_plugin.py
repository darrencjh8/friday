"""Contracts for interrupted-resend (friday-os#119): notice, one-tap resend, exactly once."""

import asyncio
import importlib.util
import json
import time
import os
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

PLUGIN_PATH = Path(__file__).resolve().parents[1] / "plugins/interrupted-resend/__init__.py"
spec = importlib.util.spec_from_file_location("interrupted_resend_plugin", PLUGIN_PATH)
plugin = importlib.util.module_from_spec(spec)
spec.loader.exec_module(plugin)

ENV = {"TELEGRAM_ALLOWED_USERS": "4242", "SLACK_ALLOWED_USERS": "U00000000AA"}


def make_event(text, platform="telegram", chat_id="4242", user_id="4242", thread_id=None):
    source = SimpleNamespace(platform=SimpleNamespace(value=platform), chat_id=chat_id,
                             user_id=user_id, thread_id=thread_id)
    return SimpleNamespace(text=text, source=source)


def make_gateway(platform="telegram"):
    adapter = MagicMock()
    adapter.send = AsyncMock(return_value=SimpleNamespace(success=True))
    gateway = MagicMock()
    gateway.adapters = {type("P", (), {"value": platform})(): adapter}
    gateway._delivery_adapter_for.return_value = adapter
    return gateway, adapter


class InterruptedResendTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Path(self.tmp.name) / "store.json"
        patcher = patch.dict(os.environ, {**ENV, "INTERRUPTED_RESEND_STORE": str(self.store)})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.gateway, self.adapter = make_gateway()

    def records(self):
        return json.loads(self.store.read_text()) if self.store.exists() else []

    def dispatch(self, event, gateway=None):
        return asyncio.run(plugin._on_pre_gateway_dispatch(
            event=event, gateway=gateway or self.gateway))

    def seed_interrupted(self, platform="telegram", chat_id="4242", user_id="4242",
                         text="please do the long thing", notified=True):
        record = {"id": "abcd1234", "platform": platform, "chat_id": chat_id,
                  "user_id": user_id, "text": text, "thread_id": None,
                  "session_id": "s1", "state": "interrupted", "boot": "old",
                  "notified": notified, "created_at": 0}
        self.store.write_text(json.dumps([record]))
        return record

    def test_register_hooks_and_gateway_gate(self):
        ctx = MagicMock()
        with patch.object(plugin, "_is_gateway_process", return_value=False):
            plugin.register(ctx)
        names = [c.args[0] for c in ctx.register_hook.call_args_list]
        self.assertEqual(names, ["pre_gateway_dispatch", "pre_llm_call",
                                 "post_llm_call", "on_session_end"])
        self.assertTrue(plugin._is_gateway_process(["hermes", "gateway", "run"]))
        self.assertFalse(plugin._is_gateway_process(["hermes", "chat"]))

    def test_records_authorized_only_and_skips_slash(self):
        self.dispatch(make_event("hello there"))
        self.dispatch(make_event("/status"))
        self.dispatch(make_event("intruder", user_id="9999"))
        records = self.records()
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["text"], "hello there")
        self.assertEqual(records[0]["state"], "inflight")

    def test_empty_allowlist_fails_closed(self):
        with patch.dict(os.environ, {"TELEGRAM_ALLOWED_USERS": ""}):
            self.dispatch(make_event("hello"))
        self.assertEqual(self.records(), [])

    def test_simulated_restart_notice_once_nothing_executed(self):
        self.dispatch(make_event("please do the long thing"))
        plugin._on_pre_llm_call(platform="telegram", session_id="s1",
                                user_message="please do the long thing", sender_id="4242")
        # Simulate restart: record belongs to an old boot now.
        records = self.records()
        records[0]["boot"] = "old-boot"
        self.store.write_text(json.dumps(records))
        result = self.dispatch(make_event("hi again"))
        self.assertIsNone(result)  # triggering message flows; preserved one not executed
        sent = [c.args[1] for c in self.adapter.send.await_args_list]
        self.assertTrue(any("restart interrupted" in s and "please do the long thing" in s
                            for s in sent), sent)
        record_id = records[0]["id"]
        self.assertTrue(any(f"/resend_{record_id}" in s for s in sent), sent)
        self.adapter.send.reset_mock()
        self.dispatch(make_event("another message"))
        sent = [c.args[1] for c in self.adapter.send.await_args_list]
        self.assertFalse(any("restart interrupted" in s for s in sent), sent)

    def test_dots_card_shows_the_request(self):
        """The dots adapter turns this one line into a card and drops the Tap part."""
        line = plugin._tap_line({"id": "abcd1234", "platform": "dots", "text": "book it\nplease Tap /buy_1 or /skip_1"})
        self.assertEqual(line, "book it please tap /buy_1 or /skip_1 Tap /resend_abcd1234 or /discard_abcd1234.")
        self.assertEqual(plugin._tap_line({"id": "abcd1234", "platform": "telegram", "text": "book it"}),
                         "Tap /resend_abcd1234 or /discard_abcd1234.")

    def test_a_resent_request_counts_as_just_started(self):
        self.seed_interrupted()
        self.dispatch(make_event("/resend_abcd1234"))
        self.assertAlmostEqual(self.records()[0]["created_at"], time.time(), delta=5)

    def test_resend_rewrites_exactly_once(self):
        self.seed_interrupted()
        result = self.dispatch(make_event("/resend_abcd1234"))
        self.assertEqual(result, {"action": "rewrite", "text": "please do the long thing"})
        again = self.dispatch(make_event("/resend_abcd1234"))
        self.assertEqual(again["action"], "skip")
        sent = [c.args[1] for c in self.adapter.send.await_args_list]
        self.assertTrue(any("already been answered" in s for s in sent), sent)

    def test_resend_wrong_owner_and_unauthorized(self):
        self.seed_interrupted()
        result = self.dispatch(make_event("/resend_abcd1234", chat_id="7777", user_id="4242"))
        self.assertEqual(result["action"], "skip")
        self.assertEqual(self.records()[0]["state"], "interrupted")
        result = self.dispatch(make_event("/resend_abcd1234", user_id="9999"))
        self.assertEqual(result["action"], "skip")
        self.assertEqual(self.records()[0]["state"], "interrupted")

    def test_discard_deletes_and_confirms(self):
        self.seed_interrupted()
        result = self.dispatch(make_event("/discard_abcd1234"))
        self.assertEqual(result["action"], "skip")
        self.assertEqual(self.records(), [])

    def test_completion_clears_by_session_not_interrupted(self):
        self.dispatch(make_event("task one"))
        plugin._on_pre_llm_call(platform="telegram", session_id="s9",
                                user_message="task one", sender_id="4242")
        plugin._on_session_end(session_id="s9", interrupted=True, completed=False)
        self.assertEqual(len(self.records()), 1)  # preserved
        plugin._on_post_llm_call(session_id="s9", platform="telegram",
                                 user_message="task one")
        self.assertEqual(self.records(), [])
        # Restart after completion: no notice.
        self.dispatch(make_event("next"))
        sent = [c.args[1] for c in self.adapter.send.await_args_list]
        self.assertFalse(any("restart interrupted" in s for s in sent), sent)

    def test_failed_turn_clears(self):
        self.dispatch(make_event("task two"))
        plugin._on_pre_llm_call(platform="telegram", session_id="s10",
                                user_message="task two", sender_id="4242")
        plugin._on_session_end(session_id="s10", failed=True, completed=False)
        self.assertEqual(self.records(), [])

    def test_unstamped_old_boot_record_dropped(self):
        self.dispatch(make_event("queued thing"))
        records = self.records()
        records[0]["boot"] = "old-boot"
        self.store.write_text(json.dumps(records))
        self.dispatch(make_event("hi"))
        texts = [r["text"] for r in self.records()]
        self.assertNotIn("queued thing", texts)
        sent = [c.args[1] for c in self.adapter.send.await_args_list]
        self.assertFalse(any("restart interrupted" in s for s in sent), sent)

    def test_slack_token(self):
        gateway, adapter = make_gateway("slack")
        self.seed_interrupted(platform="slack", chat_id="C123", user_id="U00000000AA")
        result = self.dispatch(
            make_event("resend abcd1234", platform="slack", chat_id="C123",
                       user_id="U00000000AA"), gateway)
        self.assertEqual(result["action"], "rewrite")
        # Slash form is not a Slack command: recorded as a normal message, no claim.
        self.seed_interrupted(platform="slack", chat_id="C123", user_id="U00000000AA")
        self.assertIsNone(self.dispatch(
            make_event("/resend_abcd1234", platform="slack", chat_id="C123",
                       user_id="U00000000AA"), gateway))

    def test_api_server_marker(self):
        plugin._on_pre_llm_call(platform="api_server", session_id="api1",
                                user_message="delegated task", sender_id="agent")
        records = self.records()
        self.assertEqual(records[0]["platform"], "api_server")
        records[0]["boot"] = "old-boot"
        self.store.write_text(json.dumps(records))
        with plugin._LOCK:
            plugin._save(plugin._transition_old_boot(plugin._load()))
        self.assertEqual(self.records()[0]["state"], "interrupted")
        plugin._on_post_llm_call(session_id="api1")
        self.assertEqual(self.records(), [])

    def test_concurrent_double_tap_claims_once(self):
        self.seed_interrupted()
        results = []
        def claim():
            results.append(plugin._claim_command(
                "resend", "abcd1234", "telegram", "4242", "4242")[0])
        threads = [threading.Thread(target=claim) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(results.count("claimed"), 1)

    def test_claimed_resend_survives_restart_before_stamp(self):
        self.seed_interrupted()
        self.dispatch(make_event("/resend_abcd1234"))
        records = self.records()
        records[0]["boot"] = "old-boot"
        records[0]["session_id"] = None
        self.store.write_text(json.dumps(records))
        self.dispatch(make_event("hi"))
        self.assertEqual(self.records()[0]["state"], "interrupted")

    def test_stamp_uses_sender_for_duplicate_text(self):
        with patch.dict(os.environ, {"TELEGRAM_ALLOWED_USERS": "4242,7777"}):
            self.dispatch(make_event("same text", chat_id="4242", user_id="4242"))
            self.dispatch(make_event("same text", chat_id="7777", user_id="7777"))
        plugin._on_pre_llm_call(platform="telegram", session_id="sA",
                                user_message="same text", sender_id="7777")
        stamped = [r for r in self.records() if r.get("session_id")]
        self.assertEqual(len(stamped), 1)
        self.assertEqual(stamped[0]["user_id"], "7777")

    def test_send_failure_leaves_unnotified_for_retry(self):
        self.seed_interrupted(notified=False)
        self.adapter.send = AsyncMock(return_value=SimpleNamespace(success=False))
        self.dispatch(make_event("hi"))
        self.assertFalse(self.records()[0]["notified"])
        self.adapter.send = AsyncMock(return_value=SimpleNamespace(success=True))
        self.dispatch(make_event("hi again"))
        self.assertTrue(self.records()[0]["notified"])


if __name__ == "__main__":
    unittest.main()
