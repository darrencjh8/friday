#!/usr/bin/env python3
"""Pre-run script for the wiki-due-reminders cron job: create the reminder tasks.

Every reminder the wiki states as a table row (habits, `## Bills`, `## Reminders`) is
turned into a task here, before the agent starts, and so is the reward claim date
of every active credit card in Notion. The agent then only adds what needs judgement,
so a slow or failed agent run can no longer cost the owner that day's reminders.

It then prints what the agent used to look up one call at a time: the Notion rows with a
date coming up, and which automatic charges have already posted in Actual. Only the
charges it cannot match are left for the agent.

Always exits 0 with the outcome on stdout: the agent reads it and reports problems.
Bills are read with the net worth app's parser, so both apply one set of rules.
"""
import datetime
import hashlib
import importlib.util
import json
import os
import re
import sys
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from functools import partial

SCRIPTS = os.path.dirname(os.path.abspath(__file__))
ACCOUNTS = os.path.join(os.environ.get("WIKI_PATH", "/opt/data/home/wiki"), "entities", "accounts")
SNAPSHOT = os.environ.get("REMINDERS_SNAPSHOT", "/opt/data/reminders/reminders.json")
SGT = datetime.timezone(datetime.timedelta(hours=8))
WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
MISSED_DAYS = 7  # a one-off that never got a task is reported this long, then dropped
CHARGE_LOOKBACK_DAYS = 27  # under a month, so a monthly bill has one charge date in it
AMOUNT_DRIFT = 0.15  # a bill found by its name in Actual may cost this much more or less
EARLY_DAYS, POSTING_DAYS = 5, 5  # a charge posts up to this long before or after its date
CLAIM_COLUMN = "Claim Rewards"  # name of a date column in a Notion database
CHARGE_STATE = "/opt/data/reminders/charge-checks.json"


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, os.path.join(SCRIPTS, filename))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


networth = load("networth_server", "networth-server.py")
tasks = load("wiki_reminder_tasks", "wiki-reminder-tasks.py")
sources = load("wiki_source_snapshot", "wiki-source-snapshot.py")


def rows(text, heading):
    """Rows of the table under `## <heading>...` as dicts keyed by lower-case column name."""
    found, inside = [], False
    header = seen = None
    for line in text.splitlines():
        if line.startswith("## "):
            inside, header = line[3:].strip().lower().startswith(heading.lower()), None
        elif inside and line.startswith("|") and not set(line) <= set("|-: "):
            cells = [c.strip().strip("`") for c in line.strip().strip("|").split("|")]
            if header is None:
                header = [c.lower() for c in cells]
            else:
                found.append(dict(zip(header, cells)))
        # a renamed or deleted table must be reported, not read as "nothing due"
        seen = seen or bool(inside and header)
    if not seen:
        raise ValueError(f"no table under a '## {heading}' heading")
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


def bill_candidates(text, today, actual=None):
    bills, errors = networth.parse_structured_bills(text, today, include_collect=True, actual=actual)
    if not bills and not errors:
        raise ValueError("no bills found in the '## Bills' table")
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


def card_candidates(today):
    """The reward claim date of each active credit card in Notion.

    The page ID is the key, so a renamed card keeps its task, and no card name can match
    a `paid_account:` line meant for a loan.
    """
    cards = sources.notion(sources.notion_related(sources.notion_sources()["notion-accounts"], "Credit Cards"))[0]
    # a renamed column or status is reported, not read as "nothing to claim"
    active = [card for card in cards if card["Status"] == "Active"]
    if not active:
        raise ValueError("the card list has no active card")
    out = []
    for card in active:
        if not card[CLAIM_COLUMN]:
            continue
        date = card[CLAIM_COLUMN]["start"][:10]
        if (today - datetime.date.fromisoformat(date)).days <= MISSED_DAYS:
            out.append({"key": f"card-claim-{card['id']}", "type": "claim_collect",
                        "title": f"Claim rewards: {card['Name']}", "action_date": date,
                        "note": f"{CLAIM_COLUMN} date in Notion: when to claim, not the date the points expire. "
                                "Check the expiry with the bank."})
    return out


def read(page):
    with open(os.path.join(ACCOUNTS, page), encoding="utf-8") as handle:
        return handle.read()


