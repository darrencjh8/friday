"""Email-intake owner messages and /replay (issue #783, cutover PR 2).

Synthetic mail only: no real sender, merchant, person or account data.
"""

import asyncio
import importlib.util
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "email-intake"))

from test_email_intake import good_answer, make_mail  # noqa: E402
from test_email_intake_dispatch import FakeTracker, Harness, StoringImap  # noqa: E402

from intake import notify  # noqa: E402

PLUGIN_PATH = Path(__file__).resolve().parents[1] / "plugins/intake-commands/__init__.py"
spec = importlib.util.spec_from_file_location("intake_commands_plugin", PLUGIN_PATH)
commands = importlib.util.module_from_spec(spec)
spec.loader.exec_module(commands)

CHAT = "4242"


class FakeTelegram:
    def __init__(self, fail=0, reject=()):
        self.sent = []
        self.fail = fail
        self.reject = set(reject)
        self.request_ids = []

    def __call__(self, text, request_id=None):
        self.request_ids.append(request_id)
        if text in self.reject:
            return notify.REJECTED
        if self.fail:
            self.fail -= 1
            return notify.RETRY
        self.sent.append(text)
        return notify.SENT


class ComposeTest(unittest.TestCase):
    def test_offer_text_names_the_example_and_the_category(self):
        text = notify.offer_text({"id": "ABCD1234", "descriptor": "ALPHA CAFE", "example": "ALPHA CAFE@T3",
                                  "payee": "Food", "category": "Snacks"})
        self.assertIn('Remember "ALPHA CAFE" (from ALPHA CAFE@T3) as Food, category Snacks?', text)
        self.assertIn("/remember_abcd1234", text)

    def test_offer_uses_the_tracker_wording_and_lowercase_commands(self):
        text = notify.offer_text({"id": "ABCD1234", "descriptor": "ALPHA CAFE", "payee": "Alpha Cafe"})
        self.assertEqual(text, 'Remember "ALPHA CAFE" as Alpha Cafe? Tap /remember_abcd1234 or /forget_abcd1234. '
                               "Nothing is saved until you choose.")

    def test_review_notice_offers_the_three_replays_and_masks_long_numbers(self):
        text = notify.review_text("bank.example", "Alert for card 0000000000000000", "0123456789abcdef")
        self.assertIn("bank.example", text)
        self.assertNotIn("0000000000000000", text)
        for suffix in ("tx", "stmt", "pf"):
            self.assertIn(f"/replay_0123456789_{suffix}", text)

    def test_review_notice_names_the_documents_the_email_lists(self):
        body = "Dear Customer,\nYour eDocument(s) are ready for viewing:\n • Unit Trust/ETF: Redemption \nTo view..."
        text = notify.review_text("dbs.com", "Your eDocument(s) are ready for viewing", "0123456789abcdef", body)
        self.assertIn('"Your eDocument(s) are ready for viewing" (Unit Trust/ETF: Redemption).', text)

    def test_review_notice_says_what_jev_thinks_the_document_is(self):
        text = notify.review_text("uob.com.sg", "eStatement ready", "0123456789abcdef", "",
                                  "a credit card statement")
        self.assertIn('"eStatement ready". It looks like a credit card statement. Book it with', text)

    def test_html_list_items_become_bullets(self):
        from intake import mail
        text = mail._html_to_text("<p>Ready:</p><ul><li><b>Unit Trust/ETF: Redemption</b></li></ul><p>Login</p>")
        self.assertIn("• Unit Trust/ETF: Redemption", text)


class LiveMessagesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def harness(self, imap, answer, tracker=None):
        h = Harness(self.tmp.name, imap, answer, "live", booked=lambda validity: set(), tracker=tracker)
        self.addCleanup(h.journal.close)
        h.journal.checkpoint("INBOX", 1, 0, account="acct")
        self.telegram = FakeTelegram()
        self.dots = FakeTelegram()
        self.offers = FakeTelegram()
        h.outbox = notify.Outbox(h.journal, self.telegram, dots=self.dots, offers=self.offers)
        return h

    def run_all(self, h):
        h.run()
        h.outbox.flush()

    def test_a_booking_sends_the_tracker_message_and_offer_once(self):
        tracker = FakeTracker({"http://expense.test/process/transaction": {
            "status": "processed", "action": "insert", "messages": ["S$5.00 at Alpha Cafe, logged"],
            "mapping_candidate": {"id": "ABCD1234", "descriptor": "ALPHA CAFE", "payee": "Alpha Cafe"}}})
        h = self.harness(StoringImap({"INBOX": [(5, make_mail())]}), good_answer(), tracker)
        self.run_all(h)
        self.run_all(h)
        # The booking goes to Dots; the offer goes to the learning-offer route, which Dots shows as a card.
        self.assertEqual(self.dots.sent, ["S$5.00 at Alpha Cafe, logged"])
        self.assertEqual(self.telegram.sent, [])
        self.assertEqual(len(self.offers.sent), 1)
        self.assertIn("/remember_abcd1234", self.offers.sent[0])
        self.assertNotIn("Alpha Cafe, logged", self.offers.sent[0])

    def test_a_portfolio_booking_is_confirmed(self):
        tracker = FakeTracker({"http://portfolio.test/process/portfolio": {
            "status": "processed", "action": "completed", "messages": ["Bought 1 ALPHA, logged"]}})
        h = self.harness(StoringImap({"INBOX": [(5, make_mail())]}), good_answer("portfolio"), tracker)
        self.run_all(h)
        self.assertEqual(self.dots.sent, ["Bought 1 ALPHA, logged"])

    def silent_for(self, status):
        tracker = FakeTracker({"http://expense.test/process/transaction": {
            "status": status, "messages": ["Already booked earlier"]}})
        h = self.harness(StoringImap({"INBOX": [(5, make_mail())]}), good_answer(), tracker)
        self.run_all(h)
        self.assertEqual(self.dots.sent + self.telegram.sent, [])

    def test_mail_already_booked_stays_silent(self):
        self.silent_for("duplicate")

    def test_skipped_mail_stays_silent(self):
        self.silent_for("skipped")

    def test_a_booking_that_needs_the_owner_is_sent(self):
        tracker = FakeTracker({"http://expense.test/process/transaction": {
            "status": "needs_confirmation", "action": "notified", "messages": ["Held: transfer not booked"]}})
        h = self.harness(StoringImap({"INBOX": [(5, make_mail())]}), good_answer(), tracker)
        self.run_all(h)
        self.assertEqual(self.dots.sent, ["Held: transfer not booked"])

    def test_a_statement_summary_is_still_sent(self):
        tracker = FakeTracker({"http://expense.test/process/statement": {
            "status": "processed", "action": "completed", "messages": ["Statement: 2 outliers booked"]}})
        h = self.harness(StoringImap({"INBOX": [(5, make_mail())]}), good_answer(subtype="statement"), tracker)
        self.run_all(h)
        self.assertEqual(self.dots.sent, ["Statement: 2 outliers booked"])

    def test_a_silent_duplicate_sends_nothing(self):
        tracker = FakeTracker({"http://expense.test/process/transaction": {"status": "duplicate", "messages": []}})
        h = self.harness(StoringImap({"INBOX": [(5, make_mail())]}), good_answer(), tracker)
        self.run_all(h)
        self.assertEqual(self.telegram.sent, [])

    def test_a_final_failure_is_reported_and_retries_are_not(self):
        tracker = FakeTracker({"http://expense.test/process/transaction": {
            "status": "failed", "reason": "error", "messages": ["LLM unavailable; it will be retried."]}})
        h = self.harness(StoringImap({"INBOX": [(5, make_mail())]}), good_answer(), tracker)
        self.run_all(h)
        self.assertEqual(self.dots.sent, [])  # first attempt failed: retried, not reported
        self.run_all(h)
        self.run_all(h)
        self.assertEqual(len(self.dots.sent), 1)
        self.assertIn("unread", self.dots.sent[0])
        self.assertEqual(self.telegram.sent, [])

    def test_uncertain_mail_asks_for_review_with_replay_commands(self):
        h = self.harness(StoringImap({"INBOX": [(5, make_mail())]}), good_answer("uncertain"))
        self.run_all(h)
        self.assertEqual(h.tracker.calls, [])
        self.assertEqual(self.telegram.sent, [])
        self.assertEqual(len(self.offers.sent), 1)
        self.assertIn("/replay_", self.offers.sent[0])

    def test_an_encrypted_statement_is_reported_as_blocked(self):
        from test_email_intake import ENCRYPTED_PDF
        h = self.harness(StoringImap({"INBOX": [(5, make_mail(pdf=ENCRYPTED_PDF))]}), good_answer())
        self.run_all(h)
        self.assertEqual(len(self.dots.sent), 1)
        self.assertIn("password-protected", self.dots.sent[0])

    def test_a_review_request_failure_is_retried_until_delivered_once(self):
        h = self.harness(StoringImap({"INBOX": [(5, make_mail())]}), good_answer("uncertain"))
        self.offers.fail = 1
        self.run_all(h)
        self.assertEqual(self.offers.sent, [])
        h.outbox.flush()
        h.outbox.flush()
        self.assertEqual(len(self.offers.sent), 1)

    def test_a_crash_after_booking_still_marks_read_and_reports_next_run(self):
        imap = StoringImap({"INBOX": [(5, make_mail())]})
        tracker = FakeTracker({"http://expense.test/process/transaction": {
            "status": "needs_confirmation", "action": "notified", "messages": ["Held"]}})
        h = self.harness(imap, good_answer(), tracker)
        real = h.journal.queue_notification
        calls = []

        def crash_once(key, text):
            calls.append(key)
            if len(calls) == 1:
                raise sqlite3.OperationalError("database is locked")
            return real(key, text)

        h.journal.queue_notification = crash_once
        self.run_all(h)
        self.assertEqual(imap.seen, [("INBOX", 5)])
        self.run_all(h)
        self.assertEqual(len(h.tracker.calls), 1)
        self.assertEqual(len(self.dots.sent), 1)

    def test_a_silent_result_is_not_looked_up_again(self):
        tracker = FakeTracker({"http://expense.test/process/transaction": {"status": "duplicate", "messages": []}})
        imap = StoringImap({"INBOX": [(5, make_mail())]})
        h = self.harness(imap, good_answer(), tracker)
        self.run_all(h)
        fetches = sum(1 for c in imap.commands if c[:2] == ("UID", "FETCH"))
        self.run_all(h)
        self.assertEqual(sum(1 for c in imap.commands if c[:2] == ("UID", "FETCH")), fetches)

    def test_replay_books_an_uncertain_email_as_the_owner_chose(self):
        imap = StoringImap({"INBOX": [(5, make_mail())]})
        h = self.harness(imap, good_answer("uncertain"))
        self.run_all(h)
        evidence = h.journal._db.execute("SELECT evidence_hash FROM messages").fetchone()[0]
        h.journal.request_replay(evidence, "portfolio", "transaction")
        self.run_all(h)
        self.assertEqual([c[0] for c in h.tracker.calls], ["http://portfolio.test/process/portfolio"])
        self.assertEqual(imap.seen, [("INBOX", 5)])
        self.run_all(h)
        self.assertEqual(len(h.tracker.calls), 1)


