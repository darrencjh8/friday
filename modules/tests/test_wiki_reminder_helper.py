"""Unit tests for wiki-reminder-tasks.py (google_mcp.call is faked)."""

import datetime
import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HELPER = Path(__file__).parents[1] / "hermes" / "scripts" / "wiki-reminder-tasks.py"


def load_helper():
    # Synthetic wiki (friday-os#93): the helper loads the task-list name and
    # the lead table from wiki pages at runtime, so tests point WIKI_PATH at
    # a temp wiki carrying exactly those pages.
    import os
    tmp = Path(tempfile.mkdtemp(prefix="wiki93-"))
    (tmp / "entities").mkdir()
    (tmp / "entities" / "friday-agent.md").write_text(
        "- **Reminder task list:** Google Tasks list named `Planned`\n",
        encoding="utf-8")
    dates = tmp / "entities" / "accounts"
    dates.mkdir(parents=True)
    (dates / "important-dates.md").write_text(
        "## Reminder cadence\n\n| type | lead_days | meaning |\n|---|---|---|\n"
        "| claim_collect | 60 | claim/collect |\n| cancel_replan | 30 | cancel |\n"
        "| annual_oneoff | 7 | annual |\n| monthly | 3 | monthly payment |\n"
        "| waiver_check | 0 | waiver |\n| daily | 0 | daily |\n| weekly | 0 | weekly |\n\n"
        "paid_window_days: 20\n", encoding="utf-8")
    os.environ["WIKI_PATH"] = str(tmp)
    spec = importlib.util.spec_from_file_location("wiki_reminder_tasks", HELPER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def fake_google(calls, lists, fail=()):
    """google_mcp.call over {list name: tasks}; records (tool, arguments)."""
    def call(server, tool, args=None, endpoint="v1self"):
        calls.append((tool, args))
        if tool in fail:
            raise RuntimeError("quota")
        if tool == "list_task_lists":
            return {"taskLists": [{"id": "id-" + name, "title": name} for name in lists]}
        if tool == "list_tasks":
            wanted = args["filter"]
            return {"tasks": [t for t in lists[wanted["taskListId"][3:]]
                              if wanted["state"] == "ALL" or not t.get("completed")]}
        return {}
    return call


def named(calls, tool):
    return [args for name, args in calls if name == tool]


class HelperTests(unittest.TestCase):
    def run_helper(self, module, candidates, existing):
        calls = []
        planned = [{"id": "t%d" % n, "title": "t", "description": m, "scheduledDate": d}
                   for n, (m, d) in enumerate(existing.items())]
        fake_stdin = mock.Mock()
        fake_stdin.read.return_value = json.dumps(candidates)
        with mock.patch.object(module.google_mcp, "call", fake_google(calls, {"Planned": planned})), \
                mock.patch.object(module.sys, "stdin", fake_stdin), \
                mock.patch.object(sys, "stdout"):
            code = module.main(today_override=datetime.date(2026, 10, 15))
        return code, calls

    def test_window_boundaries_and_types(self):
        module = load_helper()
        candidates = [
            {"key": "monthly-due", "type": "monthly", "title": "m",
             "action_date": "2026-10-18"},
            {"key": "monthly-early", "type": "monthly", "title": "m",
             "action_date": "2026-10-19"},
            {"key": "annual-ok", "type": "annual_oneoff", "title": "a",
             "action_date": "2026-10-22"},
            {"key": "claim-ok", "type": "claim_collect", "title": "c",
             "action_date": "2026-12-10"},
            {"key": "waiver-today", "type": "waiver_check", "title": "w",
             "action_date": "2026-10-15"},
            {"key": "waiver-tomorrow", "type": "waiver_check", "title": "w",
             "action_date": "2026-10-16"},
            {"key": "overdue", "type": "monthly", "title": "m",
             "action_date": "2026-10-14"},
        ]
        code, calls = self.run_helper(module, candidates, {})
        adds = named(calls, "create_task")
        self.assertEqual(code, 1)  # overdue reported manually
        self.assertEqual(len(adds), 4)
        for args in adds:
            self.assertEqual(args["taskListId"], "id-Planned")

    def test_daily_habits_create_only_when_due_today(self):
        module = load_helper()
        self.assertEqual(module.lead_days()["daily"], 0)
        candidates = [
            {"key": "habit-water", "type": "daily", "title": "Drink water",
             "action_date": "2026-10-15"},
            {"key": "habit-water", "type": "daily", "title": "Drink water",
             "action_date": "2026-10-16"},
        ]
        code, calls = self.run_helper(module, candidates, {})
        adds = named(calls, "create_task")
        self.assertEqual(len(adds), 1)
        self.assertEqual(adds[0]["scheduledDate"], "2026-10-15")

    def test_mixed_batch_isolation_and_duplicates(self):
        module = load_helper()
        marker = "wiki-reminder-marker:done-task:2026-10-17"
        candidates = [
            {"key": "good", "type": "monthly", "title": "g",
             "action_date": "2026-10-17"},
            {"key": "good", "type": "monthly", "title": "g",
             "action_date": "2026-10-17"},
            {"key": "done-task", "type": "monthly", "title": "d",
             "action_date": "2026-10-17"},
            {"key": "mystery", "type": "nope", "title": "x",
             "action_date": "2026-10-17"},
        ]
        code, calls = self.run_helper(module, candidates, {marker: "2026-10-17"})
        adds = named(calls, "create_task")
        self.assertEqual(len(adds), 1)
        self.assertEqual(code, 1)

    def test_same_day_rerun_skips(self):
        # Not a bogus conflict (daily Telegram noise).
        module = load_helper()
        marker = "wiki-reminder-marker:habit-water:2026-10-15"
        candidates = [
            {"key": "habit-water", "type": "daily", "title": "Drink water",
             "action_date": "2026-10-15"},
        ]
        code, calls = self.run_helper(
            module, candidates, {marker: "2026-10-15"})
        adds = named(calls, "create_task")
        self.assertEqual(adds, [])
        self.assertEqual(code, 0)

    def test_weekly_type_accepted(self):
        module = load_helper()
        candidates = [
            {"key": "weekly-laundry", "type": "weekly", "title": "w",
             "action_date": "2026-10-15"},
        ]
        code, calls = self.run_helper(module, candidates, {})
        adds = named(calls, "create_task")
        self.assertEqual(len(adds), 1)
        self.assertEqual(code, 0)

    def test_malformed_types_are_isolated(self):
        module = load_helper()
        candidates = [
            {"key": "int-date", "type": "monthly", "title": "b",
             "action_date": 20261017},
            {"key": "int-note", "type": "monthly", "title": "b",
             "action_date": "2026-10-17", "note": 123},
            {"key": "list-type", "type": ["monthly"], "title": "b",
             "action_date": "2026-10-17"},
            {"key": "new\nline", "type": "monthly", "title": "b",
             "action_date": "2026-10-17"},
            {"key": "good", "type": "monthly", "title": "g",
             "action_date": "2026-10-17"},
        ]
        code, calls = self.run_helper(module, candidates, {})
        adds = named(calls, "create_task")
        self.assertEqual(len(adds), 1)
        self.assertEqual(code, 1)

    def test_close_stale_daily_tasks(self):
        # Unfinished daily habit tasks from earlier days are closed (marked
        # completed, never deleted); weekly/monthly/unknown keys are not.
        module = load_helper()
        candidates = [
            {"key": "habit-water", "type": "daily", "title": "Drink water",
             "action_date": "2026-10-15"},
        ]
        stale = "wiki-reminder-marker:habit-water:2026-10-10"
        done = "wiki-reminder-marker:habit-water:2026-10-12"
        nontask = "wiki-reminder-marker:claim-big:2026-10-10"
        fake_view = [
            {"id": "t1", "title": "x", "description": stale, "scheduledDate": "2026-10-10"},
            {"id": "t2", "title": "x", "description": done, "scheduledDate": "2026-10-12",
             "completed": True},
            {"id": "t3", "title": "x", "description": nontask, "scheduledDate": "2026-10-10"},
        ]
        fake_stdin = mock.Mock()
        fake_stdin.read.return_value = json.dumps(candidates)
        calls = []
        with mock.patch.object(module.google_mcp, "call", fake_google(calls, {"Planned": fake_view})), \
                mock.patch.object(module.sys, "stdin", fake_stdin), \
                mock.patch.object(sys, "stdout"):
            code = module.main(today_override=datetime.date(2026, 10, 15))
        self.assertEqual(named(calls, "complete_task"), [{"taskId": "t1"}])
        self.assertEqual(named(calls, "delete_task"), [])
        adds = named(calls, "create_task")
        self.assertEqual(len(adds), 1)  # today's task is still created
        self.assertEqual(code, 0)

    def test_close_failure_is_a_problem(self):
        module = load_helper()
        candidates = [
            {"key": "habit-water", "type": "daily", "title": "Drink water",
             "action_date": "2026-10-15", "note": "2L"},
        ]
        stale = "wiki-reminder-marker:habit-water:2026-10-10"
        fake_view = [
            {"id": "t9", "title": "x", "description": stale, "scheduledDate": "2026-10-10"},
        ]
        fake_stdin = mock.Mock()
        fake_stdin.read.return_value = json.dumps(candidates)
        calls = []
        with tempfile.TemporaryDirectory() as tmp:
            snap_path = tmp + "/reminders.json"
            with mock.patch.object(module.google_mcp, "call", fake_google(
                    calls, {"Planned": fake_view}, fail=("complete_task",))), \
                    mock.patch.object(module.sys, "stdin", fake_stdin), \
                    mock.patch.object(sys, "stdout"):
                code = module.main(today_override=datetime.date(2026, 10, 15),
                                   snapshot_path=snap_path)
            snap = json.load(open(snap_path))
        self.assertEqual(code, 1)
        self.assertTrue(any(p.startswith("close-failed: habit-water")
                            for p in snap["problems"]))
        self.assertEqual(snap["summary"]["created"], 1)
        self.assertEqual(snap["summary"]["closed"], 0)
        adds = named(calls, "create_task")
        self.assertEqual(len(adds), 1)

    def test_no_extra_candidates_before_utc_midnight_keeps_the_snapshot(self):
        # friday-os#536: the pre-run script dates the snapshot in Singapore
        # time, the container clock is UTC. A later helper call in the same
        # Singapore day must add to that snapshot, not replace it.
        instant = datetime.datetime(2026, 10, 14, 18, 0, tzinfo=datetime.timezone.utc)

        class Clock(datetime.datetime):
            @classmethod
            def now(cls, tz=None):
                return instant.astimezone(tz) if tz else instant.replace(tzinfo=None)

        class UtcDate(datetime.date):
            @classmethod
            def today(cls):
                return instant.date()

        module = load_helper()
        module.datetime_module = mock.Mock(wraps=datetime, datetime=Clock, date=UtcDate,
                                           timezone=datetime.timezone, timedelta=datetime.timedelta)
        with tempfile.TemporaryDirectory() as tmp:
            snap_path = Path(tmp) / "reminders.json"
            before = {"run_date": "2026-10-15", "items": [{"key": "bill-a", "status": "created"}],
                      "problems": ["conflict: x"], "summary": {"closed": 1}}
            snap_path.write_text(json.dumps(before), encoding="utf-8")
            with mock.patch.object(module.google_mcp, "call", fake_google([], {"Planned": []})), \
                    mock.patch.object(sys, "stdout"):
                code = module.main(snapshot_path=str(snap_path), candidates=[])
            snap = json.loads(snap_path.read_text(encoding="utf-8"))
        self.assertEqual(code, 0)
        self.assertEqual(snap["items"], before["items"])
        self.assertEqual(snap["problems"], before["problems"])
        self.assertEqual(snap["summary"]["closed"], 1)

    def test_snapshot_out_writes_structured_items(self):
        import tempfile
        module = load_helper()
        candidates = [
            {"key": "due", "type": "daily", "title": "Drink water",
             "action_date": "2026-10-15", "note": "2L"},
            {"key": "future", "type": "monthly", "title": "m",
             "action_date": "2026-11-20"},
            {"key": "mystery", "type": "nope", "title": "x",
             "action_date": "2026-10-15"},
        ]
        with tempfile.TemporaryDirectory() as tmp:
            snap_path = tmp + "/reminders.json"
            fake_stdin = mock.Mock()
            fake_stdin.read.return_value = json.dumps(candidates)
            with mock.patch.object(module.google_mcp, "call", fake_google([], {"Planned": []})), \
                    mock.patch.object(module.sys, "stdin", fake_stdin), \
                    mock.patch.object(sys, "stdout"):
                code = module.main(
                    today_override=datetime.date(2026, 10, 15),
                    snapshot_path=snap_path)
            snap = json.load(open(snap_path))
            self.assertEqual(snap["run_date"], "2026-10-15")
            self.assertEqual(snap["task_list"], "Planned")
            by_key = {i["key"]: i for i in snap["items"]}
            self.assertEqual(by_key["due"]["status"], "created")
            self.assertEqual(by_key["due"]["days_left"], 0)
            self.assertEqual(by_key["due"]["lead_days"], 0)
            self.assertEqual(by_key["due"]["note"], "2L")
            self.assertEqual(by_key["future"]["status"], "pending")
            self.assertEqual(by_key["mystery"]["status"], "unclassified")
            self.assertEqual(snap["summary"]["created"], 1)
            self.assertEqual(code, 1)


class PaymentHandlingTests(unittest.TestCase):
    """Each payment handling class only nudges when the owner must act."""

    run_helper = HelperTests.run_helper

    def run_snapshot(self, candidates, paid=None):
        module = load_helper()
        if paid is not None:
            module.paid_into = paid
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "reminders.json")
            original = module.main
            module.main = lambda today_override: original(
                today_override=today_override, snapshot_path=path)
            code, calls = self.run_helper(module, candidates, {})
            snapshot = json.loads(Path(path).read_text(encoding="utf-8"))
        adds = named(calls, "create_task")
        return code, adds, snapshot

    def test_manual_pay_keeps_current_behavior(self):
        code, adds, snapshot = self.run_snapshot([
            {"key": "bill-a", "type": "monthly", "title": "Pay bill A",
             "action_date": "2026-10-17", "handling": "manual-pay"},
            {"key": "unclassed-bill", "type": "monthly", "title": "Pay bill",
             "action_date": "2026-10-17"},
        ])
        self.assertEqual(code, 0)
        self.assertEqual(len(adds), 2)
        self.assertEqual([i["status"] for i in snapshot["items"]], ["created", "created"])

    def test_auto_charged_rent_creates_nothing(self):
        # Regression: an automatic rent charge must never recreate a task.
        code, adds, snapshot = self.run_snapshot([
            {"key": "rent", "type": "monthly", "title": "Pay rent",
             "action_date": "2026-10-15", "handling": "auto-charge-no-action"},
        ])
        self.assertEqual(code, 0)
        self.assertEqual(adds, [])
        self.assertEqual(snapshot["problems"], [])
        self.assertEqual(snapshot["items"][0]["status"], "auto")

    def test_auto_charge_no_action_reports_failed_charge_only(self):
        code, adds, snapshot = self.run_snapshot([
            {"key": "rent", "type": "monthly", "title": "Rent",
             "action_date": "2026-10-15", "handling": "auto-charge-no-action",
             "exception": "failed-charge"},
        ])
        self.assertEqual(code, 1)
        self.assertEqual(adds, [])
        self.assertEqual(snapshot["problems"], ["exception: rent: failed-charge"])
        self.assertEqual(snapshot["items"][0]["status"], "exception")

    def test_auto_charge_watch_silent_until_exception(self):
        code, adds, snapshot = self.run_snapshot([
            {"key": "streaming", "type": "monthly", "title": "Streaming",
             "action_date": "2026-10-15", "handling": "auto-charge-watch"},
            {"key": "insurance", "type": "monthly", "title": "Premium",
             "action_date": "2026-10-15", "handling": "auto-charge-watch",
             "exception": "amount-change", "note": "100.00 -> 120.00"},
        ])
        self.assertEqual(code, 1)
        self.assertEqual(adds, [])
        self.assertEqual([i["status"] for i in snapshot["items"]], ["auto", "exception"])
        self.assertEqual(snapshot["problems"],
                         ["exception: insurance: amount-change (100.00 -> 120.00)"])

    def test_auto_charge_record_tasks_only_on_charge_date(self):
        code, adds, snapshot = self.run_snapshot([
            {"key": "premium", "type": "annual_oneoff", "title": "Insurance premium",
             "action_date": "2026-10-15", "handling": "auto-charge-record",
             "note": "Record in budget"},
            {"key": "premium-later", "type": "annual_oneoff", "title": "Insurance",
             "action_date": "2026-10-20", "handling": "auto-charge-record"},
        ])
        self.assertEqual(code, 0)
        self.assertEqual(len(adds), 1)
        self.assertEqual(adds[0]["title"], "Record: Insurance premium")
        self.assertEqual([i["status"] for i in snapshot["items"]], ["created", "auto"])

    def test_unknown_class_or_exception_is_unclassified(self):
        code, adds, snapshot = self.run_snapshot([
            {"key": "a", "type": "monthly", "title": "a",
             "action_date": "2026-10-15", "handling": "auto-magic"},
            {"key": "b", "type": "monthly", "title": "b",
             "action_date": "2026-10-15", "handling": "auto-charge-no-action",
             "exception": "amount-change"},
        ])
        self.assertEqual(code, 1)
        self.assertEqual(adds, [])
        self.assertEqual([i["status"] for i in snapshot["items"]],
                         ["unclassified", "unclassified"])


