"""Reminders come from the wiki tables without the agent, and late results are noticed."""
import contextlib
import datetime
import importlib.util
import io
import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).parents[1] / "hermes" / "scripts"
TODAY = datetime.date(2026, 3, 18)  # a Wednesday
BILLS_DEFAULT_BILL = "| gym | gym club | 90 | SGD | monthly | 2026-01-10 | blue card | auto-charge-watch | Other | |"


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


HABITS = """## Daily candidates
| Candidate key | Title | action_date | type | Note |
|---|---|---|---|---|
| `habit-read` | Read | today | daily | |
## Weekly candidates
| Candidate key | Title | Recurrence | type | Note |
|---|---|---|---|---|
| `habit-wash` | Wash | every Friday | weekly | |
| `habit-odd` | Odd | now and then | weekly | |
## Monthly candidate
| Candidate key | Title | Recurrence | type | Note |
|---|---|---|---|---|
| `monthly-clean` | Clean | 1st of each month (editable) | monthly | mop |
"""
BILLS = """## Bills
| id | name | amount | currency | cadence | due | payer | handling | group | notes |
|---|---|---:|---|---|---|---|---|---|---|
| fibre | Fibre | 50 | SGD | monthly | 2026-01-20 | manual | manual-pay | Other | |
| gym | Gym | 90 | SGD | monthly | 2026-03-18 | Card | auto-charge-watch | Other | |
| share-collect | Share collect | 10 | SGD | annual | 2026-04-01 | friends | manual-pay | Other | |
| tax | Tax | 100 | SGD | monthly | 2026-01-17 | Card | manual-pay | Other | final one, ends 2026-03-17 |
"""
DATES = """## Reminder cadence
| type | lead_days | meaning |
|---|---|---|
| claim_collect | 60 | x |
| annual_oneoff | 7 | x |
| monthly | 3 | x |
| daily | 0 | x |
| weekly | 0 | x |

paid_window_days: 20

## Reminders
| id | title | type | date | repeat | notes |
|---|---|---|---|---|---|
| sell-x | Sell X | annual_oneoff | 2026-03-20 | | |
| fee-call | Fee call | annual_oneoff | 2025-03-21 | annual | |
| long-gone | Long gone | annual_oneoff | 2026-01-01 | | |
"""


class ReminderScriptTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        accounts = self.root / "entities" / "accounts"
        accounts.mkdir(parents=True)
        for page, text in (("daily-habits.md", HABITS), ("recurring-payments.md", BILLS), ("important-dates.md", DATES)):
            (accounts / page).write_text(text)
        (self.root / "entities" / "friday-agent.md").write_text("**Reminder task list:** the list named `Planned`.")
        self.snapshot = self.root / "reminders.json"
        self.charge_state = self.root / "charge-state.json"
        env = mock.patch.dict(os.environ, {"WIKI_PATH": str(self.root), "REMINDERS_SNAPSHOT": str(self.snapshot),
                                           "CHARGE_CHECK_STATE": str(self.charge_state)})
        env.start()
        self.addCleanup(env.stop)
        self.job = load("wiki_due_reminders", "wiki-due-reminders.py")

    def google(self, planned=(), fail=None):
        def call(server, tool, args=None, endpoint="v1self"):
            if fail:
                raise fail
            if tool == "list_task_lists":
                return {"taskLists": [{"id": "1", "title": "Planned"}]}
            if tool == "list_tasks":
                return {"tasks": list(planned)}
            if tool == "create_task":
                self.added.append((args["title"], args["scheduledDate"]))
            return {}

        return mock.patch.object(self.job.tasks.google_mcp, "call", call)

    def run_job(self, planned=(), fail=None):
        self.added = []
        out = io.StringIO()
        with self.google(planned, fail), contextlib.redirect_stdout(out):
            self.assertEqual(self.job.main(TODAY), 0)
        return out.getvalue()

    def test_tables_become_tasks_without_the_agent(self):
        out = self.run_job()
        self.assertEqual(sorted(self.added), [
            ("Fee call", "2026-03-21"), ("Fibre", "2026-03-20"), ("Read", "2026-03-18"),
            ("Sell X", "2026-03-20"), ("Share collect", "2026-04-01")])
        items = {i["key"]: i for i in json.loads(self.snapshot.read_text())["items"]}
        self.assertEqual(items["gym"]["status"], "auto")
        self.assertEqual(items["habit-wash"]["action_date"], "2026-03-20")
        self.assertEqual(items["monthly-clean"]["action_date"], "2026-04-01")
        self.assertNotIn("tax", items)  # ended
        self.assertNotIn("long-gone", items)
        self.assertIn("habit-odd", out)  # an unreadable recurrence is reported, not dropped

    def test_agent_run_adds_to_the_same_snapshot(self):
        self.run_job()
        extra = [{"key": "notion-x", "type": "monthly", "title": "N", "action_date": "2026-05-01"},
                 {"key": "gym", "type": "monthly", "title": "Gym", "action_date": "2026-03-18",
                  "handling": "auto-charge-watch", "exception": "missing-posting"}]
        with self.google(), contextlib.redirect_stdout(io.StringIO()):
            self.job.tasks.main(TODAY, str(self.snapshot), extra)
        snap = json.loads(self.snapshot.read_text())
        status = {i["key"]: i["status"] for i in snap["items"]}
        self.assertEqual((status["habit-read"], status["notion-x"], status["gym"]), ("created", "pending", "exception"))
        self.assertEqual(snap["summary"]["created"], 5)

    def charges(self, *rows, bill=BILLS_DEFAULT_BILL, day=TODAY):
        text = "\n".join(BILLS.splitlines()[:3] + [bill])
        keys = ("date", "amount", "currency", "account", "text")
        return "\n".join(self.job.charge_report(text, day, [dict(zip(keys, row)) for row in rows]))

    def test_charges_the_script_can_settle(self):
        self.assertIn("posted: gym (2026-03-11", self.charges(("2026-03-11", 90.0, "SGD", "other", "gym club pte")))
        self.assertIn("posted: gym (2026-03-11", self.charges(("2026-03-11", 90.0, "SGD", "blue card", "gc pte")))
        due_today = "| gym | gym club | 90 | SGD | monthly | 2026-01-16 | blue card | auto-charge-watch | Other | |"
        self.assertIn("charge date: gym (due 2026-03-16)", self.charges(bill=due_today))
        variable = "| power | power co | | SGD | monthly | 2026-01-10 | bank | auto-charge-watch | Other | |"
        self.assertIn("posted: power", self.charges(("2026-03-12", 71.5, "SGD", "bank", "power co ref 1"), bill=variable))

    def test_charges_left_for_the_agent(self):
        self.assertIn("CHECK gym: due 2026-03-10, expected SGD 90.0", self.charges())  # nothing posted in time
        for row in (("2026-03-11", 95.0, "SGD", "blue card", "gym club"),  # another amount
                    ("2026-03-11", 90.0, "SGD", "other", "food stall"),  # the amount alone proves nothing
                    ("2026-03-11", 90.0, "MYR", "blue card", "gym club")):  # another currency
            out = self.charges(row)
            self.assertIn("CHECK gym", out)
            self.assertIn(f"{row[2]} {row[1]:.2f}", out)
        variable = "| power | power co | | SGD | monthly | 2026-01-10 | bank | auto-charge-watch | Other | |"
        two = [("2026-03-12", 71.5, "SGD", "bank", "power co"), ("2026-03-13", 8.0, "SGD", "bank", "power bank")]
        self.assertIn("CHECK power", self.charges(*two, bill=variable))

    def charges_day(self, day, *rows, bill=None):
        return self.charges(*rows, bill=bill or BILLS_DEFAULT_BILL, day=day)

    def test_first_day_and_same_day_rerun_still_print_check(self):
        first = self.charges()
        self.assertIn("CHECK gym", first)
        state = json.loads(self.charge_state.read_text())
        self.assertEqual(state["rows"]["gym"]["due"], "2026-03-10")
        self.assertEqual(state["rows"]["gym"]["reported"], TODAY.isoformat())
        self.assertTrue(state["rows"]["gym"]["fingerprint"])
        self.assertFalse(list(self.charge_state.parent.glob("*.tmp")))
        self.assertIn("CHECK gym", self.charges())  # same-day rerun

    def test_unchanged_missing_charge_reported_once_next_day(self):
        self.assertIn("CHECK gym", self.charges())
        nxt = self.charges_day(TODAY + datetime.timedelta(days=1))
        self.assertNotIn("CHECK gym", nxt)
        self.assertIn("already reported on 2026-03-18", nxt)
        self.assertIn("gym", nxt)
        # still quiet on the third day, keeping the first report date
        third = self.charges_day(TODAY + datetime.timedelta(days=2))
        self.assertNotIn("CHECK gym", third)
        self.assertIn("already reported on 2026-03-18", third)

    def test_changed_charge_or_amount_prints_check_again(self):
        self.charges()
        tomorrow = TODAY + datetime.timedelta(days=1)
        changed_seen = self.charges_day(tomorrow, ("2026-03-11", 95.0, "SGD", "blue card", "gym club"))
        self.assertIn("CHECK gym", changed_seen)
        self.charges_day(TODAY)
        changed_bill = "| gym | gym club | 95 | SGD | monthly | 2026-01-10 | blue card | auto-charge-watch | Other | |"
        self.assertIn("CHECK gym", self.charges_day(tomorrow, bill=changed_bill))

    def test_new_due_date_prints_check_again(self):
        self.charges()
        moved = "| gym | gym club | 90 | SGD | monthly | 2026-01-11 | blue card | auto-charge-watch | Other | |"
        out = self.charges_day(TODAY + datetime.timedelta(days=1), bill=moved)
        self.assertIn("CHECK gym", out)
        self.assertIn("due 2026-03-11", out)

    def test_missing_or_broken_state_file_prints_check(self):
        self.charges()
        self.charge_state.write_text("{not json")
        out = self.charges_day(TODAY + datetime.timedelta(days=1))
        self.assertIn("CHECK gym", out)
        self.charge_state.unlink()
        self.assertIn("CHECK gym", self.charges_day(TODAY + datetime.timedelta(days=1)))

    def test_posted_or_removed_rows_drop_their_state(self):
        self.charges()
        posted = self.charges_day(TODAY + datetime.timedelta(days=1),
                                       ("2026-03-11", 90.0, "SGD", "blue card", "gym club"))
        self.assertIn("posted: gym (", posted)
        self.assertNotIn("gym", json.loads(self.charge_state.read_text())["rows"])
        other = "| power | power co | 50 | SGD | monthly | 2026-01-10 | blue card | auto-charge-watch | Other | |"
        self.charges_day(TODAY + datetime.timedelta(days=2), bill=other)  # gone from list -> dropped
        self.assertEqual(set(json.loads(self.charge_state.read_text())["rows"]), {"power"})  # gym dropped

    def test_one_charge_settles_one_bill(self):
        two = "\n".join(f"| {name} | {name} club | 90 | SGD | monthly | 2026-01-10 | blue card | auto-charge-watch | Other | |"
                        for name in ("gym", "swim"))
        first, second = ("2026-03-11", 90.0, "SGD", "blue card", "gym club"), ("2026-03-12", 90.0, "SGD", "blue card", "other")
        out = self.charges(first, bill=two)
        self.assertIn("posted: none", out)
        self.assertIn("CHECK gym", out)
        self.assertIn("CHECK swim", out)
        self.assertIn("posted: gym (2026-03-11 SGD 90.00 on blue card), swim (2026-03-12", self.charges(first, second, bill=two))

    def test_a_scheduled_forecast_is_not_a_charge(self):
        row = {"amount": -9000, "date": "2026-03-10", "account": "a", "payee": "p", "notes": None}
        feed = {"accounts": [{"id": "a", "name": "blue card"}], "payees": [{"id": "p", "name": "gym"}],
                "transactions": [{**row, "schedule": "s", "cleared": False}, {**row, "schedule": "s", "cleared": True},
                                 {**row, "schedule": None, "cleared": False}, {**row, "amount": 9000},
                                 ],
                "schedules": [{"name": "Gym", "payee": "p", "amount": -9000, "completed": False,
                               "date": {"start": "2026-01-10", "frequency": "monthly"}},
                              {"name": "Old", "payee": "p", "amount": -100, "completed": True, "date": "2026-01-10"},
                              {"name": "Pay", "payee": "p", "amount": 100, "completed": False, "date": "2026-01-10"}]}
        with mock.patch.object(self.job.networth, "load_config", return_value={"budgets": [{"id": "B", "currency": "SGD"}]}), \
                mock.patch.object(self.job.networth, "_get_json", side_effect=lambda url: feed[url.split("/")[-1].split("?")[0]]):
            found, planned = self.job.actual_records()
        self.assertEqual([(c["amount"], c["account"]) for c in found], [(90.0, "blue card")] * 2)
        self.assertEqual([c["scheduled"] for c in found], [True, False])
        self.assertEqual(planned, [{"date": "2026-01-10", "amount": 90.0, "currency": "SGD", "text": "Gym gym"}])

    LIVE_TEXT = ("## Bills\n| id | name | amount | currency | cadence | due | payer | handling | group | notes | actual |\n"
                 "|---|---|---|---|---|---|---|---|---|---|---|\n"
                 "| gym | club | actual | SGD | monthly | actual | blue card | auto-charge-watch | Other | | Gym Co |\n")

    def live(self, *paid, planned=(), today=TODAY):
        keys = ("date", "amount", "currency", "text", "scheduled")
        charges = [{**dict(zip(keys, row)), "account": "blue card"} for row in paid]
        plans = [dict(zip(keys, row)) for row in planned]
        return self.job.networth.parse_structured_bills(self.LIVE_TEXT, today, actual=(charges, plans))

    def test_a_bill_reads_its_amount_and_date_from_actual(self):
        plan = ("2025-01-20", 90.0, "SGD", "gym co")
        by_email = ("2026-03-11", 95.0, "SGD", "GYM CO pte", False)
        for paid, planned, expected in (
                ([by_email], [], (95.0, "2026-04-11")),
                ([], [plan], (90.0, "2026-03-20")),
                ([by_email], [plan], (95.0, "2026-04-11")),  # an email counts over a schedule
                ([(*by_email[:4], True)], [plan], (90.0, "2026-03-20")),
                ([("2026-02-11", 80.0, "SGD", "gym co", False), by_email], [], (95.0, "2026-04-11"))):
            bills, errors = self.live(*paid, planned=planned)
            self.assertEqual((errors, bills[0]["amount_native"], bills[0]["due"]), ([], *expected))

    def test_a_bill_actual_cannot_settle_is_reported_not_guessed(self):
        plan = ("2025-01-20", 90.0, "SGD", "gym co")
        for paid, planned in (([], []), ([], [plan, plan]), ([("2026-03-11", 95.0, "MYR", "gym co", False)], []),
                              ([("2026-03-19", 95.0, "SGD", "gym co", False)], [])):
            bills, errors = self.live(*paid, planned=planned)
            self.assertEqual((bills, len(errors)), ([], 1))
            self.assertIn("gym", errors[0])
        bills, errors = self.job.networth.parse_structured_bills(self.LIVE_TEXT, TODAY)
        self.assertEqual((bills, errors), ([], ["bill 'gym': Actual could not be read"]))

    def test_a_new_charge_is_compared_with_the_one_before(self):
        def report(amount):
            keys = ("date", "amount", "currency", "account", "text", "scheduled")
            rows = [("2026-02-10", 90.0, "SGD", "blue card", "gym co", False)]
            rows += [("2026-03-11", amount, "SGD", "another card", "gym co", False)] if amount else []
            return "\n".join(self.job.charge_report(self.LIVE_TEXT, TODAY, [dict(zip(keys, row)) for row in rows]))

        self.assertIn("posted: gym (2026-03-11 SGD 85.00", report(85.0))  # a small change is no question
        self.assertIn("CHECK gym: due 2026-03-10, expected SGD 90.0", report(140.0))
        self.assertIn("CHECK gym: due 2026-03-10, expected SGD 90.0", report(None))

    def test_notion_rows_in_the_window(self):
        rows = [{"id": "1", "Name": "bank-a", "Status": "active", "Action": {"start": "2026-04-01"}, "TODO": "call\nthem"},
                {"id": "2", "Name": "bank-b", "Status": "active", "Reapply (merged)": "2026-03-20", "Fee": None},
                {"id": "3", "Name": "bank-c", "Status": "active", "Action": {"start": "2027-01-01"}}]
        out = "\n".join(self.job.notion_report(rows, TODAY, 60))
        self.assertIn("bank-a [active]: Action 2026-04-01; to do: call them", out)
        self.assertIn("bank-b [active]: Reapply (merged) 2026-03-20", out)
        self.assertNotIn("bank-c", out)

    def card(self, name, claim, status="Active"):
        return {"id": f"id-{name}", "Name": name, "Status": status, "Claim Rewards": claim and {"start": claim, "end": None}}

    def run_cards(self, rows, today=TODAY, planned=()):
        """The real job, with only the Notion HTTP answers and Google Tasks replaced."""
        concepts = self.root / "concepts"
        concepts.mkdir(exist_ok=True)
        ids = {label: f"{n:08d}-0000-0000-0000-000000000000" for n, label in enumerate(("Accounts", "Insurance Plans", "cards"))}
        (concepts / "wiki-maintenance.md").write_text("".join(f"**{k}** data source (`{v}`)\n" for k, v in ids.items()))

        def prop(name, value):
            kind = {"Name": "title", "Status": "status", "Claim Rewards": "date"}[name]
            return {"type": kind, kind: [{"plain_text": value}] if kind == "title" else {"name": value} if kind == "status" else value}

        def http(url, body=None, headers=None, timeout=60):
            if url.endswith(ids["Accounts"]):
                return {"properties": {"Card Fee": {"type": "rollup"}, "x Credit Cards": {
                    "type": "relation", "relation": {"data_source_id": ids["cards"]}}}}, {}
            if url.endswith(ids["cards"] + "/query"):
                if isinstance(rows, Exception):
                    raise rows
                return {"results": [{"id": r["id"], "properties": {k: prop(k, v) for k, v in r.items() if k != "id"}}
                                    for r in rows]}, {}
            return {"results": []}, {}

        self.added, out = [], io.StringIO()
        with self.google(planned), mock.patch.object(self.job.sources, "http_json", http), \
                mock.patch.dict(os.environ, {"NOTION_API_KEY": "test"}), contextlib.redirect_stdout(out):
            self.assertEqual(self.job.main(today), 0)
        return out.getvalue()

    def card_items(self):
        return {i["title"]: i for i in json.loads(self.snapshot.read_text())["items"] if i["key"].startswith("card-claim-")}

    def test_notion_row_says_when_the_loan_is_already_paid(self):
        # friday-os#24: the agent's code tool has no budget setting, so its own paid check could not run.
        due = TODAY + datetime.timedelta(days=3)
        rows = [{"Name": "bank-a", "Status": "active", "Action": due.isoformat()}]
        line = f"- bank-a [active]: Action {due.isoformat()}"
        with mock.patch.object(self.job.tasks, "paid_accounts", lambda: [("bank-a", "loan-a")]):
            for paid in [*json.loads("[true, false, null]"), LookupError("loan-a")]:
                with self.subTest(paid=paid), mock.patch.object(self.job.tasks, "paid_into", side_effect=[paid]) as check:
                    out = self.job.notion_report(rows, TODAY, 60)[1]
                    check.assert_called_once_with("loan-a", due, TODAY)
                    self.assertTrue(out.startswith(line))
                    self.assertEqual(f"payment for {due.isoformat()} is already in Actual (loan-a)" in out, paid is True)
        with mock.patch.object(self.job.tasks, "paid_accounts", side_effect=OSError("no page")):
            self.assertEqual(self.job.notion_report(rows, TODAY, 60)[1], line)

    def test_card_claim_date_becomes_a_task_at_the_claim_lead_time(self):
        rows = [self.card("Example Miles", "2027-05-01")]
        task = ("Claim rewards: Example Miles", "2027-05-01")
        out = self.run_cards(rows, datetime.date(2027, 3, 1))  # 61 days ahead
        self.assertNotIn(task, self.added)
        self.assertEqual(self.card_items()[task[0]]["status"], "pending")
        self.assertIn("card-claim-id-Example Miles: Claim rewards: Example Miles, 2027-05-01", out)
        self.run_cards(rows, datetime.date(2027, 3, 2))  # 60 days ahead
        self.assertIn(task, self.added)
        item = self.card_items()[task[0]]
        self.assertEqual((item["type"], item["lead_days"]), ("claim_collect", 60))
        self.assertIn("not the date the points expire", item["note"])

    def test_card_claim_runs_again_without_a_second_task(self):
        rows = [self.card("card-a", "2026-04-01")]
        self.run_cards(rows)
        self.assertIn(("Claim rewards: card-a", "2026-04-01"), self.added)
        done = {"id": "1", "scheduledDate": "2026-04-01", "description": "x\nwiki-reminder-marker:card-claim-id-card-a:2026-04-01"}
        for planned in ({**done, "completed": False}, {**done, "completed": True}):
            renamed = [{**rows[0], "Name": "card-a new name"}]
            for again in (rows, renamed):
                self.run_cards(again, planned=[planned])
                self.assertFalse([title for title, _ in self.added if title.startswith("Claim")])

    def test_only_active_cards_with_a_claim_date_count(self):
        rows = [self.card(s, "2026-04-01", s) for s in ("Cancelled", "Cancelling", "Reapply")]
        out = self.run_cards([*rows, self.card("no-date", None), self.card("claimed-long-ago", "2026-01-01")])
        self.assertEqual(self.card_items(), {})
        self.assertNotIn("PROBLEM: Notion credit cards", out)

    def test_an_unreadable_card_list_is_reported_and_costs_nothing_else(self):
        renamed = [{k: v for k, v in self.card("card-a", "2026-04-01").items() if k != "Claim Rewards"}]
        for rows in (OSError("down"), [], renamed, [self.card("card-a", "2026-04-01", "In use")]):
            out = self.run_cards(rows)
            self.assertIn("PROBLEM: Notion credit cards could not be read", out)
            self.assertEqual(len(self.added), 5)

    def test_an_unreadable_source_never_costs_the_reminders(self):
        out = self.run_job()  # no budgets or Notion page in this fixture
        self.assertIn("PROBLEM: automatic charges could not be read", out)
        self.assertIn("PROBLEM: Notion could not be read", out)
        self.assertEqual(len(self.added), 5)

    def test_one_broken_page_keeps_the_others(self):
        (self.root / "entities" / "accounts" / "recurring-payments.md").unlink()
        out = self.run_job()
        self.assertIn("PROBLEM: recurring-payments.md could not be read", out)
        self.assertIn(("Read", "2026-03-18"), self.added)

    def test_a_renamed_table_is_reported_not_read_as_empty(self):
        for page, old in (("daily-habits.md", "## Weekly"), ("recurring-payments.md", "## Bills"),
                          ("important-dates.md", "## Reminders")):
            path = self.root / "entities" / "accounts" / page
            text = path.read_text()
            path.write_text(text.replace(old, "## Renamed"))
            self.assertIn(f"PROBLEM: {page}", self.run_job())
            self.assertTrue(self.added)  # the other pages still made theirs
            path.write_text(text)

    def test_tasks_outage_is_reported(self):
        self.assertIn("PROBLEM: tasks were not created", self.run_job(fail=self.job.tasks.google_mcp.AuthExpired()))
        self.assertFalse(self.snapshot.exists())

    def test_past_date_that_had_its_task_is_not_missed(self):
        page = self.root / "entities" / "accounts" / "important-dates.md"
        page.write_text(DATES.replace("2026-01-01", "2026-03-16"))
        self.assertIn("overdue-manual: long-gone", self.run_job())
        done = [{"id": "1", "completed": True, "scheduledDate": "2026-03-16",
                 "description": "wiki-reminder-marker:long-gone:2026-03-16"}]
        self.assertNotIn("overdue-manual", self.run_job(planned=done))


