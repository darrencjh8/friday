#!/usr/bin/env python3
"""Pre-run gate for the sgd-myr-monthly cron job.

Cron cannot say "last weekday of the month", so the job is scheduled on the
25th-31st and this gate wakes the agent only when today (Asia/Singapore) is the
month's last Monday-Friday. Prints nothing (the scheduler skips the model)
otherwise. GATE_TODAY=YYYY-MM-DD overrides today for tests.
"""

import datetime
import os
from zoneinfo import ZoneInfo


def last_weekday(year, month):
    first_next = datetime.date(year + month // 12, month % 12 + 1, 1)
    day = first_next - datetime.timedelta(days=1)
    while day.weekday() >= 5:
        day -= datetime.timedelta(days=1)
    return day


def main():
    override = os.environ.get("GATE_TODAY")
    today = (
        datetime.date.fromisoformat(override)
        if override
        else datetime.datetime.now(ZoneInfo("Asia/Singapore")).date()
    )
    if today == last_weekday(today.year, today.month):
        print(f"Today {today.isoformat()} is the last weekday of {today:%B %Y}.")


if __name__ == "__main__":
    main()
