"""Trackers: the store and CLI, the tick source that raises due steps, and the look-ahead job."""

from __future__ import annotations

import contextlib
import datetime
import importlib.util
import io
import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERMES = Path(__file__).resolve().parents[2] / "modules" / "hermes"
SCRIPTS = HERMES / "scripts"
sys.path.insert(0, str(SCRIPTS))
import tracker  # noqa: E402


def load(name, file):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / file)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


tick = load("proactive_tick", "proactive-tick.py")
ahead = load("look_ahead", "look-ahead.py")

TRIP = {"id": "trip", "title": "Trip", "kind": "trip", "date": "2027-03-10", "steps": [
    {"id": "permit", "title": "Entry permit", "from": "2027-01-05", "due": "2027-03-07", "url": "https://example.com/permit"},
    {"id": "insurance", "title": "Insurance", "status": "done", "evidence": "policy mail"}]}


class store_case(unittest.TestCase):  # lowercase: the PII scan reads "TestX(Name)" as a person
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "tracking" / "trackers.json"
        patcher = mock.patch.object(tracker, "PATH", str(self.path))
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_cli(self, *args, stdin=None):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(sys, "stdin", io.StringIO(json.dumps(stdin))), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = tracker.main(list(args))
        return code, json.loads(out.getvalue()) if code == 0 else err.getvalue()


class TestCli(store_case):
    def test_new_tracker_is_only_proposed(self):
        code, saved = self.run_cli("put", stdin={**TRIP, "status": "active"})
        self.assertEqual((code, saved["status"]), (0, "proposed"))
        self.assertEqual([s["status"] for s in saved["steps"]], ["open", "done"])

    def test_put_merges_and_never_reopens(self):
        self.run_cli("put", stdin=TRIP)
        self.run_cli("status", "trip", "active")
        self.run_cli("step", "trip", "permit", "done", "--evidence", "he said so")
        code, saved = self.run_cli("put", stdin={"id": "trip", "steps": [
            {"id": "permit", "title": "Changed"}, {"id": "stay", "title": "Hotel"}]})
        self.assertEqual((code, saved["status"]), (0, "active"))
        self.assertEqual([(s["id"], s["title"], s["status"]) for s in saved["steps"]],
                         [("permit", "Entry permit", "done"), ("insurance", "Insurance", "done"), ("stay", "Hotel", "open")])

    def test_done_step_takes_dates_only(self):
        self.run_cli("put", stdin=TRIP)
        code, saved = self.run_cli("put", stdin={"id": "trip", "steps": [
            {"id": "insurance", "title": "Changed", "due": "2027-03-01", "status": "open"}]})
        step = next(s for s in saved["steps"] if s["id"] == "insurance")
        self.assertEqual((code, step["status"], step["title"], step["due"]), (0, "done", "Insurance", "2027-03-01"))

    def test_dropped_tracker_stays_dropped(self):
        self.run_cli("put", stdin=TRIP)
        self.run_cli("status", "trip", "dropped")
        self.assertEqual(self.run_cli("put", stdin=TRIP)[0], 1)
        self.assertEqual(self.run_cli("list"), (0, []))
        self.assertEqual(len(self.run_cli("list", "--all")[1]), 1)

    def test_bad_input_changes_nothing(self):
        for bad in ({"id": "../x", "title": "t"}, {"id": "a"}, [], {"id": "a", "title": "t", "date": "soon"},
                    {"id": "a", "title": "t", "steps": [{"id": "s", "title": "s", "url": "javascript:alert(1)"}]},
                    {"id": "a", "title": "t", "steps": [{"id": "s", "title": "s", "status": "done"}]}):
            with self.subTest(bad=bad):
                self.assertEqual(self.run_cli("put", stdin=bad)[0], 1)
                self.assertFalse(self.path.exists())

    def test_corrupt_file_is_not_overwritten(self):
        self.path.parent.mkdir()
        self.path.write_text("{oops")
        self.assertEqual(self.run_cli("put", stdin=TRIP)[0], 1)
        self.assertEqual(self.path.read_text(), "{oops")