class NetWorthWikiTests(unittest.TestCase):
    def setUp(self):
        self.app = load("networth_server", "networth-server.py")

    def test_ended_bill_leaves_the_plan(self):
        ids = lambda day: {b["id"] for b in self.app.parse_structured_bills(BILLS, day)[0]}  # noqa: E731
        self.assertIn("tax", ids(datetime.date(2026, 3, 17)))
        self.assertNotIn("tax", ids(datetime.date(2026, 3, 18)))
        self.assertNotIn("share-collect", ids(TODAY))  # incoming money stays out of the Plan
        page = BILLS.replace("| monthly | 2026-01-17", "| quarterly | 2026-01-17").replace("ends 2026-03-17", "ends 2026-07-17")
        tax = next(b for b in self.app.parse_structured_bills(page, TODAY)[0] if b["id"] == "tax")
        self.assertEqual(tax["occurrences"], ["2026-04-17", "2026-07-17"])

    def test_missing_wiki_data_is_said(self):
        full = {"bills": [{"source": "wiki"}], "card_fees": [{}]}
        self.assertEqual(self.app.missing_wiki_data("x", "x", full), [])
        self.assertEqual(len(self.app.missing_wiki_data(*[None] * 2, full)), 2)
        self.assertEqual(len(self.app.missing_wiki_data("x", "x", {"bills": [{}], "card_fees": []})), 2)


