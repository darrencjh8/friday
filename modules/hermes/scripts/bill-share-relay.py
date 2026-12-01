#!/usr/bin/env python3
"""Relay a monthly "Monthly Bill Summary - <Month YYYY>" email into a Telegram group.

Deterministic, no LLM. Runs as the Hermes no_agent cron job `bill-share-relay`:
  * finds the bill email in the owner's Sent mail (read-only Gmail token),
  * checks it strictly: sender, sole recipient, exact subject, greeting, month,
    and line items adding up to the grand total,
  * prints ONE fixed-format message per bill month. The job delivers stdout
    verbatim to the group, and the month is recorded so it is never sent twice;
    the next run confirms the delivery from the job's record and resends the month
    if delivery failed.

Any failed check exits non-zero with empty stdout, so nothing reaches the group;
the failure notice goes to the job's failure_deliver (the owner's DM). The script
refuses to run unless the job delivers to a group and routes failures elsewhere.

Personal values live only in $HERMES_HOME/bill-share-relay/config.json, never in
this repository:
  {"sender": "...", "recipient": "...", "greeting": "Hi <name>,", "mention": "@<username>"}
`mention` may be empty. State: $HERMES_HOME/bill-share-relay/state.json.

Usage: bill-share-relay.py [--dry-run]
  --dry-run  print what would be sent for the newest bill email; record nothing.
"""
import base64
import html.parser
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from decimal import Decimal

JOB_NAME = "bill-share-relay"
MONTHS = ("January February March April May June July August September "
          "October November December").split()
SUBJECT_RE = re.compile(r"^Monthly Bill Summary - (%s) (\d{4})$" % "|".join(MONTHS))
MONEY_RE = re.compile(r"^\$(\d{1,6}\.\d{2})$")
SGT = timezone(timedelta(hours=8))
EXIT_FAIL, EXIT_AUTH = 1, 3


class Fail(Exception):
    """A check failed: nothing goes to the group."""


def _paths():
    home = os.environ.get("HERMES_HOME", "/opt/data")
    data = os.path.join(home, "bill-share-relay")
    return {"data": data, "config": os.path.join(data, "config.json"),
            "state": os.path.join(data, "state.json"), "jobs": os.path.join(home, "cron", "jobs.json")}


def _load(path, default):
    try:
        with open(path) as f:
            return json.load(f)
    except FileNotFoundError:
        return default


def load_config():
    cfg = _load(_paths()["config"], None)
    if not isinstance(cfg, dict):
        raise Fail("config.json is missing or not an object")
    for key in ("sender", "recipient", "greeting"):
        if not isinstance(cfg.get(key), str) or not cfg[key].strip():
            raise Fail("config.json needs a non-empty %r" % key)
    if not re.fullmatch(r"(@[A-Za-z0-9_]{5,32})?", cfg.get("mention") or ""):
        raise Fail("config.json 'mention' must be empty or a Telegram @username")
    return cfg


def _header(payload, name):
    for item in payload.get("headers", []):
        if item.get("name", "").lower() == name.lower():
            return item.get("value", "").strip()
    return ""


def _decode(data):
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode("utf-8", "replace")


class _Table(html.parser.HTMLParser):
    """Collects each <tr> as a list of (cell text, colspan)."""

    def __init__(self):
        super().__init__()
        self.rows, self._row, self._cell, self._span = [], None, None, 1

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self._row = []
        elif tag in ("td", "th") and self._row is not None:
            self._cell, self._span = [], int(dict(attrs).get("colspan") or 1)

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self._cell is not None:
            self._row.append((" ".join("".join(self._cell).split()), self._span))
            self._cell = None
        elif tag == "tr" and self._row is not None:
            self.rows.append(self._row)
            self._row = None

    def handle_data(self, data):
        if self._cell is not None:
            self._cell.append(data)


def _money(text):
    m = MONEY_RE.match(text)
    if not m:
        raise Fail("unexpected amount %r" % text)
    return Decimal(m.group(1))


