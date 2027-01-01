"""Expense-tracker learning offers reach Dots as approval cards.

A "Tap /remember_<id> or /forget_<id>" offer becomes an approval card; Approve
sends /remember_<id> and Refuse /forget_<id> as the owner, once, for the
learning-commands plugin to answer.

Run from the repo root: python -m unittest modules/tests/test_dots_learning_offer.py -v
"""

import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from test_issue_271_quoted_reply import _load_adapter

OFFER = ('Remember "MUNCHI" as Food? Tap /remember_2ygwaxkd or /forget_2ygwaxkd. '
         "Nothing is saved until you choose.")


class LearningOfferCardTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.mod = _load_adapter()
        self.mod.SendResult = lambda **kw: kw
        adapter = self.mod.DotsAdapter.__new__(self.mod.DotsAdapter)
        adapter._history = self.mod._History(Path(self.tmp.name) / "history.db")
        adapter._approvals = {}
        adapter._turns = {}
        adapter._timing = {}
        adapter._activities = {}
        adapter._rooms = {}
        adapter._room_current = {}

        async def no_transcript(chat, content):
            return False

        adapter._attach_transcript = no_transcript
        adapter._log_timing = lambda *a, **k: None
        adapter._known = lambda chat: chat or "owner"
        adapter._source = lambda chat, message_id=None: {"chat_id": chat}
        self.pushed, self.notified, self.handled = [], [], []

        async def push(event):
            self.pushed.append(event)

        async def handle(event):
            self.handled.append(event)

        adapter._push = push
        adapter._notify = lambda *args: self.notified.append(args)
        adapter.handle_message = handle
        self.adapter = adapter

    def send(self, text):
        return asyncio.run(self.adapter.send("owner", text))

    def tap(self, choice, card="learn_2ygwaxkd"):
        asyncio.run(self.adapter._on_approval({"approval_id": card, "choice": choice}))

    def test_an_offer_becomes_an_approval_card_with_a_push(self):
        self.send(OFFER)
        card = self.pushed[0]
        self.assertEqual(card["type"], "approval")
        self.assertEqual(card["approval_id"], "learn_2ygwaxkd")
        self.assertEqual(card["command"], 'Remember "MUNCHI" as Food? Nothing is saved until you choose.')
        self.assertEqual(self.notified[0][:2], ("approval", "learn_2ygwaxkd"))

    def test_each_offer_line_gets_its_own_card(self):
        self.send(OFFER + "\n" + OFFER.replace("2ygwaxkd", "abc"))
        self.assertEqual([e["approval_id"] for e in self.pushed], ["learn_2ygwaxkd", "learn_abc"])

    def test_approve_sends_remember_once(self):
        self.send(OFFER)
        self.tap("once")
        self.tap("once")
        self.assertEqual([e.text for e in self.handled], ["/remember_2ygwaxkd"])
        self.assertEqual(self.handled[0].source, {"chat_id": "owner"})
        self.assertEqual(self.adapter._history.get("learn_2ygwaxkd")["resolved"], "once")

    def hello(self, last_seq):
        """The frames a reconnecting app gets."""
        ws, sent = object(), []

        async def push(event, target=None):
            sent.append(event)

        self.adapter._push = push
        self.adapter._clients = {ws: {"foreground": True, "web": None}}
        self.adapter._agent_name = self.adapter._agent_id = "friday"
        self.adapter._public_activities = lambda: ({}, {})
        self.adapter._dots_payload = lambda: []
        self.adapter._look = None
        with patch.object(self.mod, "_slash_commands", lambda: []):
            asyncio.run(self.adapter._on_frame({"type": "hello", "last_seq": last_seq}, ws))
        return sent

    def test_a_reconnecting_app_learns_a_card_it_already_has_was_answered(self):
        # Answered from the notification while the app was away: the card's seq is not replayed.
        self.send(OFFER)
        seen = self.adapter._history.seq
        self.tap("once")
        sent = self.hello(seen)
        self.assertEqual((sent[0]["type"], sent[0]["history"]), ("welcome", []))
        self.assertEqual(sent[1:], [{"type": "approval_resolved", "approval_id": "learn_2ygwaxkd", "choice": "once"}])

    def test_a_pending_card_and_a_notification_connection_get_no_resolution(self):
        self.send(OFFER)
        self.assertEqual(len(self.hello(self.adapter._history.seq)), 1)
        self.adapter._history.update("learn_2ygwaxkd", resolved="deny")
        # The notification's one-shot socket asks for nothing with a huge last_seq; an old answer
        # must not look like the confirmation of the tap it is about to send.
        self.assertEqual(len(self.hello(2**62)), 1)

    def test_refuse_sends_forget(self):
        self.send(OFFER)
        self.tap("deny")
        self.assertEqual([e.text for e in self.handled], ["/forget_2ygwaxkd"])

    def test_a_card_that_was_never_sent_does_nothing(self):
        self.tap("once", card="learn_zzz")
        self.assertEqual(self.handled, [])

    def test_ordinary_text_stays_a_message(self):
        self.send("S$5.00 at Munchi, logged\n" + OFFER)
        self.assertEqual(self.pushed[0]["type"], "message")
        self.assertEqual(json.dumps(self.pushed[0]).count("/remember_2ygwaxkd"), 1)

    def test_a_sheet_update_becomes_one_card_with_its_summary_on_top(self):
        summary = "Looks normal\nA 60.0% → 60.2%\nCash 50 → 51 SGD"
        self.send(summary + "\nWrites G2 606.00, B4 51.00. Tap /sheet_abc or /nosheet_abc.")
        self.assertEqual(len(self.pushed), 1)
        self.assertEqual(self.pushed[0]["approval_id"], "sheet_abc")
        self.assertEqual(self.pushed[0]["description"], summary)
        self.assertEqual(self.pushed[0]["command"], "Writes G2 606.00, B4 51.00.")
        self.assertEqual(self.notified[0][2], summary + "\nWrites G2 606.00, B4 51.00.")
        self.assertEqual([a["label"] for a in self.pushed[0]["actions"]], ["Approve", "Refuse"])

    def test_other_text_above_a_sheet_offer_stays_a_message(self):
        self.send("The card said:\nWrites G2 606.00. Tap /sheet_abc or /nosheet_abc.")
        self.assertEqual(self.pushed[0]["type"], "message")

    def test_a_muse_request_becomes_a_buy_card(self):
        self.send("USB-C cable (friday-os#12). Tap /buy_12 or /skip_12.")
        card = self.pushed[0]
        self.assertEqual(card["approval_id"], "muse_12")
        self.assertEqual(card["title"], "Muse asks Friday to buy")
        self.assertEqual(card["command"], "USB-C cable (friday-os#12).")
        self.assertEqual([a["label"] for a in card["actions"]], ["Buy", "Refuse"])

    def test_buy_tells_the_agent_once_to_buy_that_issue(self):
        self.send("cable (friday-os#12). Tap /buy_12 or /skip_12.")
        self.tap("once", card="muse_12")
        self.tap("once", card="muse_12")
        self.assertEqual(len(self.handled), 1)
        self.assertIn("darrencjh8/friday-os#12 is approved", self.handled[0].text)
        self.assertIn("shopping skill", self.handled[0].text)

    def test_refuse_tells_the_agent_to_close_and_buy_nothing(self):
        self.send("cable (friday-os#12). Tap /buy_12 or /skip_12.")
        self.tap("deny", card="muse_12")
        self.assertIn("#12 is refused", self.handled[0].text)
        self.assertIn("buy nothing", self.handled[0].text)


