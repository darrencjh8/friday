#!/usr/bin/env python3
"""tracker: what Friday is keeping an eye on for the user (trips, renewals, deadlines).

One JSON file holds the trackers and their dated steps. It is written only here, under a
lock, by the look-ahead cron job, by Friday in chat, and by the Dots app (through its
gateway plugin). The app draws it; proactive-tick raises steps from it.

  tracker list [--all]                  open trackers as JSON (--all adds done and dropped)
  tracker put < tracker.json            add a tracker, or merge into the one with the same id
  tracker status <id> active|done|dropped
  tracker step <id> <step> open|done|dropped [--evidence TEXT]
  tracker told <id> <step>              he was just told about this step

`put` always adds a tracker as `proposed` (only the user's yes makes it active), keeps
steps it does not mention, and never reopens anything he closed.
"""
import argparse
import datetime
import fcntl
import json
import os
import re
import sys

PATH = os.path.join(os.environ.get("HERMES_HOME", "/opt/data"), "tracking", "trackers.json")
SGT = datetime.timezone(datetime.timedelta(hours=8))
STATUSES = ("active", "done", "dropped")
STEP_STATUSES = ("open", "done", "dropped")
TELL_AGAIN_DAYS = 3
MAX_STEPS = 20
MAX_INPUT = 65536
TEXT = {"title": 120, "kind": 40, "summary": 400}
STEP_TEXT = {"title": 120, "detail": 400, "evidence": 300}


def today():
    return datetime.datetime.now(SGT).date()


def load(path=None):
    try:
        with open(path or PATH, encoding="utf-8") as handle:
            return json.load(handle)["trackers"]
    except FileNotFoundError:
        return []  # a corrupt file raises instead: treating it as empty would wipe it


def _slug(value, what):
    if not isinstance(value, str) or not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,59}", value):
        raise ValueError(f"{what} must be a short kebab-case id")
    return value


def _fields(source, limits, dates):
    out = {}
    for key, limit in limits.items():
        if source.get(key) is not None:
            out[key] = " ".join(str(source[key]).split())[:limit]
    for key in dates:
        if source.get(key):
            out[key] = datetime.date.fromisoformat(str(source[key])).isoformat()
    if source.get("url"):
        if not re.fullmatch(r"https://[^\s<>\"]{1,500}", str(source["url"])):
            raise ValueError("url must be an https link")
        out["url"] = str(source["url"])
    return out


def put(trackers, data):
    if not isinstance(data, dict):
        raise ValueError("expected one tracker object")
    tracker_id = _slug(data.get("id"), "id")
    fields = _fields(data, TEXT, ("date", "end"))
    tracker = next((t for t in trackers if t["id"] == tracker_id), None)
    if tracker is None:
        if not fields.get("title"):
            raise ValueError("a new tracker needs a title")
        tracker = {"id": tracker_id, "status": "proposed", "steps": []}
        trackers.append(tracker)
    elif tracker["status"] in ("done", "dropped"):
        raise ValueError(f"{tracker_id} is {tracker['status']}; he closed it")
    tracker.update(fields)
    for given in data.get("steps") or []:
        step_id = _slug(given.get("id"), "step id")
        step_fields = _fields(given, STEP_TEXT, ("from", "due"))
        step = next((s for s in tracker["steps"] if s["id"] == step_id), None)
        if step is None:
            if not step_fields.get("title"):
                raise ValueError(f"step {step_id} needs a title")
            step = {"id": step_id, "status": "open"}
            tracker["steps"].append(step)
        elif step["status"] != "open":  # closed: only its dates may still be filled in
            step.update({k: v for k, v in step_fields.items() if k in ("from", "due")})
            continue
        step.update(step_fields)
        if given.get("status") == "done":
            if not step.get("evidence"):
                raise ValueError(f"step {step_id}: done needs evidence")
            step["status"] = "done"
    if len(tracker["steps"]) > MAX_STEPS:
        raise ValueError(f"at most {MAX_STEPS} steps")
    return tracker


def find(items, item_id, what):
    item = next((i for i in items if i["id"] == item_id), None)
    if item is None:
        raise ValueError(f"no {what} {item_id}")
    return item


def due_steps(trackers, day):
    """(tracker, step) for each open step whose start date (else deadline) has come
    and that he was not told about in the last TELL_AGAIN_DAYS days."""
    for tracker in trackers:
        if tracker["status"] not in ("proposed", "active"):
            continue
        for step in tracker["steps"]:
            start = step.get("from") or step.get("due")
            told = step.get("told")
            if step["status"] != "open" or not start or start > day.isoformat():
                continue
            if told and (day - datetime.date.fromisoformat(told)).days < TELL_AGAIN_DAYS:
                continue
            yield tracker, step


def change(edit):
    os.makedirs(os.path.dirname(PATH), exist_ok=True)
    with open(PATH + ".lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        trackers = load()
        result = edit(trackers)
        result["updated"] = today().isoformat()
        with open(PATH + ".tmp", "w", encoding="utf-8") as handle:
            json.dump({"trackers": trackers}, handle, indent=2, ensure_ascii=False)
        os.replace(PATH + ".tmp", PATH)
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(prog="tracker", description="Trips, renewals and deadlines Friday keeps track of.")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list").add_argument("--all", action="store_true")
    sub.add_parser("put", help="reads one tracker as JSON from stdin")
    status = sub.add_parser("status")
    status.add_argument("id")
    status.add_argument("status", choices=STATUSES)
    step = sub.add_parser("step")
    step.add_argument("id")
    step.add_argument("step")
    step.add_argument("status", choices=STEP_STATUSES)
    step.add_argument("--evidence")
    told = sub.add_parser("told")
    told.add_argument("id")
    told.add_argument("step")
    args = parser.parse_args(argv)

    def edit(trackers):
        if args.cmd == "put":
            return put(trackers, json.loads(sys.stdin.read(MAX_INPUT)))
        tracker = find(trackers, args.id, "tracker")
        if args.cmd == "status":
            tracker["status"] = args.status
            return tracker
        item = find(tracker["steps"], args.step, "step")
        if args.cmd == "told":
            item["told"] = today().isoformat()
        else:
            item["status"] = args.status
            if args.evidence:
                item.update(_fields({"evidence": args.evidence}, STEP_TEXT, ()))
        return tracker

    try:
        if args.cmd == "list":
            result = [t for t in load() if args.all or t["status"] in ("proposed", "active")]
        else:
            result = change(edit)
    except (ValueError, KeyError, TypeError, AttributeError, OSError) as error:
        print(f"tracker: {error}", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
