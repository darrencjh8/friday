#!/usr/bin/env python3
"""Pre-run script for the wiki-due-reminders cron job: create the reminder tasks.

Every reminder the wiki states as a table row (habits, `## Bills`, `## Reminders`) is
turned into a task here, before the agent starts. The agent then only adds what needs
judgement (Notion dates, missed automatic charges, already-done checks), so a slow or
failed agent run can no longer cost the owner that day's reminders.

Always exits 0 with the outcome on stdout: the agent reads it and reports problems.
Bills are read with the net worth app's parser, so both apply one set of rules.
"""
import datetime
import importlib.util
import os
import re
import sys

SCRIPTS = os.path.dirname(os.path.abspath(__file__))
ACCOUNTS = os.path.join(os.environ.get("WIKI_PATH", "/opt/data/home/wiki"), "entities", "accounts")
SNAPSHOT = os.environ.get("REMINDERS_SNAPSHOT", "/opt/data/reminders/reminders.json")
SGT = datetime.timezone(datetime.timedelta(hours=8))
WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
MISSED_DAYS = 7  # a one-off that never got a task is reported this long, then dropped


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, os.path.join(SCRIPTS, filename))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


networth = load("networth_server", "networth-server.py")
tasks = load("wiki_reminder_tasks", "wiki-reminder-tasks.py")


def rows(text, heading):
    """Rows of the table under `## <heading>...` as dicts keyed by lower-case column name."""
    found, inside = [], False
    header = None
    for line in text.splitlines():
        if line.startswith("## "):
            inside, header = line[3:].strip().lower().startswith(heading.lower()), None
        elif inside and line.startswith("|") and not set(line) <= set("|-: "):
            cells = [c.strip().strip("`") for c in line.strip().strip("|").split("|")]
            if header is None:
                header = [c.lower() for c in cells]
            else:
                found.append(dict(zip(header, cells)))
    return found


def next_monthly(day, today):
    due = networth._safe_date(today.year, today.month, day)
    return due if due >= today else networth._add_months(due, 1, day)


def habits(text, today):
    for row in rows(text, "Daily candidates"):
        yield row, "daily", today
    for row in rows(text, "Weekly candidates"):
        day = next((i for i, name in enumerate(WEEKDAYS) if name in row.get("recurrence", "").lower()), None)
        yield row, "weekly", None if day is None else today + datetime.timedelta(days=(day - today.weekday()) % 7)
    for row in rows(text, "Monthly candidate"):
        day = re.search(r"\b([1-9]|[12]\d|3[01])(?:st|nd|rd|th)\b", row.get("recurrence", ""))
        yield row, "monthly", next_monthly(int(day.group(1)), today) if day else None


def habit_candidates(text, today):
    return [{"key": row.get("candidate key", ""), "type": kind, "title": row.get("title", ""),
             # an unreadable recurrence goes through as a bad date, which the helper reports
             "action_date": due.isoformat() if due else row.get("recurrence", ""),
             "note": row.get("note", "")} for row, kind, due in habits(text, today)]


def bill_candidates(text, today):
    bills, errors = networth.parse_structured_bills(text, today, include_collect=True)
    out = []
    for bill in bills:
        collect = "collect" in (bill["name"] + " " + bill["notes"]).lower()
        kind = "monthly" if bill["cadence"] == "monthly" else "claim_collect" if collect else "annual_oneoff"
        amount = "" if bill["amount_native"] is None else f"{bill['currency']} {bill['amount_native']:.2f}"
        out.append({"key": bill["id"], "type": kind, "title": bill["name"], "action_date": bill["due"],
                    "note": "; ".join(filter(None, [amount, bill["payer"], bill["notes"]])),
                    "handling": bill["handling"]})
    return out, errors


def dated_candidates(text, today):
    """`## Reminders` rows: id, title, type, date, repeat (empty = once), notes."""
    out = []
    for row in rows(text, "Reminders"):
        date, step = row.get("date", ""), {"monthly": 1, "quarterly": 3, "annual": 12}.get(row.get("repeat", "").lower())
        try:
            due = anchor = datetime.date.fromisoformat(date)
            while step and due < today:
                due = networth._add_months(due, step, anchor.day)
            if (today - due).days > MISSED_DAYS:
                continue
            date = due.isoformat()
        except ValueError:
            pass  # passed through as is: the helper reports the bad date
        out.append({"key": row.get("id", ""), "type": row.get("type", ""), "title": row.get("title", ""),
                    "action_date": date, "note": row.get("notes", "")})
    return out


def read(page):
    with open(os.path.join(ACCOUNTS, page), encoding="utf-8") as handle:
        return handle.read()


def main(today=None):
    today = today or datetime.datetime.now(SGT).date()
    candidates, problems = [], []
    # each page on its own: one unreadable page must not cost the others their reminders
    for page, build in (("daily-habits.md", habit_candidates), ("recurring-payments.md", bill_candidates),
                        ("important-dates.md", dated_candidates)):
        try:
            result = build(read(page), today)
        except Exception as error:  # noqa: BLE001 - reported below
            problems.append(f"{page} could not be read: {type(error).__name__}: {error}")
            continue
        found, errors = result if isinstance(result, tuple) else (result, [])
        candidates += found
        problems += errors
    print(f"Today: {today.isoformat()}. Reminder tasks already handled from the wiki tables:")
    try:
        code = tasks.main(today_override=today, snapshot_path=SNAPSHOT, candidates=candidates)
    except (
        Exception,  # noqa: BLE001 - reported below
        SystemExit,
    ) as error:
        problems.append(f"tasks were not created: {error}")
    else:
        if code == 2:
            problems.append("tasks were not created: see the line above")
    for problem in problems:
        print(f"PROBLEM: {problem}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
