"""Networth confirmed events reach the owner once, via the proactive tick.

networth writes `/opt/data/networth/events.json` (fee charged / dividend
paid but untracked); this source surfaces each key once ever (persisted
in cursors, since `seen` is pruned daily), and stays silent for a fee the
wiki waiver lane already covers or one too stale to be news.
"""

from __future__ import annotations

import datetime
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPT = Path(__file__).resolve().parents[2] / "modules" / "hermes" / "scripts" / "proactive-tick.py"
spec = importlib.util.spec_from_file_location("proactive_tick", SCRIPT)
tick = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tick)

TODAY = datetime.date(2026, 8, 10)

FEE = {"key": "networth:fee-charged:alpha-card:2026-07-28",
       "kind": "fee_charged", "title": "Alpha Card annual fee charged",
       "detail": "Alpha Card annual fee of 196.2 SGD posted on 2026-07-29.",
       "date": "2026-07-29", "occurrence": "2026-07-28",
       "card": "Alpha Card", "amount": 196.2, "currency": "SGD"}

DIVIDEND = {"key": "networth:dividend:es3:2026-08-01:100.00",
            "kind": "dividend_received", "title": "ES3 dividend received",
            "date": "2026-08-01", "ex_date": "2026-07-20", "ticker": "ES3",
            "amount": 100.0, "currency": "SGD", "shares": 1000.0,
            "per_share": 0.1}


class TestNetworthEvents(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.events = Path(tmp.name) / "events.json"
        self.reminders = Path(tmp.name) / "reminders.json"
        for name, path in (("NETWORTH_EVENTS", self.events),
                           ("REMINDERS", self.reminders)):
            patcher = mock.patch.object(tick, name, str(path))
            patcher.start()
            self.addCleanup(patcher.stop)

    def write_events(self, events):
        self.events.write_text(json.dumps({"version": 1, "events": events}))

    def source(self, cursors=None):
        return tick.networth_events_source(TODAY, {}, cursors if cursors is not None else {})

    def test_missing_file_is_silent(self):
        self.assertEqual(self.source(), [])

    def test_fresh_event_shown_once_ever(self):
        self.write_events([FEE, DIVIDEND])
        cursors = {}
        items = self.source(cursors)
        self.assertEqual([key for key, _ in items],
                         [FEE["key"], DIVIDEND["key"]])
        self.assertIn("fee_charged", items[0][1])
        self.assertIn("ticker=ES3", items[1][1])
        # A later tick (next day, same file) never repeats them.
        self.assertEqual(self.source(cursors), [])

    def test_unkeyed_events_skipped(self):
        self.write_events([{"kind": "fee_charged", "date": "2026-08-01"}])
        self.assertEqual(self.source(), [])

    def test_waiver_covered_fee_recorded_silently(self):
        self.write_events([FEE])
        self.reminders.write_text(json.dumps({"items": [
            {"key": "waiver-alpha-card", "type": "waiver_check",
             "title": "Ask Alpha Card for the annual fee waiver",
             "action_date": "2026-07-28", "status": "created"}]}))
        cursors = {}
        self.assertEqual(self.source(cursors), [])
        self.assertIn(FEE["key"], cursors["networth_events"])
        # Even if the reminder later closes, the fee never resurfaces.
        self.reminders.write_text(json.dumps({"items": []}))
        self.assertEqual(self.source(cursors), [])

    def test_waiver_for_other_date_does_not_suppress(self):
        self.write_events([FEE])
        self.reminders.write_text(json.dumps({"items": [
            {"key": "waiver-alpha-card", "type": "waiver_check",
             "title": "Ask Alpha Card for the annual fee waiver",
             "action_date": "2025-07-28", "status": "created"}]}))
        self.assertEqual([k for k, _ in self.source()], [FEE["key"]])

    def test_stale_fee_recorded_silently(self):
        stale = dict(FEE, key="networth:fee-charged:alpha-card:2025-07-28",
                     date="2025-07-29", occurrence="2025-07-28")
        self.write_events([stale])
        cursors = {}
        self.assertEqual(self.source(cursors), [])
        self.assertIn(stale["key"], cursors["networth_events"])


if __name__ == "__main__":
    unittest.main()