def actual_records():
    """(money out of every Actual budget, its planned payments), with names filled in."""
    budgets = networth.load_config().get("budgets") or []
    if not budgets:
        raise RuntimeError("no Actual budgets configured")

    def get(job):
        return networth._get_json(f"{networth.ACTUAL_URL}/{job[1]}?budget_id={urllib.parse.quote(job[0]['id'])}")

    kinds = ("transactions", "accounts", "payees", "schedules")
    jobs = [(budget, kind) for budget in budgets for kind in kinds]
    with ThreadPoolExecutor(len(jobs)) as pool:
        answers = list(pool.map(get, jobs))
    charges, planned = [], []
    for i, budget in enumerate(budgets):
        rows_, accounts, payees, schedules = answers[len(kinds) * i:len(kinds) * (i + 1)]
        payees = {p["id"]: p.get("name") or "" for p in payees}
        currency = budget.get("currency", "SGD")
        charges += networth.outgoing_charges(currency, rows_, accounts, payees)
        planned += networth.planned_payments(currency, schedules, payees)
    return charges, planned


def match_charge(bill, charges):
    """(charges that would settle this automatic bill, merely similar charges)."""
    due = datetime.date.fromisoformat(bill["due"])
    amount = bill.get("amount_gross_native") or bill["amount_native"]
    words = {w for w in networth._bill_tokens(bill["name"]) if len(w) > 3}
    sure, similar = [], []
    for charge in charges:
        if not -EARLY_DAYS <= (datetime.date.fromisoformat(charge["date"]) - due).days <= 2 * POSTING_DAYS:
            continue
        shared = words & networth._bill_tokens(charge["text"])
        named = bool(shared) and 2 * len(shared) >= len(words)
        same = amount is not None and charge["currency"] == bill["currency"] and networth._close(charge["amount"], amount)
        if bill.get("actual") and charge["currency"] == bill["currency"] and bill["actual"].lower() in charge["text"].lower():
            # the wiki names this charge, so a small price change is not worth a question
            fits = amount is None or networth._close(charge["amount"], amount, AMOUNT_DRIFT)
            (sure if fits else similar).append(charge)
            continue
        payer = bool(charge["account"]) and charge["account"].lower() in bill["payer"].lower()
        if same and (shared or payer) or amount is None and named:
            sure.append(charge)
        elif same or named:
            similar.append(charge)
    if amount is None and len(sure) > 1:  # nothing but the name to go by, so more than one is a guess
        return [], sure
    return sure, similar


def _load_charge_state(path):
    try:
        with open(path, encoding="utf-8") as handle:
            rows = json.load(handle).get("rows")
        return rows if isinstance(rows, dict) else {}
    except Exception:  # noqa: BLE001 - missing or broken state means report it
        return {}


def _save_charge_state(path, rows):
    try:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        tmp = f"{path}.{os.getpid()}.tmp"
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump({"version": 1, "rows": rows}, handle)
        os.replace(tmp, path)
    except OSError:
        pass  # a state write failure must not hide today's report


def charge_report(text, today, charges, planned=(), state_path=None):
    """Lines on every automatic charge due lately: posted, still in time, or left to check.

    A charge printed as CHECK is remembered in state_path: on later days an
    unchanged one (same id, due date and fingerprint) is listed as already
    reported instead of CHECK. Same-day reruns, changes and bad state say CHECK.
    """
    state_path = state_path or os.environ.get("CHARGE_CHECK_STATE") or CHARGE_STATE
    previous = _load_charge_state(state_path)
    start = today - datetime.timedelta(days=CHARGE_LOOKBACK_DAYS)
    show = "{date} {currency} {amount:.2f} on {account}".format_map
    posted, waiting, check, reported, used, next_rows = [], [], [], [], [], {}
    bills = [bill for bill in networth.parse_structured_bills(text, start, include_collect=True, actual=(charges, planned))[0]
             if bill["handling"].startswith("auto") and bill["due"] <= today.isoformat()]
    matches = [match_charge(bill, charges) for bill in bills]
    for bill, (sure, similar) in zip(bills, matches):
        # one charge settles one bill: with fewer charges than bills they fit, one may be missing
        rivals = sum(any(c is mine for c in other for mine in sure) for other, _ in matches)
        if sure and len(sure) >= rivals:
            found = next((c for c in sure if not any(c is u for u in used)), sure[0])
            used.append(found)
            posted.append(f"{bill['id']} ({show(found)})")
            continue
        similar = sure + similar
        if not similar and (today - datetime.date.fromisoformat(bill["due"])).days <= POSTING_DAYS:
            waiting.append(f"{bill['id']} (due {bill['due']})")
        else:
            seen = "; ".join(f"{show(c)}: {' '.join(c['text'].split())[:60]}" for c in similar[:3]) or "nothing similar"
            detail = (f"due {bill['due']}, expected {bill['currency'] or ''} "
                      f"{bill.get('amount_gross_native') or bill['amount_native'] or 'any amount'}, "
                      f"payer {bill['payer']}, handling {bill['handling']}. Seen: {seen}")
            fp = hashlib.sha256(detail.encode("utf-8")).hexdigest()
            old = previous.get(bill["id"])
            old = old if isinstance(old, dict) else {}
            try:
                old_day = datetime.date.fromisoformat(str(old.get("reported", "")))
            except ValueError:
                old_day = None
            if old.get("due") == bill["due"] and old.get("fingerprint") == fp and old_day and old_day < today:
                reported.append(f"- already reported on {old_day.isoformat()} (unchanged, finished): "
                                f"{bill['id']} (due {bill['due']})")
                next_rows[bill["id"]] = {"due": bill["due"], "fingerprint": fp, "reported": old_day.isoformat()}
            else:
                check.append(f"- CHECK {bill['id']}: {detail}")
                next_rows[bill["id"]] = {"due": bill["due"], "fingerprint": fp, "reported": today.isoformat()}
    # only rows still needing a check stay remembered: posted or delisted rows drop out
    _save_charge_state(state_path, next_rows)
    return ["Automatic charges, matched against Actual Budget:", f"- posted: {', '.join(posted) or 'none'}",
            f"- still within {POSTING_DAYS} days of the charge date: {', '.join(waiting) or 'none'}",
            *reported, *(check or ["- nothing left to check"])]


