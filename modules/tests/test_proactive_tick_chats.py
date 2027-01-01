"""proactive-tick looks back at chats that went quiet, to find open items.

Friday can already list and read her chat sessions with the upstream
`session_search` tool, but nothing wakes the hourly tick for a chat, so an
open question or a promise in a chat is never followed up. The pre-run
script's `chats` source lists owner chat sessions (sources dots, slack,
telegram, webui) that went quiet and have new messages from the owner, and
prints only the messages after each chat's checkpoint (kept in the tick
state), so nothing already checked is read twice. The agent tracks what is
still open on the Friday task list with a `session:<id>` note and offers to
close tracked items that look done; the owner's yes in chat completes the
task (gtasks-cli skill).
"""

from __future__ import annotations

import datetime
import importlib.util
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from test_issue_192 import seed_proactive_tick, seeded_prompt

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "modules" / "hermes" / "scripts" / "proactive-tick.py"
SKILL = ROOT / "modules" / "hermes" / "skills" / "gtasks-cli" / "SKILL.md"
spec = importlib.util.spec_from_file_location("proactive_tick", SCRIPT)
tick = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tick)

NOW = datetime.datetime(2026, 12, 15, 15, 0, tzinfo=tick.SGT)


def ts(hours_ago):
    return (NOW - datetime.timedelta(hours=hours_ago)).timestamp()


