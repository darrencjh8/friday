#!/usr/bin/env python3
"""Create deduplicated Google Tasks for wiki reminder candidates.

Reads candidate JSON on stdin, enforces per-type lead windows, and writes
the tasks through google_mcp.py. It never edits task text or
due dates, and never deletes; its only sanctioned mutation auto-closes
stale open daily-habit tasks dated before today (marks completed, keeps
them retrievable). A manual payment whose `paid_account` already received
money this cycle in Actual Budget gets no task. Each candidate is processed
independently: valid due tasks are created first, then the stale-close
sweep runs, then problems are reported. Before creating, an open same-date
task in another list sharing a distinctive key/title word blocks creation:
nothing is written, the clash is reported as a problem, and the other lists
are only ever read.
"""

import datetime as datetime_module
import functools
import importlib.util
import json
import os
import re
import sys
import urllib.parse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import google_mcp  # noqa: E402  (same directory)

AGENT_PAGE = os.path.join(os.environ.get("WIKI_PATH", "/opt/data/home/wiki"),
                          "entities", "friday-agent.md")
MARKER_PREFIX = "wiki-reminder-marker:"


@functools.lru_cache(maxsize=None)
def task_list():
    """The reminder list name, loaded at runtime from wiki entities/friday-agent.md
    (**Reminder task list**). No-hardcode (friday-os#93): this script carries
    only the page pointer, never a copy of the name."""
    try:
        text = open(AGENT_PAGE, encoding="utf-8").read()
    except OSError as exc:
        raise SystemExit(f"cannot read wiki page {AGENT_PAGE}: {exc}")
    anchor = text.find("Reminder task list")
    match = re.search(r"list named `([^`]+)`", text[anchor:anchor + 600]) if anchor >= 0 else None
    if not match:
        raise SystemExit(f"reminder list name not found in {AGENT_PAGE}")
    return match.group(1)

DATES_PAGE = os.path.join(os.environ.get("WIKI_PATH", "/opt/data/home/wiki"),
                          "entities", "accounts", "important-dates.md")


def lead_table():
    """type -> lead_days, parsed from the wiki page
    entities/accounts/important-dates.md (## Reminder cadence table).
    No-hardcode (friday-os#93): the wiki page is the sole source for these
    values; this script carries only the page pointer and the row shape."""
    try:
        text = open(DATES_PAGE, encoding="utf-8").read()
    except OSError as exc:
        raise SystemExit(f"cannot read wiki page {DATES_PAGE}: {exc}")
    section = re.search(r"^## Reminder cadence\s*$", text, re.M)
    if not section:
        raise SystemExit(f"lead table not found in {DATES_PAGE}")
    tail = text[section.end():]
    nxt = re.search(r"^## ", tail, re.M)
    if nxt:
        tail = tail[:nxt.start()]
    table = {}
    for kind, days in re.findall(r"^\|\s*(\w+)\s*\|\s*(\d+)\s*\|", tail, re.M):
        table[kind] = int(days)
    window = re.search(r"paid_window_days:\s*(\d+)", tail)
    if not table or not window:
        raise SystemExit(f"lead table not found in {DATES_PAGE}")
    return table, int(window.group(1))


@functools.lru_cache(maxsize=None)
def lead_days():
    return lead_table()[0]


@functools.lru_cache(maxsize=None)
def paid_window_days():
    return lead_table()[1]


@functools.lru_cache(maxsize=None)
def paid_accounts():
    """key words -> Actual account, from `paid_account: <key words> = <account>` lines
    on the same wiki page. The agent makes the keys of Notion items and used to forget
    the account, so the check it feeds was skipped."""
    with open(DATES_PAGE, encoding="utf-8") as page:
        return re.findall(r"^paid_account:\s*([a-z0-9-]+)\s*=\s*(.+?)\s*$", page.read(), re.M)