class FreshnessTests(unittest.TestCase):
    NOW = datetime.datetime(2026, 3, 18, 9, 30, tzinfo=datetime.timezone(datetime.timedelta(hours=8)))

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for folder in ("cron", "reminders", "wiki/concepts", "tracking"):
            (self.root / folder).mkdir(parents=True)
        self.jobs([{"id": "a", "name": "one", "enabled": True, "failure_streak": 1}])
        db = sqlite3.connect(self.root / "cron" / "executions.db")
        db.execute("create table executions (job_id text, status text, claimed_at text)")
        db.commit()
        db.close()
        (self.root / "reminders" / "reminders.json").write_text('{"run_date": "2026-03-18"}')
        (self.root / "wiki" / "concepts" / "rates.md").write_text("1% <!-- verify_by: 2026-03-18 -->")
        self.trackers("2026-03-17")
        self.model = {"history": [{"date": "2026-03-18"}], "rows": []}
        self.check = load("freshness_check", "freshness-check.py")
        self.check.HOME, self.check.WIKI = str(self.root), str(self.root / "wiki")
        self.check.NETWORTH = "http://127.0.0.1:1"  # never the live app

    def jobs(self, jobs):
        (self.root / "cron" / "jobs.json").write_text(json.dumps({"jobs": jobs}))

    def trackers(self, due):
        (self.root / "tracking" / "trackers.json").write_text(json.dumps({"trackers": [
            {"id": "t", "title": "Trip", "status": "active", "date": "2026-03-01", "steps": [{"id": "s", "due": due}]},
            {"id": "u", "title": "Old", "status": "done", "date": "2025-01-01", "steps": []}]}))

    def late(self):
        reply = mock.MagicMock()
        reply.__enter__.return_value = io.StringIO(json.dumps(self.model))
        with mock.patch.object(self.check.urllib.request, "urlopen", return_value=reply):
            return self.check.find_late(self.NOW)

    def test_fresh_is_silent(self):
        self.assertEqual(self.late(), {})

    def test_every_kind_of_late(self):
        self.jobs([{"id": "a", "name": "one", "enabled": True, "failure_streak": 2},
                   {"id": "b", "name": "two", "enabled": True}, {"id": "c", "name": "off", "failure_streak": 9}])
        db = sqlite3.connect(self.root / "cron" / "executions.db")
        db.execute("insert into executions values ('b', 'running', '2026-03-18T07:30:00+08:00')")
        db.commit()
        db.close()
        (self.root / "reminders" / "reminders.json").unlink()
        self.trackers("2026-03-10")
        (self.root / "wiki" / "concepts" / "rates.md").write_text("verify_by: 2026-03-17")
        self.model = {"history": [{"date": "2026-03-16"}], "bill_errors": ["x"],
                      "rows": [{"name": "Broker", "kind": "portfolio", "counted": True, "fresh": {"level": "stale"}},
                               {"name": "Bank", "counted": True, "fresh": {"level": "stale"}},
                               {"name": "Copy", "kind": "portfolio", "counted": False, "fresh": {"level": "stale"}}]}
        late = self.late()
        self.assertEqual(set(late), {"job one", "job two", "reminders check", "trackers", "net worth snapshot",
                                     "net worth wiki pages", "net worth prices", "wiki concepts/rates.md"})
        self.assertNotIn("Copy", str(late))
        self.assertNotIn("Bank", str(late))  # only the owner can fix it: asked, no board issue
        self.assertEqual(late["trackers"], ["Trip ended 2026-03-10 but is still open"])

    def ask(self, day, *names):
        rows = [{"key": n, "name": n, "currency": "SGD", "counted": True,
                 "action": {"due": n in names, "reason": f"{n} is late."}} for n in ("Card", "Bank", "Loan")]
        rows.append({"key": "pp", "name": "Broker", "kind": "portfolio", "action": {"due": True, "reason": "x"}})
        with mock.patch.object(self.check, "networth_model", return_value={"rows": rows}):
            return self.check.accounts_to_confirm(self.NOW + datetime.timedelta(days=day))

    def test_a_due_account_is_asked_for_once_then_weekly_until_it_is_done(self):
        self.assertEqual(self.ask(0, "Card"), ["Card (SGD): Card is late."])
        self.assertEqual(self.ask(1, "Card"), [])
        self.assertEqual(self.ask(2, "Card", "Bank"), ["Bank (SGD): Bank is late."])
        self.assertEqual(self.ask(7, "Card", "Bank"), ["Card (SGD): Card is late."])
        self.assertEqual(self.ask(8, "Bank"), [])
        self.assertEqual(self.ask(9, "Card", "Bank"), ["Card (SGD): Card is late.", "Bank (SGD): Bank is late."])

    def test_the_request_is_printed_without_a_board_issue(self):
        out = io.StringIO()
        with mock.patch.object(self.check, "find_late", return_value={}), mock.patch.object(self.check, "gh") as gh, \
                mock.patch.object(self.check, "accounts_to_confirm", return_value=["Card (SGD): late."]), \
                contextlib.redirect_stdout(out):
            self.check.main()
        gh.assert_not_called()
        self.assertIn("statement", out.getvalue())
        self.assertIn("- Card (SGD): late.", out.getvalue())

    def test_a_broken_record_asks_again(self):
        (self.root / "freshness-asked.json").write_text("[broken")
        self.assertEqual(len(self.ask(0, "Card")), 1)

    def test_one_issue_and_one_message_per_item(self):
        late = {"job one": ["failed 2 runs in a row"], "reminder list": ["private detail"], "wiki a.md": ["old"]}
        open_issues = [{"title": "[cron] one: execution_failed"}, {"title": "[freshness] wiki a.md"}]
        created = []

        def gh(*args):
            if args[0] == "create":
                created.append(args)
            return json.dumps(open_issues)

        out = io.StringIO()
        with mock.patch.object(self.check, "find_late", return_value=late), mock.patch.object(self.check, "gh", gh), \
                mock.patch.object(self.check, "accounts_to_confirm", return_value=[]), \
                contextlib.redirect_stdout(out):
            self.check.main()
        self.assertEqual([a[2] for a in created], ["[freshness] reminder list"])
        self.assertNotIn("private detail", str(created))
        self.assertEqual(out.getvalue(), "Out of date:\n- reminder list: private detail\n")

    def test_board_outage_still_tells_the_owner(self):
        out = io.StringIO()
        with mock.patch.object(self.check, "find_late", return_value={"reminder list": ["old"]}), \
                mock.patch.object(self.check, "gh", side_effect=RuntimeError("down")), contextlib.redirect_stdout(out):
            self.check.main()
        self.assertIn("reminder list: old", out.getvalue())
        self.assertIn("board", out.getvalue())


if __name__ == "__main__":
    unittest.main()