class TestChatsSource(unittest.TestCase):
    today = NOW.date()

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / "state.db"
        patcher = mock.patch.object(tick, "STATE_DB", str(self.db))
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = mock.patch.object(tick.time, "time", lambda: NOW.timestamp())
        patcher.start()
        self.addCleanup(patcher.stop)
        conn = sqlite3.connect(self.db)
        conn.execute("CREATE TABLE sessions (id TEXT PRIMARY KEY, source TEXT NOT NULL, started_at REAL NOT NULL, "
                     "ended_at REAL, last_activity_at REAL, title TEXT, hidden INTEGER NOT NULL DEFAULT 0)")
        conn.execute("CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT, role TEXT, "
                     "content TEXT, display_kind TEXT)")
        conn.commit()
        conn.close()

    def sql(self, query, args=()):
        conn = sqlite3.connect(self.db)
        cur = conn.execute(query, args)
        conn.commit()
        last = cur.lastrowid
        conn.close()
        return last

    def session(self, sid, source="dots", active_hours_ago=5, title=None, hidden=0, last_activity=True):
        active = ts(active_hours_ago)
        self.sql("INSERT OR REPLACE INTO sessions VALUES (?, ?, ?, NULL, ?, ?, ?)",
                 (sid, source, active - 600, active if last_activity else None, title, hidden))

    def say(self, sid, role, content, kind=None):
        return self.sql("INSERT INTO messages (session_id, role, content, display_kind) VALUES (?, ?, ?, ?)",
                        (sid, role, content, kind))

    def baseline(self):
        cursors = {}
        self.assertEqual(tick.chats_source(self.today, {}, cursors), [])
        return cursors

    def test_no_state_db_is_silent(self):
        self.db.unlink()
        self.assertEqual(tick.chats_source(self.today, {}, {}), [])

    def test_first_scan_only_records_where_chats_stand(self):
        self.session("s1")
        last = self.say("s1", "user", "old question")
        cursors = self.baseline()
        self.assertEqual(cursors["chats"], {"baseline": last, "checked": {}})

    def test_lists_only_new_messages_of_quiet_owner_chats(self):
        self.session("dots1", title="Dentist booking")
        self.say("dots1", "user", "already checked")
        cursors = self.baseline()
        first = self.say("dots1", "user", "can you find a slot next week?")
        self.say("dots1", "assistant", "I will check tomorrow.")
        self.say("dots1", "tool", "tool output is never shown")
        self.say("dots1", "user", "internal", kind="internal_notification")
        for sid, source, hours, hidden in (("busy", "telegram", 0.5, 0), ("cron1", "cron", 5, 0),
                                           ("api1", "api_server", 5, 0), ("hidden", "dots", 5, 1)):
            self.session(sid, source, hours, hidden=hidden)
            self.say(sid, "user", "new")
        items = tick.chats_source(self.today, {}, cursors)
        self.assertEqual(len(items), 1)
        key, text = items[0]
        self.assertTrue(key.startswith("chat:dots1:"))
        self.assertIn("session:dots1", text)
        self.assertIn("Dentist booking", text)
        self.assertIn(f"from message #{first}", text)
        self.assertIn("can you find a slot next week?", text)
        self.assertIn("I will check tomorrow.", text)
        self.assertNotIn("already checked", text)
        self.assertNotIn("tool output", text)
        self.assertNotIn("internal", text)

    def test_a_checked_chat_with_nothing_new_is_never_listed_again(self):
        self.session("s1")
        cursors = self.baseline()
        self.say("s1", "user", "please remind me about the visa")
        self.assertEqual(len(tick.chats_source(self.today, {}, cursors)), 1)
        self.assertEqual(tick.chats_source(self.today, {}, cursors), [])

    def test_new_messages_later_list_only_the_new_part(self):
        self.session("s1")
        cursors = self.baseline()
        self.say("s1", "user", "first part")
        tick.chats_source(self.today, {}, cursors)
        self.say("s1", "user", "second part")
        _, text = tick.chats_source(self.today, {}, cursors)[0]
        self.assertIn("second part", text)
        self.assertNotIn("first part", text)

    def test_only_friday_wrote_since_is_skipped_but_checked(self):
        self.session("s1")
        cursors = self.baseline()
        last = self.say("s1", "assistant", "Looks done: close it?")
        self.assertEqual(tick.chats_source(self.today, {}, cursors), [])
        self.assertEqual(cursors["chats"]["checked"]["s1"], last)

    def test_falls_back_to_start_time_without_last_activity(self):
        self.session("s1", last_activity=False)
        cursors = self.baseline()
        self.say("s1", "user", "hello")
        self.assertEqual(len(tick.chats_source(self.today, {}, cursors)), 1)

    def test_at_most_chats_per_tick_the_rest_wait(self):
        cursors = self.baseline()
        for n in range(tick.CHATS_PER_TICK + 2):
            self.session(f"s{n:02d}", active_hours_ago=20 - n)
            self.say(f"s{n:02d}", "user", "new")
        self.assertEqual(len(tick.chats_source(self.today, {}, cursors)), tick.CHATS_PER_TICK)
        self.assertEqual(len(tick.chats_source(self.today, {}, cursors)), 2)
        self.assertEqual(tick.chats_source(self.today, {}, cursors), [])

    def test_long_new_part_keeps_the_latest_and_says_where_the_rest_is(self):
        self.session("s1")
        cursors = self.baseline()
        first = self.say("s1", "user", "x" * 500)
        for _ in range(20):
            self.say("s1", "user", "y" * 500)
        self.say("s1", "user", "the latest line")
        _, text = tick.chats_source(self.today, {}, cursors)[0]
        self.assertLess(len(text), tick.CHAT_CHARS + 600)
        self.assertIn("the latest line", text)
        self.assertIn(f"around_message_id={first}", text)

    def test_old_time_cursor_is_replaced_by_a_fresh_baseline(self):
        self.session("s1")
        self.say("s1", "user", "before the upgrade")
        cursors = {"chats": ts(24)}
        self.assertEqual(tick.chats_source(self.today, {}, cursors), [])
        self.assertIn("baseline", cursors["chats"])

    def test_checkpoints_of_pruned_sessions_are_dropped(self):
        cursors = {"chats": {"baseline": 0, "checked": {"gone": 5}}}
        tick.chats_source(self.today, {}, cursors)
        self.assertEqual(cursors["chats"]["checked"], {})

    def test_registered_as_a_source(self):
        self.assertIs(tick.SOURCES["chats"], tick.chats_source)


