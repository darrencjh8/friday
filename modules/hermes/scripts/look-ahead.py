#!/usr/bin/env python3
"""Pre-run context for the look-ahead cron job: the next 90 days and the open trackers.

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

DAYS = 90  # the most `gcal events` reads

_spec = importlib.util.spec_from_file_location("proactive_tick", os.path.join(SCRIPTS, "proactive-tick.py"))
tick = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tick)


def main():
    sections = []
    try:
        gcal = tick.google("gcal")
        events = [e for e in gcal.list_events(DAYS) if e.get("status") != "cancelled"] if gcal else []
        if not gcal:
            sections.append("ALERT: calendar is not connected")
    except Exception as error:  # reported, never hidden: trackers still get their check
        events = []
        sections.append(tick.AUTH_EXPIRED_LINE if tick._is_google_auth_expired(error)
                        else f"ALERT: calendar failed: {error}")
    if events:
        sections.append(f"## calendar, next {DAYS} days\n" + "\n".join(
            f"{tick.event_line(e)} [{e.get('start')} to {e.get('end')}]" for e in events))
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