REVIEW = ('Needs review: email from dbs.com, "Your eDocument(s) are ready for viewing" (Unit Trust/ETF: Redemption). '
          "Book it with /replay_3830f7bcc6_tx (transaction), /replay_3830f7bcc6_stmt (statement) "
          "or /replay_3830f7bcc6_pf (portfolio), or ignore it.")


class ReviewCardTest(LearningOfferCardTest):
    """An email-intake review request becomes a choice card; a choice sends /replay_<id>_<kind> once."""

    def answer(self, response, card="replay_3830f7bcc6"):
        asyncio.run(self.adapter._on_review(card, response))

    def test_a_review_request_becomes_a_choice_card(self):
        self.send(REVIEW)
        card = self.pushed[0]
        self.assertEqual((card["type"], card["clarify_id"]), ("clarify", "replay_3830f7bcc6"))
        self.assertEqual(card["question"], 'Needs review: email from dbs.com, "Your eDocument(s) are ready for '
                                           'viewing" (Unit Trust/ETF: Redemption).')
        self.assertEqual(card["choices"], ["Transaction", "Statement", "Portfolio", "Ignore"])
        self.assertEqual(self.notified[0][:2], ("clarify", "replay_3830f7bcc6"))

    def test_a_choice_sends_the_replay_command_once(self):
        self.send(REVIEW)
        self.answer("Statement")
        self.answer("Portfolio")
        self.assertEqual([e.text for e in self.handled], ["/replay_3830f7bcc6_stmt"])
        self.assertEqual(self.handled[0].source, {"chat_id": "owner"})

    def test_ignore_sends_nothing_and_closes_the_card(self):
        self.send(REVIEW)
        self.answer("Ignore")
        self.answer("Transaction")
        self.assertEqual(self.handled, [])

    def test_an_unknown_card_or_choice_does_nothing(self):
        self.answer("Transaction", card="replay_ffffffffff")
        self.send(REVIEW)
        self.answer("Pizza")
        self.assertEqual(self.handled, [])


if __name__ == "__main__":
    unittest.main()
