#!/usr/bin/env python3
"""Monthly no_agent cron: delete completed tasks in every task list, one by one.

Kept: a completed wiki reminder whose marker date is today or later (or does
not parse), because wiki-reminder-tasks.py dedups on that marker and would
create the reminder again; and a completed task that a kept task names as
its parent. Nothing open is touched.

The server has no "clear", and Google may want the user to approve
each deletion. A script must not give that approval, so the run then stops and
prints one line asking the user to clear the lists himself. Otherwise it prints
nothing. Any other error exits non-zero, which the scheduler reports.
"""
import datetime
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import google_mcp  # noqa: E402  (same directory)

MARKER_PREFIX = "wiki-reminder-marker:"


def _live_reminder(task, today):
    """A marker dated today or later, or one whose date does not parse."""
    for line in task["notes"].splitlines():
        line = line.strip()
        if line.startswith(MARKER_PREFIX):
            # Date is after the last colon: keys may contain colons.
            try:
                if datetime.date.fromisoformat(line.rpartition(":")[2][:10]) < today:
                    continue
            except ValueError:
                pass
            return True
    return False


def deletable(tasks, today):
    kept = [t for t in tasks if t["status"] != "completed" or _live_reminder(t, today)]
    # Google Tasks nests one level, so a kept task's parent is the only ancestor.
    parents = {t["parent"] for t in kept}
    return [t["id"] for t in tasks if t not in kept and t["id"] not in parents]


def main(today=None):
    # Same clock as wiki-reminder-tasks.py, which also uses date.today() in this container.
    today = today or datetime.date.today()
    ids = [task_id for item in google_mcp.task_lists()
           for task_id in deletable(google_mcp.tasks(item["id"], completed=True), today)]
    for done, task_id in enumerate(ids):
        try:
            # Only the full endpoint offers delete_task.
            google_mcp.call("tasks", "delete_task", {"taskId": task_id}, endpoint="v1")
        except google_mcp.NeedsApproval:
            print("%d completed Google Tasks are ready to be deleted, but Google wants your approval for each one. "
                  "To clear them, open each list's menu in Google Tasks and choose \"Delete all completed tasks\"."
                  % (len(ids) - done))
            return


if __name__ == "__main__":
    main()
