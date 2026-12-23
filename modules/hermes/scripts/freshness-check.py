#!/usr/bin/env python3
"""Daily check that results are fresh, not only that jobs ran (freshness-check cron job, no agent).

A failed run already alerts once. This catches what stays quiet: a job failing run after
run or still hanging, a result file nobody refreshed, a tracker left open after its last
date, a net worth page built on missing
data, and a wiki fact past its `verify_by: YYYY-MM-DD` date.

Accounts that need a statement or a balance check are different, because only the owner
can fix them: they get a request, repeated weekly until done, and no board issue.

Each other late item gets one open board issue; the owner is told once, when it is opened. An
issue names only the item, never the detail, which can hold private values. Prints
nothing when nothing is new.
"""
import datetime
import json
import os
import re
import sqlite3
import subprocess
import sys
import urllib.request

HOME = os.environ.get("FRESHNESS_HOME", "/opt/data")
WIKI = os.environ.get("WIKI_PATH", "/opt/data/home/wiki")
NETWORTH = os.environ.get("NETWORTH_UPSTREAM", "http://127.0.0.1:8301")
REPO = "darrencjh8/friday-os"
SGT = datetime.timezone(datetime.timedelta(hours=8))
FAILED_RUNS = 2
HUNG_HOURS = 1
TRACKER_GRACE_DAYS = 2
ASK_AGAIN_DAYS = 7
VERIFY_BY = re.compile(r"\bverify_by:\s*(\d{4}-\d{2}-\d{2})")


def jobs_late(now):
    with open(os.path.join(HOME, "cron", "jobs.json"), encoding="utf-8") as handle:
        jobs = json.load(handle)["jobs"]
    names = {job["id"]: job["name"] for job in jobs if job.get("enabled")}
    for job in jobs:
        if job.get("enabled") and (job.get("failure_streak") or 0) >= FAILED_RUNS:
            yield f"job {job['name']}", f"failed {job['failure_streak']} runs in a row"
    db = sqlite3.connect(f"file:{HOME}/cron/executions.db?mode=ro", uri=True)
    try:
        started = db.execute("select job_id, claimed_at from executions where status in ('claimed', 'running')").fetchall()
    finally:
        db.close()
    for job_id, claimed_at in started:
        hours = (now - datetime.datetime.fromisoformat(claimed_at)).total_seconds() / 3600
        if job_id in names and hours > HUNG_HOURS:
            yield f"job {names[job_id]}", f"still running after {hours:.0f} hours"


def reminders_late(now):
    with open(os.path.join(HOME, "reminders", "reminders.json"), encoding="utf-8") as handle:
        run_date = json.load(handle).get("run_date")
    if run_date != now.date().isoformat():
        yield "reminder list", f"last refreshed {run_date}"


def trackers_late(now):
    """The phone app shows these as current until the look-ahead run closes them."""
    path = os.path.join(HOME, "tracking", "trackers.json")
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as handle:
        trackers = json.load(handle)["trackers"]
    cutoff = (now.date() - datetime.timedelta(days=TRACKER_GRACE_DAYS)).isoformat()
    for tracker in trackers:
        dates = [d for part in (tracker, *tracker["steps"]) for d in (part.get("date"), part.get("end"), part.get("due")) if d]
        if tracker["status"] in ("proposed", "active") and dates and max(dates) < cutoff:
            yield "trackers", f"{tracker['title']} ended {max(dates)} but is still open"


def networth_model():
    with urllib.request.urlopen(f"{NETWORTH}/api/networth", timeout=300) as response:
        return json.load(response)


def accounts_to_confirm(now):
    """Accounts the net worth app marks due, when not asked for in the last week."""
    due = {row["key"]: row for row in networth_model().get("rows") or []
           if row.get("kind") != "portfolio" and (row.get("action") or {}).get("due")}
    path = os.path.join(HOME, "freshness-asked.json")
    try:
        with open(path, encoding="utf-8") as handle:
            asked = dict(json.load(handle))
    except (OSError, json.JSONDecodeError):
        asked = {}
    before = (now.date() - datetime.timedelta(days=ASK_AGAIN_DAYS)).isoformat()
    ask = [key for key in due if asked.get(key, "") <= before]
    # an account that is no longer due is forgotten, so its next lapse is asked for at once
    asked = {key: asked[key] for key in due if key in asked} | dict.fromkeys(ask, now.date().isoformat())
    with open(path + ".tmp", "w", encoding="utf-8") as handle:
        json.dump(asked, handle)
    os.replace(path + ".tmp", path)
    return [f"{due[key]['name']} ({due[key].get('currency')}): {due[key]['action'].get('reason')}" for key in ask]