def paid_note(name, dates, today):
    """Say when this cycle's payment is already in Actual. Checked here because the agent's
    code tool runs without the budget setting, so the helper's own check cannot tell there."""
    try:
        account = tasks.wiki_paid_account("-".join(re.findall(r"[a-z0-9]+", str(name).lower())))
        paid = [d for d in dates if account and tasks.paid_into(account, datetime.date.fromisoformat(d), today)]
        if paid:
            return f"; the payment for {', '.join(paid)} is already in Actual ({account}): no payment reminder for it"
    except Exception:  # noqa: BLE001 - not known: the row stays as it is and the helper decides
        pass
    return ""


def notion_report(rows_, today, days):
    """Account rows in Notion with a date from a week ago to the longest lead time ahead."""
    first, last = (today - datetime.timedelta(days=MISSED_DAYS)).isoformat(), (today + datetime.timedelta(days=days)).isoformat()
    lines = []
    for row in rows_:
        dates = {k: str(v.get("start") if isinstance(v, dict) else v)[:10] for k, v in row.items() if k != "id"}
        dates = {k: v for k, v in dates.items() if re.fullmatch(r"\d{4}-\d\d-\d\d", v) and first <= v <= last}
        if dates:
            todo = " ".join(str(row.get("TODO") or "").split())[:160]
            lines.append(f"- {row.get('Name')} [{row.get('Status')}]: {', '.join(f'{k} {v}' for k, v in dates.items())}"
                         + (f"; to do: {todo}" if todo else "") + paid_note(row.get("Name"), dates.values(), today))
    return [f"Notion rows dated {first} to {last}:", *(sorted(lines) or ["- none"])]


def report(today, actual):
    """What the agent needs next, each source on its own so one outage hides only itself."""
    def charges():
        if isinstance(actual, BaseException):
            raise actual
        return charge_report(read("recurring-payments.md"), today, *actual)

    def notion():
        return notion_report(sources.notion(sources.notion_sources()["notion-accounts"])[0], today, max(tasks.lead_days().values()))

    for name, build in (("automatic charges", charges), ("Notion", notion)):
        try:
            print("\n".join(build()))
        except (
            Exception,  # noqa: BLE001 - the agent falls back to its own lookup
            SystemExit,
        ) as error:
            print(f"PROBLEM: {name} could not be read: {type(error).__name__}: {error}")


def main(today=None):
    today = today or datetime.datetime.now(SGT).date()
    candidates, problems = [], []
    try:
        actual = actual_records()
    except (Exception, SystemExit) as error:  # noqa: BLE001 - reported with the charges
        actual = error
    bills = partial(bill_candidates, actual=None if isinstance(actual, BaseException) else actual)
    # each page on its own: one unreadable page must not cost the others their reminders
    for page, build in (("daily-habits.md", habit_candidates), ("recurring-payments.md", bills),
                        ("important-dates.md", dated_candidates)):
        try:
            result = build(read(page), today)
        except Exception as error:  # noqa: BLE001 - reported below
            problems.append(f"{page} could not be read: {type(error).__name__}: {error}")
            continue
        found, errors = result if isinstance(result, tuple) else (result, [])
        candidates += found
        problems += errors
    cards = []
    try:
        cards = card_candidates(today)
    except Exception as error:  # noqa: BLE001 - reported below
        problems.append(f"Notion credit cards could not be read: {type(error).__name__}: {error}")
    candidates += cards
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
    if cards:
        print("Card claim dates from Notion, already in the result above; do not send them to the helper again:")
        for card in cards:
            print(f"- {card['key']}: {card['title']}, {card['action_date']}")
    for problem in problems:
        print(f"PROBLEM: {problem}")
    report(today, actual)
    return 0


if __name__ == "__main__":
    sys.exit(main())