def _html_body(payload):
    parts = []

    def walk(part):
        data = part.get("body", {}).get("data")
        if data and part.get("mimeType") == "text/html":
            parts.append(_decode(data))
        for child in part.get("parts", []):
            walk(child)

    walk(payload)
    if len(parts) != 1:
        raise Fail("expected one HTML part, found %d" % len(parts))
    return parts[0]


def parse_bill(msg, cfg):
    """Validate one Gmail message (format=full) and return the bill, or raise Fail."""
    payload = msg.get("payload", {})
    if "SENT" not in msg.get("labelIds", []):
        raise Fail("not a sent message")
    if not re.fullmatch(r"(.*<)?%s>?" % re.escape(cfg["sender"]), _header(payload, "From"), re.I):
        raise Fail("unexpected sender")
    if _header(payload, "To").lower() != cfg["recipient"].lower() or _header(payload, "Cc") or _header(payload, "Bcc"):
        raise Fail("unexpected recipients")
    m = SUBJECT_RE.match(_header(payload, "Subject"))
    if not m:
        raise Fail("unexpected subject %r" % _header(payload, "Subject"))
    month_name, year = m.group(1), int(m.group(2))
    month = MONTHS.index(month_name) + 1

    body = _html_body(payload)
    if cfg["greeting"] not in body:
        raise Fail("greeting is not the configured one")
    if "All bills for <strong>%s %d</strong> are processed." % (month_name, year) not in body:
        raise Fail("body month does not match subject")
    sent = datetime.fromtimestamp(int(msg["internalDate"]) / 1000, SGT)
    if (sent.year, sent.month) != (year, month):
        raise Fail("bill month %s %d does not match send date %s" % (month_name, year, sent.date()))

    table = _Table()
    table.feed(body)
    items, subtotals, total = [], [], None
    for row in table.rows:
        cells = [c for c, _ in row]
        if len(row) == 1 and row[0][1] == 2:
            continue  # section heading
        if cells == ["Vendor", "Your Share"]:
            continue
        if len(cells) != 2:
            raise Fail("unexpected table row %r" % cells)
        label, amount = cells
        if label == "GRAND TOTAL:":
            if total is not None:
                raise Fail("two grand totals")
            total = _money(amount)
        elif label.endswith("Subtotal:"):
            subtotals.append(_money(amount))
        else:
            if not label or len(label) > 40:
                raise Fail("unexpected vendor %r" % label)
            items.append((label, _money(amount)))

    if total is None or not items:
        raise Fail("no grand total or no line items")
    # The generator rounds each share separately: allow up to 1 cent of drift per line item.
    if abs(sum(a for _, a in items) - total) > Decimal("0.01") * len(items):
        raise Fail("line items %s do not add up to grand total %s" % (sum(a for _, a in items), total))
    if subtotals and sum(subtotals) != total:
        raise Fail("subtotals do not add up to grand total")
    if not Decimal("1") <= total <= Decimal("5000"):
        raise Fail("grand total %s outside the expected range" % total)
    return {"key": "%04d-%02d" % (year, month), "label": "%s %d" % (month_name, year),
            "items": items, "total": total, "msg_id": msg["id"]}


def render(bill, cfg):
    lines = [cfg["mention"]] if cfg.get("mention") else []
    lines += ["🧾 Monthly Bill Summary – %s" % bill["label"], ""]
    lines += ["%s: $%s" % (name, amount) for name, amount in bill["items"]]
    lines += ["", "Total payable: $%s" % bill["total"]]
    return "\n".join(lines)