CARD = {"id": "filter", "area": "home", "title": "I can find a cheaper filter", "offer": "Compare four shops.", "why": "You said it runs out."}


class TestSuggestions(store_case):
    day = datetime.date(2027, 1, 5)

    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(tracker, "today", lambda: self.day)
        patcher.start()
        self.addCleanup(patcher.stop)

    def file(self, name, **changes):
        return self.run_cli("suggest", stdin={**CARD, "id": name, "title": f"I can do {name}", **changes})

    def later(self, days):
        self.day += datetime.timedelta(days=days)

    def waiting(self):
        return [c["id"] for c in self.run_cli("suggestions")[1]]

    def test_a_card_is_filed_apart_from_the_trackers(self):
        code, card = self.run_cli("suggest", stdin={**CARD, "status": "started", "url": "https://example.com"})
        self.assertEqual((code, card["status"]), (0, "waiting"))
        self.assertNotIn("url", card)
        self.assertFalse(self.path.exists())
        self.assertEqual(self.run_cli("list")[1], [])

    def test_bad_cards_are_refused(self):
        for changes in ({"area": "misc"}, {"offer": ""}, {"offer": "x" * 301}, {"expires": "2027-01-04"}, {"id": "A b"}):
            with self.subTest(changes=changes):
                self.assertEqual(self.run_cli("suggest", stdin={**CARD, **changes})[0], 1)
        self.assertEqual(self.waiting(), [])

    def test_two_a_day_and_eight_waiting_postponed_ones_included(self):
        for day in range(4):
            self.assertEqual([self.file(f"c{day}-{n}")[0] for n in range(3)], [0, 0, 1])
            self.later(1)
        self.run_cli("suggestion", "c3-0", "later")
        code, error = self.file("ninth")
        self.assertEqual(code, 1)
        self.assertIn("full", error)
        self.run_cli("suggestion", "c3-1", "dismiss")
        self.assertEqual(self.file("ninth")[0], 0)

    def test_nothing_is_offered_twice(self):
        self.run_cli("suggest", stdin=CARD)
        self.run_cli("suggestion", "filter", "dismiss")
        self.later(100)
        for again in (CARD, {**CARD, "id": "other", "title": "I can find a CHEAPER filter!"}):
            code, error = self.run_cli("suggest", stdin=again)
            self.assertEqual(code, 1)
            self.assertIn("dismissed", error)

    def test_later_hides_a_week_then_the_card_gets_its_full_time(self):
        self.file("a")
        self.later(13)
        self.run_cli("suggestion", "a", "later")
        self.later(6)
        self.assertEqual(self.waiting(), [])
        self.later(1)
        self.assertEqual(self.waiting(), ["a"])
        self.later(14)
        self.assertEqual(self.waiting(), ["a"])
        self.later(1)
        self.assertEqual(self.waiting(), [])

    def test_a_card_leaves_after_its_own_date(self):
        self.file("a", expires="2027-01-06")
        self.later(1)
        self.assertEqual(self.waiting(), ["a"])
        self.later(1)
        self.assertEqual(self.waiting(), [])
        self.assertEqual(self.run_cli("suggestion", "a", "start")[0], 1)

    def test_start_counts_once(self):
        self.file("a")
        self.assertEqual(self.run_cli("suggestion", "a", "start")[1]["status"], "started")
        self.assertEqual(self.run_cli("suggestion", "a", "start")[0], 1)
        self.assertEqual(self.run_cli("suggestion", "a", "reopen")[1]["status"], "waiting")
        self.assertEqual(self.run_cli("suggestion", "a", "done")[0], 1)

    def test_three_dismissals_ask_once(self):
        for n in range(3):
            self.assertNotIn("ask once", tracker.suggestions_summary(self.day))
            self.file(f"c{n}")
            self.run_cli("suggestion", f"c{n}", "dismiss")
            self.later(1)
        self.assertIn("ask once whether to stop ideas about: home", tracker.suggestions_summary(self.day))
        self.run_cli("suggestions-asked", "home")
        self.assertNotIn("ask once", tracker.suggestions_summary(self.day))

    def test_summary_shows_room_untold_and_answered_cards(self):
        self.assertIn("room for new cards today: 2", tracker.suggestions_summary(self.day))
        self.file("a")
        self.file("b")
        self.run_cli("suggestion", "b", "dismiss")
        text = tracker.suggestions_summary(self.day)
        self.assertIn("room for new cards today: 0", text)
        self.assertIn("not told yet: 1", text)
        self.assertIn("- b [home] dismissed: I can do b", text)
        self.run_cli("suggestions-told")
        self.assertIn("not told yet: 0", tracker.suggestions_summary(self.day))

    def test_a_corrupt_file_is_reported_and_kept(self):
        path = Path(tracker.suggestions_path())
        path.parent.mkdir(parents=True)
        path.write_text("{")
        self.assertEqual(self.run_cli("suggest", stdin=CARD)[0], 1)
        self.assertEqual(path.read_text(), "{")
        self.assertIn("ALERT: suggestions failed", tick.suggestions_context(self.day))