class OutboxWiringTest(unittest.TestCase):
    def test_shadow_never_builds_an_outbox(self):
        from intake import service
        env = {"EMAIL_INTAKE_MODE": "shadow", "IMAP_HOST": "h", "IMAP_USERNAME": "u", "IMAP_PASSWORD": "p",
               "JEV_API_KEY": "k", "HERMES_WEBHOOK_SECRET": "s", "TELEGRAM_BOT_TOKEN": "t",
               "TELEGRAM_HOME_CHANNEL": CHAT}
        with tempfile.TemporaryDirectory() as d:
            env["EMAIL_INTAKE_DATA_DIR"] = d
            runner = service.build_runner(service.load_settings(lambda k, default="": env.get(k, default)))
            self.assertIsNone(runner._outbox)

    def test_live_sends_command_free_messages_to_the_notify_webhook(self):
        from intake import service
        env = {"EMAIL_INTAKE_MODE": "live", "IMAP_HOST": "h", "IMAP_USERNAME": "u", "IMAP_PASSWORD": "p",
               "JEV_API_KEY": "k", "HERMES_WEBHOOK_SECRET": "s", "TELEGRAM_BOT_TOKEN": "t",
               "TELEGRAM_HOME_CHANNEL": CHAT}
        with tempfile.TemporaryDirectory() as d:
            env["EMAIL_INTAKE_DATA_DIR"] = d
            runner = service.build_runner(service.load_settings(lambda k, default="": env.get(k, default)))
            self.addCleanup(runner._dispatcher._journal.close)
            self.assertIsInstance(runner._outbox._dots, notify.WebhookSender)
            self.assertEqual(runner._outbox._dots._url, "http://127.0.0.1:8644/webhooks/notify")
            self.assertEqual(runner._outbox._offers._url, "http://127.0.0.1:8644/webhooks/learning-offer")