def wiki_paid_account(key):
    """The account whose words appear whole in this key; "" when none or several do."""
    found = {account for words, account in paid_accounts() if f"-{words}-" in f"-{key.lower()}-"}
    return found.pop() if len(found) == 1 else ""


# Payment handling class -> (task, exceptions). task "lead" keeps the lead
# window above; "on-date" creates a "Record:" task only on the charge date;
# None creates nothing. Exceptions are the only things an auto class may
# report, and only as problems (Dots), never as tasks. A candidate without
# "handling" is manual-pay, so habits and unclassified rows keep coverage.
# Add a class here: one line.
HANDLING = {
    "manual-pay": ("lead", ()),
    "auto-charge-no-action": (None, ("failed-charge", "missing-posting")),
    "auto-charge-watch": (None, ("failed-charge", "missing-posting",
                                 "amount-change", "date-change",
                                 "missing-statement")),
    "auto-charge-record": ("on-date", ("failed-charge", "missing-posting")),
    "not-mine": (None, ()),
}


# A payment into the candidate's `paid_account` this many days before its due
# date, or later, counts as this cycle's payment: no reminder task is needed.
# The day count comes from the wiki (paid_window_days(), above).


def _snapshot_module():
    """wiki-source-snapshot.py, for its read-only Actual helpers."""
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "wiki-source-snapshot.py")
    spec = importlib.util.spec_from_file_location("wiki_source_snapshot", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def paid_into(account, due, current):
    """True when Actual shows a transfer into `account` this cycle, False when not,
    None when Actual cannot tell (the reminder is then created as before).
    LookupError when Actual has no account by that name.

    ponytail: SGD budget only; a MYR account is not found.
    """
    try:
        snap = _snapshot_module()
        budget = os.environ["ACTUAL_PRIMARY_BUDGET_FILE"]
        ctx = snap.mcp_call("http://expense-tracker:8080/mcp", "fetch_context", {"budget_id": budget})
        ids = {a.get("id") for a in ctx["accounts"] if a.get("name") == account}
        since = (due - datetime_module.timedelta(days=paid_window_days())).isoformat()
        query = urllib.parse.urlencode({"budget_id": budget, "since_date": since})
        txns, _ = snap.http_json(f"http://actual-api:3000/transactions?{query}")
    except Exception:  # noqa: BLE001 - an unreadable Actual never hides a reminder
        return None
    if not ids:
        raise LookupError(account)
    # a payment is moved from another own account: cashback and balance corrections are not.
    # an uncleared row made by a schedule is a forecast, not evidence of a payment
    return any(t.get("account") in ids and (t.get("amount") or 0) > 0 and t.get("transfer_id")
               and (t.get("cleared") or not t.get("schedule"))
               and (t.get("date") or "") <= current.isoformat() for t in txns)


def marker_for(key, action_date):
    return f"{MARKER_PREFIX}{key}:{action_date}"


GENERIC_WORDS = {"a", "an", "the", "collect", "payment", "pay", "bill",
                 "cost", "sharing", "share", "shares", "record", "renew",
                 "renewal", "due", "check", "for", "to", "of", "on"}


def _words(text):
    return re.findall(r"[a-z0-9]+", str(text or "").lower())


def view_tasks(list_name=None, include_completed=True):
    """Task records for one list; the reminder list includes completed/hidden.
    list_name None reads the wiki-named reminder list (task_list()).
    """
    if list_name is None:
        list_name = task_list()
    try:
        list_id = google_mcp.list_id(list_name)
        if not list_id:
            raise RuntimeError(f"list not found: {list_name}")
        return google_mcp.tasks(list_id, completed=include_completed)
    except google_mcp.AuthExpired as error:
        raise SystemExit(str(error))
    except (RuntimeError, OSError) as error:
        raise SystemExit(f"tasks view failed: {error}")


def markers_from_tasks(tasks):
    """Derive {marker: due} from view_tasks() records."""
    found = {}
    for task in tasks:
        notes = task.get("notes") or ""
        for line in str(notes).splitlines():
            line = line.strip()
            if line.startswith(MARKER_PREFIX):
                found[line] = task.get("due") or ""
    return found


def existing_markers():
    """Return {marker: due} for every task in the reminder list, including completed."""
    return markers_from_tasks(view_tasks())


def view_other_tasks():
    """[(list name, tasks)] for every list except the reminder list. Read-only."""
    try:
        names = [item.get("title", "") for item in google_mcp.task_lists()]
    except google_mcp.AuthExpired as error:
        raise SystemExit(str(error))
    except (RuntimeError, OSError) as error:
        raise SystemExit(f"task lists failed: {error}")
    return [(name, view_tasks(name, include_completed=False))
            for name in names if name != task_list()]


def cross_list_conflict(other_lists, key, title, action_date):
    """(list, title, due) of an open same-date task in another list sharing
    a distinctive key/title word, else None.

    ponytail: one shared distinctive word is enough to block and be
    reported for a human to judge; the other list is never touched.
    """
    keywords = {w for w in _words(key) + _words(title)
                if w not in GENERIC_WORDS and len(w) > 1}
    if not keywords:
        return None
    for list_name, tasks in other_lists:
        for task in tasks or []:
            if not isinstance(task, dict) or task.get("status") != "needsAction":
                continue
            if task.get("due") != action_date:
                continue
            if keywords & set(_words(task.get("title"))):
                return list_name, str(task.get("title") or ""), action_date
    return None


def close_stale_daily(tasks, daily_keys, current):
    """Close stale open daily-habit tasks from earlier days.

    Only tasks carrying our marker line, whose key is in today's daily
    candidates, whose stored date parses, is strictly before today, and
    whose status is the open `needsAction`, are closed — mark completed
    with `complete_task`, never deleted. Anything
    ambiguous or unknown (missing/other status, missing id, unparseable
    date, unknown key) is skipped: the failure mode is a lingering task
    the user can still see, never a wrong close.
    """
    closed, problems = [], []
    for task in tasks:
        if not isinstance(task, dict):
            continue
        status = task.get("status")
        task_id = task.get("id")
        # Only a known open status is closed: anything unknown (missing
        # status, unknown token) is skipped — a lingering task the user
        # can still see, never a wrong close.
        if status != "needsAction" or not task_id:
            continue
        due_date = None
        target = None
        for line in str(task.get("notes") or "").splitlines():
            line = line.strip()
            if not line.startswith(MARKER_PREFIX):
                continue
            # Date is after the LAST colon: keys may contain colons.
            key, _, date_text = line[len(MARKER_PREFIX):].rpartition(":")
            if key not in daily_keys:
                continue
            try:
                candidate_day = datetime_module.date.fromisoformat(
                    date_text.split("T")[0])
            except ValueError:
                continue
            if candidate_day < current:
                due_date = candidate_day
                target = task_id
                break
        if target is None:
            continue
        try:
            google_mcp.call("tasks", "complete_task", {"taskId": target})
        except (google_mcp.AuthExpired, RuntimeError, OSError) as error:
            problems.append(f"close-failed: {key}: {error}")
            continue
        closed.append(key)
    return closed, problems


def create_task(title, notes, due):
    list_id = google_mcp.list_id(task_list())
    if not list_id:
        raise RuntimeError(f"list not found: {task_list()}")
    google_mcp.add_task(list_id, title, notes, due)


def today():
    # Singapore date, as wiki-due-reminders.py stamps the snapshot: the container
    # clock is UTC, and a date mismatch replaces the snapshot instead of adding to it.
    sgt = datetime_module.timezone(datetime_module.timedelta(hours=8))
    return datetime_module.datetime.now(sgt).date()


SNAPSHOT_VERSION = 1


def write_snapshot(path, payload):
    """Atomic JSON snapshot for the reminders UI and the agent.

    The wiki stays the human-authored source; this file is the machine
    truth the dashboard renders and the next agent run reads instead of
    re-parsing prose dates. Task titles/notes are user data — the file
    lives on the persisted volume and is served tailnet-only.
    """
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2)
    os.replace(tmp, path)


