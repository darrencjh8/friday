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

Suggestions are what Friday offers to do herself. They live in suggestions.json beside the
trackers and wait on the app's Suggestions page until he answers:

  tracker suggest < suggestion.json     file one card (refused when full, or offered before)
  tracker suggestions [--all]           waiting cards as JSON (--all adds the answered ones)
  tracker suggestion <id> start|later|dismiss|done|reopen
  tracker suggestions-told              he was just told that new cards are waiting
  tracker suggestions-asked <area>      he was just asked whether to stop ideas in this area

A filed card never changes: Start is his yes to exactly the words he read.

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
AREAS = ("trips", "money", "home", "work", "personal", "other")
CARD_TEXT = {"title": 80, "offer": 300, "why": 160, "source": 80}
MAX_WAITING = 8
MAX_NEW_A_DAY = 2
CARD_DAYS = 14
LATER_DAYS = 7
ASK_AFTER = 3  # dismissals in one area within ASK_DAYS
ASK_DAYS = 30
CARD_ACTIONS = {  # action -> (status it applies to, new status)
    "start": ("waiting", "started"), "later": ("waiting", "later"), "dismiss": ("waiting", "dismissed"),
    "done": ("started", "done"), "reopen": ("started", "waiting")}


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


def suggestions_path():
    return os.path.join(os.path.dirname(PATH), "suggestions.json")


def load_suggestions():
    """{"suggestions": [...], "asked": {area: day}}"""
    try:
        with open(suggestions_path(), encoding="utf-8") as handle:
            data = json.load(handle)
            return {"suggestions": data["suggestions"], "asked": data["asked"]}
    except FileNotFoundError:
        return {"suggestions": [], "asked": {}}


def _since(card, days):
    return (datetime.date.fromisoformat(card["since"]) + datetime.timedelta(days=days)).isoformat()


def settle(cards, day):
    """Bring each card's status up to `day`: a postponed one comes back, an old one expires."""
    for card in cards:
        if card["status"] == "later" and card["until"] <= day.isoformat():
            card.update(status="waiting", since=card.pop("until"))
        if card["status"] in ("waiting", "later"):
            last = card.get("expires") or (_since(card, CARD_DAYS) if card["status"] == "waiting" else None)
            if last and last < day.isoformat():
                card["status"] = "expired"
    return cards


def _same(title):
    return re.sub(r"\W+", " ", title.lower()).strip()


def suggest(cards, data, day):
    if not isinstance(data, dict):
        raise ValueError("expected one suggestion object")
    card_id = _slug(data.get("id"), "id")
    fields = _fields({k: v for k, v in data.items() if k != "url"}, CARD_TEXT, ("expires",))
    for key in ("title", "offer", "why"):
        if not fields.get(key):
            raise ValueError(f"a suggestion needs {key}")
        if len(" ".join(str(data[key]).split())) > CARD_TEXT[key]:  # cut words would be words he agreed to unread
            raise ValueError(f"{key} is longer than {CARD_TEXT[key]} characters")
    if data.get("area") not in AREAS:
        raise ValueError("area must be one of " + ", ".join(AREAS))
    if fields.get("expires", "9") < day.isoformat():
        raise ValueError("expires is in the past")
    before = next((c for c in cards if c["id"] == card_id or _same(c["title"]) == _same(fields["title"])), None)
    if before:
        raise ValueError(f"already suggested as {before['id']} ({before['status']}); do not offer it again")
    if sum(c["status"] in ("waiting", "later") for c in cards) >= MAX_WAITING:
        raise ValueError(f"full: {MAX_WAITING} suggestions already wait for him")
    if sum(c["created"] == day.isoformat() for c in cards) >= MAX_NEW_A_DAY:
        raise ValueError(f"full for today: at most {MAX_NEW_A_DAY} new suggestions a day")
    card = {"id": card_id, "area": data["area"], **fields, "status": "waiting",
            "created": day.isoformat(), "since": day.isoformat()}
    cards.append(card)
    return card


def answer(cards, card_id, action, day):
    card = find(cards, card_id, "suggestion")
    needed, status = CARD_ACTIONS[action]
    if card["status"] != needed:
        raise ValueError(f"{card_id} is {card['status']}, not {needed}")
    card.update(status=status, answered=day.isoformat())
    if action == "later":
        card["until"] = (day + datetime.timedelta(days=LATER_DAYS)).isoformat()
    if action == "reopen":
        card["since"] = day.isoformat()
    return card


def areas_to_ask(store, day):
    """Areas where he dismissed ASK_AFTER cards in ASK_DAYS days, not counting any from before she last asked."""
    start = (day - datetime.timedelta(days=ASK_DAYS)).isoformat()
    return [area for area in AREAS if sum(
        c["area"] == area and c["status"] == "dismissed" and c["answered"] >= start
        and c["answered"] > store["asked"].get(area, "") for c in store["suggestions"]) >= ASK_AFTER]


def suggestions_summary(day):
    """What the cron jobs see: what he was already offered, and the room left for new cards."""
    store = load_suggestions()
    cards = settle(store["suggestions"], day)
    open_cards = sum(c["status"] in ("waiting", "later") for c in cards)
    room = max(0, min(MAX_WAITING - open_cards, MAX_NEW_A_DAY - sum(c["created"] == day.isoformat() for c in cards)))
    lines = [f"room for new cards today: {room}",
             f"waiting, not told yet: {sum(c['status'] == 'waiting' and not c.get('told') for c in cards)}"]
    lines += [f"ask once whether to stop ideas about: {area}" for area in areas_to_ask(store, day)]
    lines += [f"- {c['id']} [{c['area']}] {c['status']}: {c['title']}" for c in cards]
    return "\n".join(lines)


def _store(path, edit):
    """Run edit() under the lock; it returns (what to save, the result)."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        data, result = edit()
        with open(path + ".tmp", "w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=2, ensure_ascii=False)
        os.replace(path + ".tmp", path)
    return result


def change(edit):
    def run():
        trackers = load()
        result = edit(trackers)
        result["updated"] = today().isoformat()
        return {"trackers": trackers}, result
    return _store(PATH, run)


def change_suggestions(edit):
    def run():
        store = load_suggestions()
        settle(store["suggestions"], today())
        return store, edit(store)
    return _store(suggestions_path(), run)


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
    sub.add_parser("suggest", help="reads one suggestion as JSON from stdin")
    sub.add_parser("suggestions").add_argument("--all", action="store_true")
    card = sub.add_parser("suggestion")
    card.add_argument("id")
    card.add_argument("action", choices=CARD_ACTIONS)
    sub.add_parser("suggestions-told")
    sub.add_parser("suggestions-asked").add_argument("area", choices=AREAS)
    args = parser.parse_args(argv)

    def edit_suggestions(store):
        cards = store["suggestions"]
        if args.cmd == "suggest":
            return suggest(cards, json.loads(sys.stdin.read(MAX_INPUT)), today())
        if args.cmd == "suggestion":
            return answer(cards, args.id, args.action, today())
        if args.cmd == "suggestions-asked":
            store["asked"][args.area] = today().isoformat()
            return store["asked"]
        for item in cards:
            if item["status"] == "waiting":
                item["told"] = today().isoformat()
        return {"ok": True}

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
        elif args.cmd == "suggestions":
            cards = settle(load_suggestions()["suggestions"], today())
            result = [c for c in cards if args.all or c["status"] == "waiting"]
        elif args.cmd.startswith("suggest"):
            result = change_suggestions(edit_suggestions)
        else:
            result = change(edit)
    except (ValueError, KeyError, TypeError, AttributeError, OSError) as error:
        print(f"tracker: {error}", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