class OutboxTest(unittest.TestCase):
    def setUp(self):
        from intake.journal import Journal
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.journal = Journal(Path(self.tmp.name) / "j.db")
        self.addCleanup(self.journal.close)

    def test_a_key_is_delivered_once_even_if_queued_again(self):
        telegram = FakeTelegram()
        outbox = notify.Outbox(self.journal, telegram)
        self.journal.queue_notification("k", "one")
        outbox.flush()
        self.journal.queue_notification("k", "one again")
        outbox.flush()
        self.assertEqual(telegram.sent, ["one"])

    def test_messages_keep_their_order_when_telegram_fails(self):
        telegram = FakeTelegram(fail=1)
        outbox = notify.Outbox(self.journal, telegram)
        self.journal.queue_notification("a", "first")
        self.journal.queue_notification("b", "second")
        outbox.flush()
        self.assertEqual(telegram.sent, [])
        outbox.flush()
        self.assertEqual(telegram.sent, ["first", "second"])


    def test_command_messages_go_to_telegram_and_the_rest_to_dots(self):
        telegram, dots = FakeTelegram(), FakeTelegram()
        outbox = notify.Outbox(self.journal, telegram, dots=dots)
        self.journal.queue_notification("a", "S$5.00 at Alpha Cafe, logged")
        self.journal.queue_notification("b", "Tap /remember_abcd1234 or /forget_abcd1234.")
        self.journal.queue_notification("c", "Book it with /replay_0123456789_tx")
        outbox.flush()
        self.assertEqual(dots.sent, ["S$5.00 at Alpha Cafe, logged"])
        self.assertEqual(len(telegram.sent), 2)

    def test_offers_and_replays_go_to_the_offer_route(self):
        telegram, dots, offers = FakeTelegram(), FakeTelegram(), FakeTelegram()
        outbox = notify.Outbox(self.journal, telegram, dots=dots, offers=offers)
        self.journal.queue_notification("a", "S$5.00 at Alpha Cafe, logged")
        self.journal.queue_notification("b", "Tap /remember_abcd1234 or /forget_abcd1234.")
        self.journal.queue_notification("c", "Book it with /replay_0123456789_tx")
        outbox.flush()
        self.assertEqual(dots.sent, ["S$5.00 at Alpha Cafe, logged"])
        self.assertEqual(offers.sent, ["Tap /remember_abcd1234 or /forget_abcd1234.",
                                       "Book it with /replay_0123456789_tx"])
        self.assertEqual(offers.request_ids, ["b", "c"])
        self.assertEqual(telegram.sent, [])

    def test_dots_messages_carry_their_journal_key_as_request_id(self):
        # #238: a retry after an ambiguous failure reuses the id, so the gateway drops the duplicate.
        telegram, dots = FakeTelegram(), FakeTelegram(fail=1)
        outbox = notify.Outbox(self.journal, telegram, dots=dots)
        self.journal.queue_notification("a", "S$5.00 at Alpha Cafe, logged")
        outbox.flush()
        outbox.flush()
        self.assertEqual(dots.request_ids, ["a", "a"])

    def test_without_dots_everything_stays_on_telegram(self):
        telegram = FakeTelegram()
        outbox = notify.Outbox(self.journal, telegram)
        self.journal.queue_notification("a", "S$5.00 at Alpha Cafe, logged")
        outbox.flush()
        self.assertEqual(telegram.sent, ["S$5.00 at Alpha Cafe, logged"])