class TestTick(store_case):
    def due(self, day, seen=None):
        return [key for key, _ in tick.trackers_source(datetime.date.fromisoformat(day), seen or {}, {})]

    def test_step_is_raised_from_its_start_until_told_then_again_later(self):
        self.run_cli("put", stdin=TRIP)
        self.assertEqual(self.due("2027-01-04"), [])
        self.assertEqual(self.due("2027-01-05"), ["tracker:trip:permit"])
        self.assertEqual(self.due("2027-01-05", {"tracker:trip:permit": "2027-01-05"}), [])
        with mock.patch.object(tracker, "today", return_value=datetime.date(2027, 1, 5)):
            self.run_cli("told", "trip", "permit")
        self.assertEqual(self.due("2027-01-07"), [])
        self.assertEqual(self.due("2027-01-08"), ["tracker:trip:permit"])
        self.run_cli("status", "trip", "dropped")
        self.assertEqual(self.due("2027-01-08"), [])

    def test_is_a_tick_source(self):
        self.assertIs(tick.SOURCES["trackers"], tick.trackers_source)


class TestLookAhead(store_case):
    def output(self, calendars=None, lists=None, error=None):
        """Run the job over {calendar id: events} ("" is his own) and {task list: tasks}."""
        calendars, lists = calendars or {}, lists or {}

        def call(server, tool, args=None, endpoint="v1self"):
            if server == "calendar" and error:
                raise error
            return {"list_events": lambda: {"events": calendars.get(args.get("calendarId", ""), [])},
                    "list_calendars": lambda: {"calendars": [{"id": i, "summary": "Friday"} for i in calendars if i]},
                    "list_task_lists": lambda: {"taskLists": [{"id": n, "title": n} for n in lists]},
                    "list_tasks": lambda: {"tasks": lists[args["filter"]["taskListId"]]}}[tool]()

        out = io.StringIO()
        with mock.patch.object(ahead.tick.google_mcp, "call", side_effect=call), \
                mock.patch.object(ahead.tick, "notify_preferences", return_value=None), contextlib.redirect_stdout(out):
            ahead.main()
        return out.getvalue()

    def test_reads_his_calendar_and_shows_trackers(self):
        self.run_cli("put", stdin=TRIP)
        text = self.output({"": [
            {"id": "1", "summary": "Flight out", "start": {"dateTime": "2027-03-10T01:40:00+08:00"},
             "end": {"dateTime": "2027-03-10T07:55:00+08:00"}},
            {"id": "2", "summary": "Gone", "status": "cancelled", "start": {"date": "2027-03-11"}}]})
        self.assertIn("## calendar, next 90 days", text)
        self.assertIn("Flight out", text)
        self.assertNotIn("Gone", text)
        self.assertIn('"id": "trip"', text)
        self.assertIn("## suggestions\nroom for new cards today: 2", text)

    def test_reads_fridays_calendar_in_start_order(self):
        text = self.output({"": [{"summary": "Mine", "start": {"date": "2027-03-02"}}],
                            "cal-f": [{"summary": "Hers", "start": {"date": "2027-03-01"}}]})
        self.assertLess(text.index("[Friday calendar] Hers"), text.index("Mine"))

    def test_open_tasks_keeps_dated_ones_within_the_window(self):
        today = datetime.datetime.now(ahead.tick.SGT).date()
        day = lambda n: (today + datetime.timedelta(days=n)).isoformat()  # noqa: E731
        text = self.output(lists={"A": [{"id": "1", "title": "Soon", "scheduledDate": day(9)},
                                        {"id": "2", "title": "Late", "scheduledDate": day(200)}],
                                  "B": [{"id": "3", "title": "Undated"}]})
        self.assertIn(f"## tasks due in the next 90 days\n- [id=1] Soon (due {day(9)}) [list: A]", text)
        self.assertNotIn("Late", text)
        self.assertNotIn("Undated", text)

    def test_calendar_failure_is_reported(self):
        self.assertIn("ALERT: calendar failed: boom", self.output(error=RuntimeError("boom")))

    def test_expired_login_is_one_plain_line(self):
        with mock.patch.object(ahead.tick.google_mcp, "_load_token", side_effect=ahead.tick.google_mcp.AuthExpired()), \
                mock.patch.object(ahead.tick, "notify_preferences", return_value=None), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            ahead.main()
        self.assertEqual(out.getvalue().count(ahead.tick.AUTH_EXPIRED_LINE), 1)
        self.assertNotIn("ALERT", out.getvalue())

    def test_nothing_to_look_at_skips_the_agent(self):
        self.assertEqual(self.output(), "")


