"""#85: the missed-nightly alert must not arrive as a proactive-tick failure.

The nightly source found no "Nightly maintenance" session and emitted an
ALERT line; the proactive-tick prompt turns every ALERT line into
[CRON_FAILURE], so Hermes recorded the tick itself as failed and the owner
got "Cron 'proactive-tick' failed". The missed nightly is a heads-up about
another job, not a failure of this one: the source must emit a HEADS-UP line
the prompt relays as a plain message, while real source failures keep their
ALERT line and their [CRON_FAILURE].
"""

from __future__ import annotations

import datetime
import importlib.util
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPT = Path(__file__).resolve().parents[2] / "modules" / "hermes" / "scripts" / "proactive-tick.py"
spec = importlib.util.spec_from_file_location("proactive_tick_85", SCRIPT)
tick = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tick)

SEED = Path(__file__).resolve().parents[2] / "modules" / "hermes" / "50-seed-defaults"

KEY = "nightly:missed"
HEADS_UP = (
    "HEADS-UP: The nightly maintenance run did not reach Friday today "
    "(most likely the nightly run failed or hit a usage limit; Claude's side tracks it)"
)


def proactive_tick_prompt():
    text = SEED.read_text(encoding="utf-8")
    start = 'PROMPT = """The data block above lists what changed'
    _, _, rest = text.partition(start)
    assert rest, "seed no longer has the proactive-tick prompt"
    prompt, _, _ = rest.partition('"""')
    return start + prompt


def epoch(year, month, day, hour, minute=0):
    moment = datetime.datetime(year, month, day, hour, minute, tzinfo=tick.SGT)
    return int(moment.timestamp())


class TestMissedNightlyHeadsUp(unittest.TestCase):
    today = datetime.date(2026, 12, 5)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / "state.db"
        patcher = mock.patch.object(tick, "STATE_DB", str(self.db), create=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.set_now(datetime.datetime(2026, 12, 5, 8, 0, tzinfo=tick.SGT))
        conn = sqlite3.connect(self.db)
        conn.execute("CREATE TABLE sessions (id INTEGER PRIMARY KEY, started_at REAL NOT NULL, source TEXT, created_source TEXT)")
        conn.execute("CREATE TABLE messages (id INTEGER PRIMARY KEY, session_id INTEGER, role TEXT NOT NULL, content TEXT, api_content TEXT, timestamp REAL NOT NULL)")
        conn.commit()
        conn.close()

    def set_now(self, moment):
        class FakeDateTime(datetime.datetime):
            @classmethod
            def now(cls, tz=None):
                return moment

        patcher = mock.patch.object(tick.datetime, "datetime", FakeDateTime)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_missed_nightly_item_is_not_an_alert(self):
        # The repro for #85: at base the source emits an ALERT line, which
        # the prompt turns into [CRON_FAILURE] and Hermes reports as
        # "Cron 'proactive-tick' failed".
        items = tick.nightly_source(self.today, {}, {})
        self.assertEqual(len(items), 1)
        self.assertFalse(items[0][1].startswith("ALERT"))

    def test_missed_nightly_item_is_a_heads_up(self):
        self.assertEqual(tick.nightly_source(self.today, {}, {}), [(KEY, HEADS_UP)])

    def test_missed_nightly_heads_up_still_deduped_once_a_day(self):
        tick.nightly_source(self.today, {}, {})
        seen = {KEY: self.today.isoformat()}
        self.assertEqual(tick.nightly_source(self.today, seen, {}), [])


class TestProactiveTickPrompt(unittest.TestCase):
    def test_prompt_relays_heads_up_as_plain_message(self):
        prompt = proactive_tick_prompt()
        self.assertIn("HEADS-UP", prompt)
        self.assertIn("never a [CRON_FAILURE]", prompt)

    def test_prompt_still_marks_alerts_as_cron_failure(self):
        prompt = proactive_tick_prompt()
        self.assertIn(
            "if the data has any line starting with ALERT, make the first line of your reply exactly [CRON_FAILURE]",
            prompt,
        )


if __name__ == "__main__":
    unittest.main()