class PaidCheckTests(unittest.TestCase):
    """A manual payment already made this cycle needs no reminder task."""

    run_helper = HelperTests.run_helper
    run_snapshot = PaymentHandlingTests.run_snapshot

    def loan(self, **extra):
        return {"key": "loan-a", "type": "monthly", "title": "Pay loan A",
                "action_date": "2026-10-17", "paid_account": "Loan A", **extra}

    def test_paid_this_cycle_creates_no_task(self):
        seen = []
        code, adds, snapshot = self.run_snapshot(
            [self.loan()], paid=lambda account, due, current: seen.append((account, due)) or True)
        self.assertEqual(code, 0)
        self.assertEqual(adds, [])
        self.assertEqual(snapshot["items"][0]["status"], "paid")
        self.assertEqual(seen, [("Loan A", datetime.date(2026, 10, 17))])

    def test_not_paid_creates_the_task(self):
        code, adds, snapshot = self.run_snapshot([self.loan()], paid=lambda *a: False)
        self.assertEqual(len(adds), 1)
        self.assertEqual(snapshot["items"][0]["status"], "created")

    def test_unreadable_actual_still_creates_the_task(self):
        code, adds, snapshot = self.run_snapshot([self.loan()], paid=lambda *a: None)
        self.assertEqual(len(adds), 1)
        self.assertEqual(snapshot["items"][0]["status"], "created")

    def test_no_paid_account_never_checks(self):
        def boom(*a):
            raise AssertionError("checked")
        code, adds, snapshot = self.run_snapshot(
            [{"key": "b", "type": "monthly", "title": "b", "action_date": "2026-10-17"}], paid=boom)
        self.assertEqual(len(adds), 1)

    def test_outside_the_window_never_checks(self):
        def boom(*a):
            raise AssertionError("checked")
        code, adds, snapshot = self.run_snapshot([self.loan(action_date="2026-11-17")], paid=boom)
        self.assertEqual(snapshot["items"][0]["status"], "pending")

    def test_paid_account_must_be_text(self):
        code, adds, snapshot = self.run_snapshot([self.loan(paid_account=5)], paid=lambda *a: True)
        self.assertEqual(snapshot["items"][0]["status"], "unclassified")

    def with_wiki(self, *lines, **candidate):
        """The account each candidate was checked against, with these lines on the wiki page."""
        seen, original = [], load_helper

        def load():
            module = original()
            with open(module.DATES_PAGE, "a", encoding="utf-8") as page:
                page.write("\n".join(("", *lines, "")))
            return module

        item = {"key": "bank-a-action-2026-10-17", "type": "monthly", "title": "Pay", "action_date": "2026-10-17", **candidate}
        with mock.patch.dict(globals(), {"load_helper": load}):
            self.run_snapshot([item], paid=lambda account, due, current: seen.append(account))
        return seen

    def test_the_wiki_names_the_account_when_the_agent_leaves_it_out(self):
        lines = ("paid_account: bank-a = Loan A", "paid_account: bankb = Loan B")
        self.assertEqual(self.with_wiki(*lines), ["Loan A"])
        self.assertEqual(self.with_wiki(*lines, key="bankb-2026-10-17"), ["Loan B"])
        # a whole word of the key, not a piece of another one
        self.assertEqual(self.with_wiki(*lines, key="bankbook-2026-10-17"), [])

    def test_the_wiki_account_wins_over_the_agents(self):
        self.assertEqual(self.with_wiki("paid_account: bank-a = Loan A", paid_account="Loan Z"), ["Loan A"])

    def test_a_wiki_account_missing_from_actual_is_reported_and_still_reminds(self):
        def gone(account, due, current):
            raise LookupError(account)
        item = {"key": "loan-a", "type": "monthly", "title": "Pay", "action_date": "2026-10-17"}
        for from_wiki, reported in ((True, 1), (False, 0)):  # the agent's own guess is not worth a message
            candidate = item if from_wiki else {**item, "paid_account": "Loan A"}
            account = "Loan A" if from_wiki else ""
            original = load_helper

            def load(account=account):
                module = original()
                module.wiki_paid_account = lambda key: account
                return module

            with mock.patch.dict(globals(), {"load_helper": load}):
                _, adds, snapshot = self.run_snapshot([candidate], paid=gone)
            self.assertEqual(len(adds), 1)
            self.assertEqual(len([p for p in snapshot["problems"] if "Loan A" in p]), reported)

    def test_two_matching_wiki_lines_are_a_guess_so_neither_is_used(self):
        self.assertEqual(self.with_wiki("paid_account: bank-a = Loan A", "paid_account: action = Loan B"), [])

    def test_a_scheduled_payment_that_has_not_cleared_is_not_paid(self):
        due, today = datetime.date(2026, 11, 21), datetime.date(2026, 11, 20)
        row = {"account": "acc-a", "amount": 50000, "date": "2026-11-17", "schedule": "s", "transfer_id": "t"}
        with mock.patch.dict("os.environ", {"ACTUAL_PRIMARY_BUDGET_FILE": "b"}):
            for cleared, paid in ((False, False), (True, True)):
                module, _ = self.actual([{**row, "cleared": cleared}])
                self.assertEqual(module.paid_into("Loan A", due, today), paid)
            # entered by hand, not yet cleared: somebody made this payment
            module, _ = self.actual([{**row, "schedule": None, "cleared": False}])
            self.assertTrue(module.paid_into("Loan A", due, today))

    def actual(self, txns, accounts=({"id": "acc-a", "name": "Loan A"},)):
        module = load_helper()
        fake = mock.Mock()
        fake.mcp_call.return_value = {"accounts": list(accounts)}
        fake.http_json.return_value = (txns, {})
        module._snapshot_module = lambda: fake
        return module, fake

    def test_cashback_or_a_correction_is_not_a_payment(self):
        # only money moved from another own account pays the bill (friday-os#24)
        due, today = datetime.date(2026, 11, 20), datetime.date(2026, 11, 18)
        row = {"account": "acc-a", "amount": 50000, "date": "2026-11-17", "schedule": None, "cleared": True}
        with mock.patch.dict("os.environ", {"ACTUAL_PRIMARY_BUDGET_FILE": "b"}):
            for transfer in (None, "t"):
                module, _ = self.actual([{**row, "transfer_id": transfer}])
                self.assertEqual(module.paid_into("Loan A", due, today), transfer is not None)

    def test_paid_into_counts_money_in_this_cycle_only(self):
        due, today = datetime.date(2026, 11, 21), datetime.date(2026, 11, 21)
        with mock.patch.dict("os.environ", {"ACTUAL_PRIMARY_BUDGET_FILE": "b"}):
            module, fake = self.actual([{"account": "acc-a", "amount": 50000, "date": "2026-11-17", "transfer_id": "t"}])
            self.assertTrue(module.paid_into("Loan A", due, today))
            since = "since_date=2026-11-01"
            self.assertIn(since, fake.http_json.call_args[0][0])
            module, _ = self.actual([{"account": "acc-a", "amount": -500, "date": "2026-11-17"},
                                     {"account": "acc-b", "amount": 50000, "date": "2026-11-17"}])
            self.assertFalse(module.paid_into("Loan A", due, today))
            module, _ = self.actual([], accounts=())
            with self.assertRaises(LookupError):
                module.paid_into("Loan A", due, today)
            module, fake = self.actual([])
            fake.http_json.side_effect = OSError("down")
            self.assertIsNone(module.paid_into("Loan A", due, today))


