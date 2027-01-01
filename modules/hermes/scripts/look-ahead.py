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
import sys

SCRIPTS = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPTS)
import tracker  # noqa: E402

DAYS = 90

_spec = importlib.util.spec_from_file_location("proactive_tick", os.path.join(SCRIPTS, "proactive-tick.py"))
tick = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tick)


def calendar_events():
    """His primary calendar plus the Friday calendar (events Friday added), in start order."""
    google = tick.google_mcp
    events = google.events(DAYS)
    friday = google.calendar_id("Friday")
    if friday:
        events += [dict(e, summary=f"[Friday calendar] {e['summary']}") for e in google.events(DAYS, friday)]
    return sorted((e for e in events if e["status"] != "cancelled"), key=lambda e: e["start"])


def open_tasks(today):
    """Open tasks on every list that are due within DAYS (undated ones belong to the tick)."""
    last = (today + datetime.timedelta(days=DAYS)).isoformat()
    return [f"{tick.task_line(task)} [list: {item.get('title', '')}]"
            for item in tick.google_mcp.task_lists() for task in tick.google_mcp.tasks(item["id"])
            if task["due"] and task["due"] <= last]


def main():
    sections = []
    try:
        events = calendar_events()
    except Exception as error:  # reported, never hidden: trackers still get their check
        events = []
        sections.append(tick.AUTH_EXPIRED_LINE if isinstance(error, tick.google_mcp.AuthExpired)
                        else f"ALERT: calendar failed: {error}")
    if events:
        sections.append(f"## calendar, next {DAYS} days\n" + "\n".join(
            f"{tick.event_line(e)} [{e.get('start')} to {e.get('end')}]" for e in events))
    try:
        tasks = open_tasks(datetime.datetime.now(tick.SGT).date())
    except tick.google_mcp.AuthExpired:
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
    sections.append(tick.suggestions_context(datetime.datetime.now(tick.SGT).date()))
    preferences = tick.notify_preferences()
    if preferences:
        sections.append("## notify preferences\n" + preferences.strip())
    print(f"Today: {datetime.datetime.now(tick.SGT).date().isoformat()}\n\n" + "\n\n".join(sections))
    return 0


if __name__ == "__main__":
    sys.exit(main())
