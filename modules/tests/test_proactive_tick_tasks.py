"""Issue #320: an expired Google login is one plain line, not a failed tick.

Tasks, mail and calendar share the scripts' login, so all three fail the same way.
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[2] / "modules" / "hermes" / "scripts"

sys.path.insert(0, str(SCRIPTS))
_tspec = importlib.util.spec_from_file_location("proactive_tick", SCRIPTS / "proactive-tick.py")
tick = importlib.util.module_from_spec(_tspec)
_tspec.loader.exec_module(tick)

_agent_page = Path(tempfile.mkdtemp()) / "friday-agent.md"
_agent_page.write_text("- **Friday task list (standing permission):** Friday owns a Google Tasks list named `Friday`.\n")
tick.FRIDAY_AGENT_PAGE = str(_agent_page)

PLAIN_LINE = "Google access is paused — ask me to log in to Google again."


def failing(error):
    """Every Google call fails with `error`."""
    return mock.patch.object(tick.google_mcp, "call", side_effect=error)


class TestFridayTasks(unittest.TestCase):
    def setUp(self):
        tick.friday_tasks.cache_clear()
        self.addCleanup(tick.friday_tasks.cache_clear)

    def test_friday_tasks_expired_login_is_told_apart(self):
        with failing(tick.google_mcp.AuthExpired()):
            with self.assertRaises(tick.google_mcp.AuthExpired):
                tick.friday_tasks()

    def test_friday_tasks_other_failure_still_raises_runtime_error(self):
        with failing(RuntimeError("boom")):
            with self.assertRaises(RuntimeError):
                tick.friday_tasks()


class TestMainPlainLine(unittest.TestCase):
    def setUp(self):
        tick.friday_tasks.cache_clear()
        tick.upcoming_events.cache_clear()
        self.addCleanup(tick.friday_tasks.cache_clear)
        self.addCleanup(tick.upcoming_events.cache_clear)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state = Path(tmp.name) / "state.json"
        patcher = mock.patch.object(tick, "STATE", str(self.state))
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_main(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = tick.main()
        return code, out.getvalue()

    def test_main_reports_plain_line_once_a_day(self):
        with mock.patch.object(tick, "SOURCES", {"tasks": tick.tasks_source}), \
                failing(tick.google_mcp.AuthExpired()):
            code, first = self.run_main()
            self.assertEqual(code, 0)
            self.assertIn(PLAIN_LINE, first)
            self.assertNotIn("ALERT", first)
            code, second = self.run_main()
            self.assertEqual(code, 0)
            self.assertNotIn(PLAIN_LINE, second)

    def test_mail_source_auth_expired_is_plain_line_not_alert(self):
        self.state.write_text(json.dumps({"seen": {}, "cursors": {"gmail": 1}}))
        with mock.patch.object(tick, "SOURCES", {"mail": tick.mail_source}), \
                failing(tick.google_mcp.AuthExpired()):
            code, out = self.run_main()
            self.assertEqual(code, 0)
            self.assertIn(PLAIN_LINE, out)
            self.assertNotIn("ALERT", out)

    def test_calendar_source_auth_expired_is_plain_line_not_alert(self):
        with mock.patch.object(tick, "SOURCES", {"calendar": tick.calendar_source}), \
                failing(tick.google_mcp.AuthExpired()):
            code, out = self.run_main()
            self.assertEqual(code, 0)
            self.assertIn(PLAIN_LINE, out)
            self.assertNotIn("ALERT", out)


if __name__ == "__main__":
    unittest.main()