class OutboxFailureTest(OutboxTest):
    def test_a_message_telegram_rejects_is_dropped_and_the_rest_still_go(self):
        telegram = FakeTelegram(reject={"bad"})
        outbox = notify.Outbox(self.journal, telegram)
        self.journal.queue_notification("a", "bad")
        self.journal.queue_notification("b", "good")
        outbox.flush()
        outbox.flush()
        self.assertEqual(telegram.sent, ["good"])

    def test_a_long_outage_never_throws_a_message_away(self):
        telegram = FakeTelegram(fail=50)
        outbox = notify.Outbox(self.journal, telegram)
        self.journal.queue_notification("a", "first")
        for _ in range(51):
            outbox.flush()
        self.assertEqual(telegram.sent, ["first"])


class TelegramSenderTest(unittest.TestCase):
    def test_posts_plain_text_to_the_home_chat(self):
        calls = []

        def post(url, body, headers):
            calls.append((url, body))
            return {"ok": True}

        sender = notify.TelegramSender("123:tok", CHAT, post=post)
        self.assertEqual(sender("hello"), notify.SENT)
        self.assertEqual(calls, [("https://api.telegram.org/bot123:tok/sendMessage", {"chat_id": CHAT, "text": "hello"})])

    def test_an_error_is_a_false_return_not_an_exception(self):
        def post(url, body, headers):
            raise OSError("down")

        self.assertEqual(notify.TelegramSender("t", CHAT, post=post)("x"), notify.RETRY)

    def test_a_bad_request_is_a_rejection_not_a_retry(self):
        import urllib.error

        def post(url, body, headers):
            raise urllib.error.HTTPError(url, 400, "Bad Request", {}, None)

        self.assertEqual(notify.TelegramSender("t", CHAT, post=post)("x"), notify.REJECTED)


class WebhookSenderTest(unittest.TestCase):
    def test_posts_the_message_signed_like_notify_user(self):
        import hashlib
        import hmac
        import json
        calls = []

        def post(url, data, headers):
            calls.append((url, data, headers))

        sender = notify.WebhookSender("http://hermes.test/webhooks/notify", "sekret", post=post)
        self.assertEqual(sender("hello"), notify.SENT)
        url, data, headers = calls[0]
        self.assertEqual(url, "http://hermes.test/webhooks/notify")
        self.assertEqual(json.loads(data), {"message": "hello"})
        self.assertEqual(headers["X-Webhook-Signature"],
                         hmac.new(b"sekret", data, hashlib.sha256).hexdigest())
        # The gateway rejects body-only V1; V2 signs "<timestamp>.<body>" with a fresh timestamp.
        import time
        timestamp = headers["X-Webhook-Timestamp"]
        self.assertLessEqual(abs(time.time() - int(timestamp)), 5)
        self.assertEqual(headers["X-Webhook-Signature-V2"],
                         hmac.new(b"sekret", timestamp.encode() + b"." + data, hashlib.sha256).hexdigest())
        self.assertNotIn("X-Request-ID", headers)

    def test_request_id_header_lets_the_gateway_drop_a_retried_duplicate(self):
        calls = []
        sender = notify.WebhookSender("u", "s", post=lambda url, data, headers: calls.append(headers))
        sender("hello", request_id="a")
        self.assertEqual(calls[0]["X-Request-ID"], "email-intake:a")

    def test_an_outage_or_auth_error_is_retried_and_a_bad_request_dropped(self):
        import urllib.error

        def failing(code):
            def post(url, data, headers):
                raise urllib.error.HTTPError(url, code, "x", {}, None)
            return post

        self.assertEqual(notify.WebhookSender("u", "s", post=failing(401))("x"), notify.RETRY)
        self.assertEqual(notify.WebhookSender("u", "s", post=failing(400))("x"), notify.REJECTED)

        def down(url, data, headers):
            raise OSError("down")

        self.assertEqual(notify.WebhookSender("u", "s", post=down)("x"), notify.RETRY)