def fetch_messages(cfg):
    """The last 14 days of matching Sent mail, oldest first (format=full)."""
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import gmail  # read-only Gmail helper in the same directory

    query = 'in:sent from:%s to:%s subject:"Monthly Bill Summary" -subject:Fwd newer_than:14d' % (
        cfg["sender"], cfg["recipient"])
    ids = [m["id"] for m in gmail.get(gmail.API_BASE + "/messages", {"q": query, "maxResults": 20}).get("messages", [])]
    msgs = [gmail.get(gmail.API_BASE + "/messages/" + i, {"format": "full"}) for i in ids]
    return sorted(msgs, key=lambda m: int(m["internalDate"]))


def _save_state(state):
    path = _paths()["state"]
    with open(path + ".tmp", "w") as f:
        json.dump(state, f, indent=2, sort_keys=True)
    os.replace(path + ".tmp", path)


def own_job():
    """This job's scheduler record: checks routing and holds the previous run's delivery result."""
    mine = [j for j in _load(_paths()["jobs"], {}).get("jobs", []) if j.get("name") == JOB_NAME]
    if len(mine) != 1:
        raise Fail("expected one cron job named %s, found %d" % (JOB_NAME, len(mine)))
    deliver = str(mine[0].get("deliver") or "")
    failure = str(mine[0].get("failure_deliver") or "")
    if not deliver.startswith("telegram:-") or not failure or failure.startswith("telegram:-"):
        raise Fail("job must deliver to the group and send failures elsewhere")
    return mine[0]


def settle_pending(state, job):
    """Confirm or roll back the month printed by the previous run, from its delivery result."""
    for key, rec in list(state["sent"].items()):
        if rec.get("status") != "pending":
            continue
        status, error = job.get("last_status"), job.get("last_delivery_error")
        if status == "ok" and not error:
            rec["status"] = "delivered"
            _save_state(state)
        elif status in ("delivery_queued", "running", None):
            raise Fail("delivery of the %s message is unconfirmed (status %s); will check again" % (key, status))
        else:
            del state["sent"][key]
            _save_state(state)
            raise Fail("delivery of the %s message failed (%s: %s); it will be resent on the next run"
                       % (key, status, error))


def main(argv, fetch=fetch_messages):
    cfg = load_config()
    msgs = fetch(cfg)
    if "--dry-run" in argv:
        if msgs:
            bill = parse_bill(msgs[-1], cfg)
            print("DRY RUN (nothing sent). Would send for %s from message %s:\n\n%s"
                  % (bill["key"], bill["msg_id"], render(bill, cfg)))
        return 0

    os.makedirs(_paths()["data"], exist_ok=True)
    state = _load(_paths()["state"], {"sent": {}, "alerted": []})
    settle_pending(state, own_job())

    for msg in msgs:
        bill = parse_bill(msg, cfg)  # any failed check stops the whole run
        done = state["sent"].get(bill["key"])
        if done:
            if done["msg_id"] != bill["msg_id"] and bill["msg_id"] not in state["alerted"]:
                state["alerted"].append(bill["msg_id"])
                _save_state(state)
                raise Fail("a second %s bill email arrived (total $%s; the group already has $%s). "
                           "Not sent; post a correction yourself if needed."
                           % (bill["label"], bill["total"], done["total"]))
            continue
        state["sent"][bill["key"]] = {"msg_id": bill["msg_id"], "total": str(bill["total"]), "status": "pending",
                                      "printed_at": datetime.now(SGT).isoformat(timespec="seconds")}
        _save_state(state)
        # stdout is the ONLY thing the scheduler delivers to the group: exactly one bill per run.
        sys.stdout.write(render(bill, cfg))
        return 0
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except Fail as exc:
        print("Bill relay stopped, nothing sent to the group: %s" % exc, file=sys.stderr)
        sys.exit(EXIT_FAIL)
    except Exception as exc:  # gmail.AuthExpired and anything unexpected: fail closed, no stdout
        name = type(exc).__name__
        hint = " Run `google login` again." if name == "AuthExpired" else ""
        print("Bill relay stopped, nothing sent to the group: %s.%s" % (name, hint), file=sys.stderr)
        sys.exit(EXIT_AUTH if name == "AuthExpired" else EXIT_FAIL)
