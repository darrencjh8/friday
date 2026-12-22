#!/usr/bin/env python3
"""Pre-run context for the look-ahead cron job: the next 90 days of his calendar and Friday's,
the open tasks due in that time, and the trackers.

proactive-tick sees 14 days and reports changes, so something booked months ago is never
looked at again. This prints the whole horizon once a day; the agent works out what each
commitment still needs and keeps it in the tracker store (tracker.py). Reads only.
"""
import datetime
import importlib.util
import json
import os
import subprocess
import sys

SCRIPTS = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPTS)
import tracker  # noqa: E402

DAYS = 90  # the most `gcal events` reads

_spec = importlib.util.spec_from_file_location("proactive_tick", os.path.join(SCRIPTS, "proactive-tick.py"))
tick = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tick)


def calendar_events(gcal):
    """His primary calendar plus the Friday calendar (events Friday added), in start order."""
    events = list(gcal.list_events(DAYS))
    friday = gcal.friday_calendar_id(create=False)
    if friday:
        events += [dict(e, summary=f"[Friday calendar] {e.get('summary', '')}") for e in gcal.list_events(DAYS, friday)]
    return sorted((e for e in events if e.get("status") != "cancelled"), key=lambda e: e.get("start") or "")


def gtasks(*args):
    done = subprocess.run([sys.executable, os.path.join(SCRIPTS, "gtasks.py"), *args], capture_output=True, text=True, timeout=60)
    if done.returncode == 3:
        raise tick.TasksAuthExpired
    if done.returncode != 0:
        raise RuntimeError((done.stderr or done.stdout).strip()[:200])
    return done.stdout


def open_tasks(today):
    """Open tasks on every list that are due within DAYS (undated ones belong to the tick)."""
    last = (today + datetime.timedelta(days=DAYS)).isoformat()
    lines = []
    for name in filter(None, (n.strip() for n in gtasks("tasklists", "view").splitlines())):
        for task in json.loads(gtasks("tasks", "view", "-l", name, "--format=json") or "[]"):
            if task.get("status") != "completed" and (task.get("due") or "")[:10] and task["due"][:10] <= last:
                lines.append(f"{tick.task_line(task)} [list: {name}]")
    return lines


def main():
    sections = []
    try:
        gcal = tick.google("gcal")
        events = calendar_events(gcal) if gcal else []
        if not gcal:
            sections.append("ALERT: calendar is not connected")
    except Exception as error:  # reported, never hidden: trackers still get their check
        events = []
        sections.append(tick.AUTH_EXPIRED_LINE if tick._is_google_auth_expired(error)
                        else f"ALERT: calendar failed: {error}")
    if events:
        sections.append(f"## calendar, next {DAYS} days\n" + "\n".join(
            f"{tick.event_line(e)} [{e.get('start')} to {e.get('end')}]" for e in events))
    try:
        tasks = open_tasks(datetime.datetime.now(tick.SGT).date())
    except tick.TasksAuthExpired:
        tasks = []
        if tick.AUTH_EXPIRED_LINE not in sections:
            sections.append(tick.AUTH_EXPIRED_LINE)
    except Exception as error:
        tasks = []
        sections.append(f"ALERT: tasks failed: {error}")
    if tasks:
        sections.append(f"## tasks due in the next {DAYS} days\n" + "\n".join(tasks))
    # every tracker, closed ones too, so that a dropped one is not proposed again
    trackers = tracker.load()
    if trackers:
        sections.append("## trackers\n" + json.dumps(trackers, ensure_ascii=False))
    if not sections:
        return 0
    preferences = tick.notify_preferences()
    if preferences:
        sections.append("## notify preferences\n" + preferences.strip())
    print(f"Today: {datetime.datetime.now(tick.SGT).date().isoformat()}\n\n" + "\n\n".join(sections))
    return 0


if __name__ == "__main__":
    sys.exit(main())
