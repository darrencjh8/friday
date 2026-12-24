"""Issue #827: daily wiki reminders target Google Tasks list Planned safely."""

import importlib.util
import tempfile
from pathlib import Path
from unittest import mock
import unittest

SEED = Path(__file__).parents[1] / "hermes" / "50-seed-defaults"
HELPER = Path(__file__).parents[1] / "hermes" / "scripts" / "wiki-reminder-tasks.py"

_spec = importlib.util.spec_from_file_location("wiki_reminder_tasks", HELPER)
wrt = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(wrt)

_agent_page = Path(tempfile.mkdtemp()) / "friday-agent.md"
_agent_page.write_text("- **Reminder task list:** tasks go in the Google Tasks list named `Planned`.\n")
wrt.AGENT_PAGE = str(_agent_page)


class WikiReminderTaskTests(unittest.TestCase):
    def test_daily_cron_targets_planned_with_duplicate_markers(self):
        text = SEED.read_text(encoding="utf-8")
        self.assertIn('"name": "wiki-due-reminders"', text)
        self.assertIn("entities/friday-agent.md", text)
        self.assertNotIn("Planned list", text)
        self.assertIn("wiki-reminder-marker", text)
        self.assertTrue(HELPER.is_file())
        helper = HELPER.read_text(encoding="utf-8")
        self.assertIn("friday-agent.md", helper)
        self.assertNotIn('TASK_LIST = "Planned"', helper)
        self.assertIn("wiki-reminder-marker", helper)

    def test_reminder_jobs_use_payment_handling_classes(self):
        # friday-os#93: class meanings live only on the recurring-payments
        # wiki page (Handling classes paragraph); the seeded prompts point
        # there and pass the row's Handling value through unchanged.
        text = SEED.read_text(encoding="utf-8")
        due = text.split('"name": "wiki-due-reminders"')[0].rsplit("PROMPT = ", 1)[1]
        tick = text.split("# Seed proactive-tick cron job")[1].split("MANAGED = {")[0]
        for prompt in (due, tick):
            self.assertIn("recurring-payments.md", prompt)
            self.assertIn("Handling classes", prompt)
            self.assertIn("sole source", prompt)
            for name in ("auto-charge-no-action", "auto-charge-watch",
                         "auto-charge-record"):
                self.assertNotIn(name, prompt)

    def test_reminder_jobs_read_handling_only_from_bills_table(self):
        # friday-persona #130: the older tables on recurring-payments.md kept
        # their own Handling values and the daily run hit a conflict.
        text = SEED.read_text(encoding="utf-8")
        due = text.split('"name": "wiki-due-reminders"')[0].rsplit("PROMPT = ", 1)[1]
        tick = text.split("# Seed proactive-tick cron job")[1].split("MANAGED = {")[0]
        self.assertIn("recurring bills come only from the `## Bills` table", due)
        self.assertIn("never make a candidate or take a handling value from them", due)
        self.assertIn("each `## Bills` row has a Handling value", due)
        self.assertNotIn("each recurring-payment row has a Handling value", due)
        self.assertIn("find its row in the `## Bills` table", tick)
        self.assertIn("reference only and never set handling", tick)

    def test_view_tasks_expired_login_reports_plain_message_only(self):
        # Issue #320: an expired login is one plain message, not a
        # "tasks view failed:" tool error.
        expired = wrt.google_mcp.AuthExpired()
        with mock.patch.object(wrt.google_mcp, "call", side_effect=expired):
            with self.assertRaises(SystemExit) as caught:
                wrt.view_tasks()
        self.assertEqual(str(caught.exception), str(expired))

    def test_view_tasks_other_failure_keeps_prefix(self):
        with mock.patch.object(wrt.google_mcp, "call", side_effect=RuntimeError("boom")):
            with self.assertRaises(SystemExit) as caught:
                wrt.view_tasks()
        self.assertEqual(str(caught.exception), "tasks view failed: boom")

    def test_status_is_checked_live_not_copied_from_the_wiki(self):
        text = SEED.read_text(encoding="utf-8")
        due = text.split('"name": "wiki-due-reminders"')[0].rsplit("PROMPT = ", 1)[1]
        self.assertIn("Status comes from the live sources, never from the wiki", due)
        self.assertIn("mcp__gmail__search_threads", due)
        self.assertIn("mcp__google_calendar__list_events", due)
        self.assertIn("Never write a status into the wiki", due)
        seed = text.split("# Seed wiki-due-reminders cron job")[1].split("PYEOF")[1]
        self.assertIn('"gmail-readonly", "gcal-readonly"', seed)

    def test_step6_gated_on_step4a_checks(self):
        text = SEED.read_text(encoding="utf-8")
        due = text.split('"name": "wiki-due-reminders"')[0].rsplit("PROMPT = ", 1)[1]
        self.assertIn("Do not run step 6 until the 4a check table above is complete", due)
        self.assertIn("A due non-habit item with no 4a check line is not a candidate", due)
        self.assertIn("Step 6 is the only way a task is created in this run", due)
        # M1: an expired-login check line counts as complete, decision no task.
        self.assertIn("Gmail/Calendar unavailable: login expired", due)
        self.assertIn("counts as complete", due)
        # L1: the gate sits after the 4a paragraph, before step 6.
        gate = due.index("Do not run step 6 until the 4a check table above is complete")
        self.assertGreater(gate, due.index("4a. Status comes from the live sources"))
        self.assertLess(gate, due.index("\n6. "))

    def test_inconclusive_payment_check_never_blocks_reminders(self):
        # friday-os#309: an automatic-payment posting that cannot be
        # reliably matched left the run "incomplete" and no reminder tasks
        # were created that day. The prompt must give that case a branch:
        # report it as a problem, still create every other reminder.
        text = SEED.read_text(encoding="utf-8")
        due = text.split('"name": "wiki-due-reminders"')[0].rsplit("PROMPT = ", 1)[1]
        self.assertIn("inconclusive payment check", due)
        self.assertIn("set no exception for that row", due)
        self.assertIn("never stops, delays, or narrows step 6", due)
        self.assertIn("full candidate set even when some payment checks are inconclusive", due)
        self.assertIn("inconclusive payment checks", due)
        self.assertIn(
            "An inconclusive automatic-payment match alone is not a failed "
            "required step", due)
        # The branch sits in step 3a, before task creation in step 6.
        self.assertLess(due.index("inconclusive payment check"),
                        due.index("\n6. "))

    def test_no_extra_candidates_or_a_conflict_is_not_a_failed_run(self):
        text = SEED.read_text(encoding="utf-8")
        due = text.split('"name": "wiki-due-reminders"')[0].rsplit("PROMPT = ", 1)[1]
        step_6 = due.split("\n6. ", 1)[1].split("\n7. ", 1)[0]
        self.assertIn("When you have no extra candidates, skip this step: that is a success, not a failed or partial stage", step_6)
        self.assertIn("A reminder conflict on its own is a problem to report under step 7, never a [CRON_FAILURE]", due)
        # A pre-run script that created no tasks still fails the run.
        self.assertIn('"tasks were not created" there is a failed required step', due)


if __name__ == "__main__":
    unittest.main()