def earlier_items(path, run_date, keys):
    """(items, problems, closed) a previous run already put in today's snapshot.

    The pre-run script and the agent both write it, so the second adds to the
    first; an item sent again replaces the earlier one.
    """
    try:
        with open(path, encoding="utf-8") as handle:
            snapshot = json.load(handle)
        if snapshot["run_date"] != run_date:
            return [], [], 0
        return ([i for i in snapshot["items"] if i["key"] not in keys],
                snapshot["problems"], snapshot["summary"]["closed"])
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
    ):
        return [], [], 0


def main(today_override=None, snapshot_path=None, candidates=None):
    try:
        if candidates is None:
            candidates = json.load(sys.stdin)
    except json.JSONDecodeError as error:
        print(f"invalid candidate JSON: {error}")
        return 2
    if not isinstance(candidates, list):
        print("candidate JSON must be a list")
        return 2

    current = today_override or today()
    try:
        tasks = view_tasks()
        existing = markers_from_tasks(tasks)
        other_lists = view_other_tasks()
    except SystemExit as error:
        print(error)
        return 2
    daily_keys = {item.get("key") for item in candidates
                  if isinstance(item, dict)
                  and item.get("type") == "daily"
                  and isinstance(item.get("key"), str) and item.get("key")}

    created, skipped, pending = [], [], []
    problems = []
    items = []

    for item in candidates:
        if not isinstance(item, dict):
            problems.append("unclassified: non-object candidate")
            items.append({"key": "", "type": "", "title": "",
                          "action_date": "", "days_left": None,
                          "lead_days": None, "status": "unclassified",
                          "note": ""})
            continue
        key = item.get("key") or ""
        kind = item.get("type") or ""
        title = item.get("title") or ""
        action_date = item.get("action_date") or ""
        note = item.get("note") or ""
        handling = item.get("handling") or "manual-pay"
        exception = item.get("exception") or ""
        paid_account = item.get("paid_account") or ""
        if (
            not isinstance(paid_account, str)
            or not isinstance(handling, str)
            or handling not in HANDLING
            or not isinstance(exception, str)
            or (exception and exception not in HANDLING[handling][1])
            or not isinstance(kind, str)
            or kind not in lead_days()
            or not isinstance(key, str)
            or not key
            or not isinstance(title, str)
            or not title
            or not isinstance(action_date, str)
            or not isinstance(note, str)
            or "\n" in key
            or "\r" in key
        ):
            problems.append(f"unclassified: {key or title or item!r}")
            items.append({"key": key if isinstance(key, str) else "",
                          "type": kind if isinstance(kind, str) else "",
                          "title": title if isinstance(title, str) else "",
                          "action_date": action_date
                          if isinstance(action_date, str) else "",
                          "days_left": None, "lead_days": None,
                          "status": "unclassified",
                          "note": note if isinstance(note, str) else ""})
            continue
        wiki_account = wiki_paid_account(key)
        paid_account = wiki_account or paid_account
        try:
            due = datetime_module.date.fromisoformat(action_date)
        except ValueError:
            problems.append(f"unclassified: bad date {key}: {action_date!r}")
            items.append({"key": key, "type": kind, "title": title,
                          "action_date": action_date, "days_left": None,
                          "lead_days": None, "status": "unclassified",
                          "note": note})
            continue
        days_left = (due - current).days
        task_mode = HANDLING[handling][0]
        window = lead_days()[kind] if task_mode == "lead" else 0
        marker = marker_for(key, action_date)
        entry = {"key": key, "type": kind, "title": title,
                 "action_date": action_date, "days_left": days_left,
                 "lead_days": window, "status": "", "note": note,
                 "handling": handling}
        if exception:
            detail = f" ({note})" if note else ""
            problems.append(f"exception: {key}: {exception}{detail}")
            entry["status"] = "exception"
            items.append(entry)
            continue
        if task_mode is None or (task_mode == "on-date" and days_left > 0):
            entry["status"] = "auto"
            items.append(entry)
            continue
        if task_mode == "on-date":
            title = f"Record: {title}"
        if days_left < 0 and marker in existing:
            # it had its task; only a date that never got one was missed
            skipped.append(key)
            entry["status"] = "skipped"
            items.append(entry)
            continue
        if days_left < 0:
            problems.append(f"overdue-manual: {key} was due {action_date}")
            entry["status"] = "overdue-manual"
            items.append(entry)
            continue
        if days_left > window:
            pending.append(f"{key} due {action_date} ({days_left}d)")
            entry["status"] = "pending"
            items.append(entry)
            continue
        if marker in existing:
            if existing[marker] and existing[marker] != action_date:
                problems.append(
                    f"conflict: {key} wiki date {action_date} "
                    f"vs task due {existing[marker]}"
                )
                entry["status"] = "conflict"
            else:
                skipped.append(key)
                entry["status"] = "skipped"
            items.append(entry)
            continue
        paid = False
        if paid_account and handling == "manual-pay":
            try:
                paid = paid_into(paid_account, due, current)
            except LookupError:
                if wiki_account:  # renamed or closed: without a message the check would just stop
                    problems.append(f"paid-check: {key}: Actual has no account named {wiki_account!r}; "
                                    "correct its paid_account line on wiki important-dates.md")
        if paid:
            skipped.append(key)
            entry["status"] = "paid"
            items.append(entry)
            continue
        conflict = cross_list_conflict(other_lists, key, title, action_date)
        if conflict:
            list_name, other_title, other_due = conflict
            problems.append(
                f"cross-list-conflict: {key} duplicates {list_name} task "
                f"{other_title!r} due {other_due}")
            entry["status"] = "conflict"
            items.append(entry)
            continue
        notes = note.rstrip() + f"\n{marker}"
        try:
            create_task(title, notes, action_date)
        except (google_mcp.AuthExpired, RuntimeError, OSError) as error:
            problems.append(f"create-failed: {key}: {error}")
            entry["status"] = "create-failed"
            items.append(entry)
            continue
        existing[marker] = action_date
        created.append(key)
        entry["status"] = "created"
        items.append(entry)

    closed, close_failures = close_stale_daily(tasks, daily_keys, current)
    problems.extend(close_failures)

    if snapshot_path:
        old_items, old_problems, old_closed = earlier_items(
            snapshot_path, current.isoformat(), {i["key"] for i in items})
        all_items = old_items + items
        status = [i["status"] for i in all_items]
        write_snapshot(snapshot_path, {
            "version": SNAPSHOT_VERSION,
            "generated_at": datetime_module.datetime.now(
                datetime_module.timezone.utc).isoformat(),
            "run_date": current.isoformat(),
            "task_list": task_list(),
            "items": all_items,
            "problems": list(dict.fromkeys(old_problems + problems)),
            "summary": {"created": status.count("created"),
                        "skipped": status.count("skipped") + status.count("paid"),
                        "pending": status.count("pending"),
                        "closed": old_closed + len(closed)},
        })
    print(json.dumps({
        "created": created, "skipped": skipped,
        "pending": pending, "problems": problems,
        "closed": closed,
    }, indent=2))
    return 1 if problems else 0


if __name__ == "__main__":
    snapshot = None
    argv = sys.argv[1:]
    if "--snapshot-out" in argv:
        idx = argv.index("--snapshot-out")
        try:
            snapshot = argv[idx + 1]
        except IndexError:
            raise SystemExit("--snapshot-out needs a path")
    else:
        for arg in argv:
            if arg.startswith("--snapshot-out="):
                snapshot = arg.split("=", 1)[1]
    raise SystemExit(main(snapshot_path=snapshot))