def networth_late(now):
    model = networth_model()
    last = max((day["date"] for day in model.get("history") or []), default="never")
    if last < (now.date() - datetime.timedelta(days=1)).isoformat():
        yield "net worth snapshot", f"last complete day {last}"
    for error in model.get("errors") or []:
        yield "net worth sources", error
    for error in model.get("bill_errors") or []:
        yield "net worth wiki pages", error
    stale = [row["name"] for row in model.get("rows") or []
             if row.get("counted") and row.get("kind") == "portfolio"
             and (row.get("fresh") or {}).get("level") == "stale"]
    if stale:
        yield "net worth prices", "old prices: " + ", ".join(stale)


def wiki_late(now):
    today = now.date().isoformat()
    for folder in ("entities", "concepts", "comparisons"):
        for root, _, files in os.walk(os.path.join(WIKI, folder)):
            for name in sorted(f for f in files if f.endswith(".md")):
                path = os.path.join(root, name)
                with open(path, encoding="utf-8") as handle:
                    expired = [d for d in VERIFY_BY.findall(handle.read()) if d < today]
                if expired:
                    page = os.path.relpath(path, WIKI)
                    yield f"wiki {page}", f"{len(expired)} fact(s) due for a recheck since {min(expired)}"


def find_late(now):
    late = {}
    for check in (jobs_late, reminders_late, trackers_late, networth_late, wiki_late):
        try:
            for item, detail in check(now):
                late.setdefault(item, []).append(detail)
        except Exception as error:  # noqa: BLE001 - a check that cannot run is itself late
            late.setdefault(check.__name__.replace("_late", " check"), []).append(f"could not run: {type(error).__name__}")
    return late


def gh(*args):
    done = subprocess.run(["gh", "issue", *args, "--repo", REPO], capture_output=True, text=True, timeout=60)
    if done.returncode != 0:
        raise RuntimeError(done.stderr.strip()[:200])
    return done.stdout


def main():
    now = datetime.datetime.now(SGT)
    late = find_late(now)
    try:
        accounts = accounts_to_confirm(now)
    except Exception as error:  # noqa: BLE001 - tell the owner rather than stay quiet
        accounts = []
        if "networth check" not in late:  # the same outage is already reported there
            late["account requests"] = [f"could not run: {type(error).__name__}"]
    if accounts:
        print("These accounts need an update. Send me the latest statement, or if the balance is right, open the "
              "account in the net worth app and tap Mark as checked today:\n- " + "\n- ".join(accounts))
    if not late:
        return 0
    try:
        known = [i["title"] for i in json.loads(gh("list", "--state", "open", "--limit", "500", "--json", "title"))]
    except Exception as error:  # noqa: BLE001 - tell the owner rather than stay quiet
        known, late["board"] = None, [f"issues could not be read: {error}"]
    lines = []
    for item, details in late.items():
        title = f"[freshness] {item}"
        # a failing job may already have the "[cron] <job>: ..." issue the log triage opens
        cron = f"[cron] {item.removeprefix('job ')}:"
        if any(t == title or t.startswith(cron) for t in known or ()):
            continue
        note = ""
        if known is not None:
            try:
                gh("create", "--title", title, "--label", "agent:friday", "--label", "status:ready", "--body",
                   f"The daily freshness check found `{item}` out of date. Run `python3 /opt/data/scripts/freshness-check.py "
                   "--print` in the hermes container for the detail. Fix the cause, then close this issue. For a wiki "
                   "page, recheck each fact marked `verify_by` at its source and request the wiki update.")
            except Exception as error:  # noqa: BLE001
                note = f" (no board issue: {error})"
        lines.append(f"- {item}: {'; '.join(details)}{note}")
    if lines:
        print("Out of date:\n" + "\n".join(lines))
    return 0


if __name__ == "__main__":
    if "--print" in sys.argv[1:]:
        print(json.dumps(find_late(datetime.datetime.now(SGT)), indent=2, ensure_ascii=False))
        sys.exit(0)
    sys.exit(main())