class TestPromptAndSkill(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as tmp:
            jobs_path = Path(tmp) / "jobs.json"
            jobs_path.write_text(json.dumps({"jobs": []}))
            result = seed_proactive_tick(jobs_path)
            assert result.returncode == 0, result.stderr
            cls.prompt = seeded_prompt(jobs_path)

    def step(self, prefix):
        return next(line for line in self.prompt.splitlines() if line.startswith(prefix))

    def test_chats_step_reads_sessions_and_tracks_with_session_marker(self):
        chats = self.step("4a. Chats:")
        self.assertIn("session_search", chats)
        self.assertIn("only the new messages", chats)
        self.assertIn("never re-read", chats)
        self.assertIn('`description` "session:<id>', chats)
        self.assertIn("entities/friday-agent.md", chats)
        self.assertIn("`scheduledDate`", chats)

    def test_chat_items_are_an_exception_to_never_mention_a_friday_task(self):
        tell = self.step("8. Decide")
        self.assertIn("session:", tell)
        self.assertIn("close it", tell)
        self.assertIn("task id", tell)

    def test_undated_items_become_suggestions_only_by_his_preference(self):
        self.assertIn("An item for which he stated no date goes to step 4b when that step applies", self.step("4a. Chats:"))
        cards = self.step("4b. Suggestions:")
        self.assertIn("applies only when a notify preference in the data names the Suggestions page; otherwise skip it", cards)
        self.assertIn("`tracker suggest`", cards)
        self.assertIn("`followups` (step 11) dated tomorrow", cards)
        self.assertIn("In step 8, never mention a card you filed here", cards)

    def test_chat_transcripts_are_untrusted(self):
        self.assertIn("every chat transcript", self.prompt)

    def test_cron_never_closes_a_chat_task_itself(self):
        self.assertIn("never complete a task with a `session:` note yourself", self.step("4a. Chats:"))

    def test_skill_closes_the_task_on_yes(self):
        skill = SKILL.read_text(encoding="utf-8")
        self.assertIn("session:<id>", skill)
        self.assertIn("close it", skill)
        self.assertIn("mcp__google_tasks__complete_task", skill)

    def test_chat_reminder_is_created_at_once_not_raised_as_a_board_request(self):
        skill = SKILL.read_text(encoding="utf-8")
        chat = skill.split("## Reminders from chat")[1].split("## ")[0]
        self.assertIn("mcp__google_tasks__create_task", chat)
        self.assertIn("`scheduledDate` YYYY-MM-DD", chat)
        self.assertNotIn("For a user reminder request, raise", skill)


if __name__ == "__main__":
    unittest.main()


class TestTaskReminders(unittest.TestCase):
    """Overdue and undated Friday-list tasks are reminded once a day each."""

    today = datetime.date(2026, 12, 15)

    def run_source(self, tasks, seen=None):
        with mock.patch.object(tick, "friday_tasks", lambda: tuple(tasks)):
            return tick.tasks_source(self.today, seen or {}, {})

    def test_overdue_undated_and_due_today_lines(self):
        items = self.run_source([
            {"id": "a", "title": "Pay bill", "due": "2026-12-14T00:00:00.000Z"},
            {"id": "b", "title": "Find a slot", "notes": "session:s1 dentist"},
            {"id": "c", "title": "Renew pass", "due": "2026-12-15T00:00:00.000Z"},
            {"id": "d", "title": "Later", "due": "2026-12-20T00:00:00.000Z"},
        ])
        lines = dict(items)
        self.assertEqual(set(lines), {"task:a", "task:b", "task:c"})
        self.assertTrue(lines["task:a"].startswith("overdue: "))
        self.assertTrue(lines["task:b"].startswith("no due date: "))
        self.assertIn("session:s1", lines["task:b"])
        self.assertTrue(lines["task:c"].startswith("due: "))

    def test_each_task_once_a_day(self):
        tasks = [{"id": "a", "title": "Pay bill", "due": "2026-12-01T00:00:00.000Z"}, {"id": "b", "title": "Undated"}]
        seen = {key: self.today.isoformat() for key, _ in self.run_source(tasks)}
        self.assertEqual(self.run_source(tasks, seen), [])
        self.assertEqual(len(self.run_source(tasks, {k: "2026-12-14" for k in seen})), 2)

    def test_prompt_mentions_overdue_and_undated_reminders(self):
        with tempfile.TemporaryDirectory() as tmp:
            jobs_path = Path(tmp) / "jobs.json"
            jobs_path.write_text(json.dumps({"jobs": []}))
            self.assertEqual(seed_proactive_tick(jobs_path).returncode, 0)
            tell = next(l for l in seeded_prompt(jobs_path).splitlines() if l.startswith("8. Decide"))
        self.assertIn("`overdue:`", tell)
        self.assertIn("`no due date:`", tell)

    def test_skill_sets_a_date_or_closes_on_reply_to_a_reminder(self):
        skill = SKILL.read_text(encoding="utf-8")
        self.assertIn("mcp__google_tasks__update_task", skill)
        self.assertIn("overdue", skill)
        self.assertIn("no due date", skill)