def make_event(text, chat_id=CHAT, user_id="4242", platform="telegram"):
    source = SimpleNamespace(platform=SimpleNamespace(value=platform), chat_id=chat_id, user_id=user_id)
    return SimpleNamespace(text=text, source=source)


class ReplayCommandTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        from intake.journal import Journal
        self.journal = Journal(Path(self.tmp.name) / "journal.db")
        self.addCleanup(self.journal.close)
        self.evidence = "0123456789" + "a" * 54
        self.journal.record("acct", "INBOX", 1, 5, self.evidence, "", "shadow_uncertain", {"destination": "uncertain"})
        self.env = {"TELEGRAM_HOME_CHANNEL": CHAT, "TELEGRAM_ALLOWED_USERS": "4242",
                    "EMAIL_INTAKE_MODE": "live", "EMAIL_INTAKE_DATA_DIR": self.tmp.name}

    def dispatch(self, text, **event):
        adapter = MagicMock()
        adapter.send = AsyncMock()
        gateway = MagicMock()
        gateway._delivery_adapter_for.return_value = adapter
        with patch.dict(os.environ, self.env, clear=False):
            result = asyncio.run(commands._on_pre_gateway_dispatch(event=make_event(text, **event), gateway=gateway))
        reply = adapter.send.call_args[0][1] if adapter.send.call_args else None
        return result, reply

    def replays(self):
        con = sqlite3.connect(self.journal.path)
        try:
            return con.execute("SELECT evidence_hash, destination, subtype FROM replays").fetchall()
        finally:
            con.close()

    def test_queues_the_chosen_destination_and_skips_the_model(self):
        result, reply = self.dispatch("/replay_0123456789_stmt")
        self.assertEqual(result["action"], "skip")
        self.assertEqual(self.replays(), [(self.evidence, "actual_budget", "statement")])
        self.assertIn("statement", reply)

    def test_the_dots_owner_can_replay(self):
        result, _ = self.dispatch("/replay_0123456789_pf", platform="dots", chat_id="owner", user_id="owner")
        self.assertEqual(result["action"], "skip")
        self.assertEqual(self.replays(), [(self.evidence, "portfolio", "transaction")])

    def test_other_chats_users_and_text_pass_through(self):
        self.assertIsNone(self.dispatch("/replay_0123456789_tx", chat_id="999")[0])
        self.assertIsNone(self.dispatch("/replay_0123456789_tx", user_id="999")[0])
        self.assertIsNone(self.dispatch("hello")[0])
        self.assertEqual(self.replays(), [])

    def test_unknown_or_already_handled_mail_is_refused(self):
        _, reply = self.dispatch("/replay_ffffffffff_tx")
        self.assertIn("not waiting for review", reply)
        self.assertEqual(self.replays(), [])

    def test_mail_that_was_not_uncertain_cannot_be_replayed(self):
        self.journal.record("acct", "INBOX", 1, 6, "abcdef0123" + "b" * 54, "", "shadow_actual_budget",
                            {"destination": "actual_budget"})
        _, reply = self.dispatch("/replay_abcdef0123_tx")
        self.assertIn("not waiting for review", reply)
        self.assertEqual(self.replays(), [])

    def test_shadow_mode_books_nothing(self):
        self.env["EMAIL_INTAKE_MODE"] = "shadow"
        _, reply = self.dispatch("/replay_0123456789_tx")
        self.assertIn("shadow", reply)
        self.assertEqual(self.replays(), [])


if __name__ == "__main__":
    unittest.main()