class CrossListTests(unittest.TestCase):
    """A manual task in another list blocks the Planned duplicate (#77)."""

    CANDIDATE = {"key": "microsoft-365-cost-sharing", "type": "monthly",
                 "title": "Collect Microsoft 365 shares",
                 "action_date": "2026-10-17"}

    def run_cross(self, other_tasks):
        module = load_helper()
        calls = []

        with tempfile.TemporaryDirectory() as tmp:
            snap_path = tmp + "/reminders.json"
            fake_stdin = mock.Mock()
            fake_stdin.read.return_value = json.dumps([self.CANDIDATE])
            with mock.patch.object(module.google_mcp, "call", fake_google(
                    calls, {"Planned": [], "Recurring": other_tasks})), \
                    mock.patch.object(module.sys, "stdin", fake_stdin), \
                    mock.patch.object(sys, "stdout"):
                code = module.main(today_override=datetime.date(2026, 10, 15),
                                   snapshot_path=snap_path)
            snap = json.load(open(snap_path))
        adds = named(calls, "create_task")
        mutations = [tool for tool, _ in calls
                     if tool not in ("list_task_lists", "list_tasks", "create_task")]
        return code, adds, mutations, snap

    def other(self, **kw):
        task = {"id": "o1", "title": "Collect Microsoft Payment",
                "scheduledDate": "2026-10-17"}
        task.update(kw)
        return [task]

    def test_cross_list_match_blocks_and_reports(self):
        code, adds, mutations, snap = self.run_cross(self.other())
        self.assertEqual(adds, [])
        self.assertEqual(mutations, [])
        self.assertEqual(code, 1)
        self.assertEqual(snap["items"][0]["status"], "conflict")
        self.assertTrue(any("Recurring" in p and "Collect Microsoft Payment" in p
                            and "2026-10-17" in p for p in snap["problems"]),
                        snap["problems"])

    def test_different_date_still_creates(self):
        code, adds, _, snap = self.run_cross(
            self.other(scheduledDate="2026-10-18"))
        self.assertEqual(len(adds), 1)
        self.assertEqual(code, 0)
        self.assertEqual(snap["items"][0]["status"], "created")

    def test_different_title_still_creates(self):
        code, adds, _, snap = self.run_cross(
            self.other(title="Pay electricity bill"))
        self.assertEqual(len(adds), 1)
        self.assertEqual(code, 0)
        self.assertEqual(snap["items"][0]["status"], "created")

    def test_completed_other_list_task_does_not_block(self):
        code, adds, _, snap = self.run_cross(self.other(completed=True))
        self.assertEqual(len(adds), 1)
        self.assertEqual(code, 0)
        self.assertEqual(snap["items"][0]["status"], "created")


if __name__ == "__main__":
    unittest.main()