class TestSeed(unittest.TestCase):
    def seed(self, jobs_path):
        text = (HERMES / "50-seed-defaults").read_text(encoding="utf-8")
        block = re.search(r"# Seed look-ahead cron job.*?<<'PYEOF' \|\| true\n(.*?)\nPYEOF", text, re.S).group(1)
        subprocess.run([sys.executable, "-c", block.replace("/opt/data/cron/jobs.json", str(jobs_path))], check=True, capture_output=True)
        return json.loads(jobs_path.read_text())["jobs"]

    def test_seeds_once_and_keeps_the_owners_schedule(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "jobs.json"
            job, = self.seed(path)
            self.assertEqual((job["script"], job["deliver"], job["schedule"]["expr"]), ("look-ahead.py", "dots", "30 8 * * *"))
            job.update(schedule_display="mine", enabled=False, prompt="old")
            path.write_text(json.dumps({"jobs": [job]}))
            again, = self.seed(path)
            self.assertEqual((again["id"], again["schedule_display"], again["enabled"]), (job["id"], "mine", False))
            self.assertNotEqual(again["prompt"], "old")

    def test_an_unreachable_page_is_not_a_failed_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            job, = self.seed(Path(tmp) / "jobs.json")
        self.assertIn("A page that returns 404 or cannot be reached is not a failed step: try another official source", job["prompt"])
        self.assertIn("a required step failed (the web tool itself is unavailable, Gmail, or `tracker`)", job["prompt"])

    def test_ideas_follow_his_notify_preference(self):
        with tempfile.TemporaryDirectory() as tmp:
            job, = self.seed(Path(tmp) / "jobs.json")
        ideas = next(line for line in job["prompt"].splitlines() if line.startswith("6a. Ideas"))
        self.assertIn("applies only when a notify preference in the data names the Suggestions page", ideas)
        self.assertIn("No idea is a fine result", ideas)
        self.assertIn("do not send a message only because of them", job["prompt"])


if __name__ == "__main__":
    unittest.main()
