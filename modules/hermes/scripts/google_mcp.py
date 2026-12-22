#!/usr/bin/env python3
"""Mail, calendar and tasks for the cron scripts, through the MCP servers Google runs (stdlib only).

The terms at https://workspace.google.com/terms/ai-tools require agent-driven tools
to use those servers from 2027-02-01, so nothing here calls a REST endpoint. The agent has its own connection to the same servers
(`mcp_servers` in config.yaml) with its own login; this module and its token are
only for the scripts.

Scripts run unattended, so they use the `/mcp/v1self` endpoint, which Google
offers to clients that cannot show its approval prompts. An action Google wants
a person to approve raises NeedsApproval. Never answer such a prompt from code:
the approval is the user's to give.

    google_mcp.py login     one consent for the scripts (paste the redirect URL back)
    google_mcp.py status    whether a login is saved
"""
import argparse
import base64
import datetime
import hashlib
import json
import os
import secrets
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from zoneinfo import ZoneInfo

SCOPE_PREFIX = "https://www.googleapis.com/auth/"
# Mail and calendar are read-only here. Login refuses a token granting anything
# else, more or less.
SCOPES = {SCOPE_PREFIX + name for name in (
    "gmail.readonly", "calendar.events.readonly", "calendar.calendarlist.readonly", "tasks")}
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
# Nothing listens here: the browser fails to open it and the user pastes the
# address back, as `hermes mcp login` also works.
REDIRECT_URI = "http://127.0.0.1:8299/callback"
PROTOCOL = "2026-07-28"
NEEDS_ELICITATION = -32021  # MissingRequiredClientCapability
RATE_LIMIT_WAITS = (5, 10, 20, 40)
TIMEZONE = "Asia/Singapore"  # the time zone as region/city
INBOX_QUERY = "in:inbox -category:promotions -category:social -category:forums"
SKIPPED_LABELS = {"CATEGORY_PROMOTIONS", "CATEGORY_SOCIAL", "CATEGORY_FORUMS", "TRASH", "DRAFT"}
# Google leaves birthdays out unless asked.
EVENT_TYPES = ["DEFAULT", "OUT_OF_OFFICE", "FOCUS_TIME", "FROM_GMAIL", "BIRTHDAY"]


class AuthExpired(Exception):  # exception type: no valid login
    def __str__(self):
        return ("Google token expired or revoked, or no login yet. "
                "Run `google_mcp.py login` to reconnect (google-login skill).")


class NeedsApproval(RuntimeError):  # exception type
    """Google wants a person to approve this call, which a script cannot do."""


# --- login and token -------------------------------------------------------

def _token_path():
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return os.path.join(base, "google-mcp", "token.json")


def _save_token(token):
    path = _token_path()
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    # One temp file per process: jobs that refresh at the same moment must not
    # write into each other's file.
    tmp = "%s.%d.tmp" % (path, os.getpid())
    with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as handle:
        json.dump(token, handle)
    os.replace(tmp, path)


def _load_token():
    try:
        with open(_token_path(), encoding="utf-8") as handle:
            return json.load(handle)
    except FileNotFoundError:
        raise AuthExpired() from None


def _token_request(payload):
    request = urllib.request.Request(TOKEN_URL, data=urllib.parse.urlencode(payload).encode())
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        try:
            return json.load(error)
        except ValueError:
            return {"error": "HTTP %s" % error.code}


def _refresh(token):
    out = _token_request({"grant_type": "refresh_token", "refresh_token": token["refresh_token"],
                          "client_id": token["client_id"], "client_secret": token["client_secret"]})
    if out.get("error") == "invalid_grant":
        raise AuthExpired()
    if not out.get("access_token"):
        raise RuntimeError("token refresh failed: %s" % out.get("error"))
    token = {**token, "access_token": out["access_token"], "expiry": time.time() + out.get("expires_in", 3600)}
    _save_token(token)
    return token


def parse_pasted_callback(text, expected_state):
    """The authorization code from the pasted redirect URL. Never logged."""
    query = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(text.strip().strip("\"'")).query))
    if query.get("error"):
        raise SystemExit("login refused by Google: %s" % query["error"])
    if not query.get("code") or not secrets.compare_digest(query.get("state", ""), expected_state):
        raise SystemExit("this is not the redirect URL of this login. Start again.")
    return query["code"]


def login():
    client_id, client_secret = (os.environ.get("GOOGLE_MCP_CLIENT_" + name, "") for name in ("ID", "SECRET"))
    if not client_id or not client_secret:
        raise SystemExit("set these first: GOOGLE_MCP_CLIENT_ID and GOOGLE_MCP_CLIENT_SECRET.")
    state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    print("Open this URL in a browser and allow every box:\n%s?%s\n" % (AUTH_URL, urllib.parse.urlencode({
        "client_id": client_id, "redirect_uri": REDIRECT_URI, "response_type": "code",
        "scope": " ".join(sorted(SCOPES)), "state": state, "code_challenge": challenge,
        "code_challenge_method": "S256", "access_type": "offline", "prompt": "consent"})))
    print("The browser then fails to open a 127.0.0.1 address. That is expected: paste that whole address here.")
    code = parse_pasted_callback(input("Redirect URL: "), state)
    out = _token_request({"grant_type": "authorization_code", "code": code, "redirect_uri": REDIRECT_URI,
                          "client_id": client_id, "client_secret": client_secret, "code_verifier": verifier})
    if not out.get("access_token") or not out.get("refresh_token"):
        raise SystemExit("login failed at the token exchange: %s" % out.get("error", "no refresh token"))
    if set(out.get("scope", "").split()) != SCOPES:
        raise SystemExit("login refused: Google did not grant exactly the access asked for. "
                         "Run it again and tick every box.")
    # The client is kept with the token so that a job can refresh without it in its environment.
    _save_token({"access_token": out["access_token"], "refresh_token": out["refresh_token"],
                 "expiry": time.time() + out.get("expires_in", 3600),
                 "client_id": client_id, "client_secret": client_secret})
    print("Login saved.")


# --- tool calls ------------------------------------------------------------

def _post(url, body, headers):
    """(HTTP status, JSON-RPC reply), from a JSON or an event-stream body."""
    request = urllib.request.Request(url, data=body, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            status, text = response.status, response.read().decode()
    except urllib.error.HTTPError as error:
        status, text = error.code, error.read().decode(errors="replace")
    if text.lstrip().startswith(("event:", "data:", ":", "id:")):
        text = [line[5:] for line in text.splitlines() if line.startswith("data:")][-1]
    try:
        reply = json.loads(text)
    except ValueError:
        reply = {}
    return status, reply if isinstance(reply, dict) else {}


def call(server, tool, args=None, endpoint="v1self"):
    """Run one tool of the gmail, calendar or tasks server and return its result object."""
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
        "name": tool, "arguments": args or {}, "_meta": {
            "io.modelcontextprotocol/protocolVersion": PROTOCOL,
            "io.modelcontextprotocol/clientInfo": {"name": "cron-scripts", "version": "1"},
            "io.modelcontextprotocol/clientCapabilities": {}}}}).encode()
    token = _load_token()
    refreshed = token["expiry"] - 60 <= time.time()
    if refreshed:
        token = _refresh(token)
    waits = iter(RATE_LIMIT_WAITS)
    while True:
        status, reply = _post("https://%smcp.googleapis.com/mcp/%s" % (server, endpoint), body, {
            "Authorization": "Bearer " + token["access_token"], "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream", "MCP-Protocol-Version": PROTOCOL,
            "Mcp-Method": "tools/call", "Mcp-Name": tool})
        if status == 401 and not refreshed:
            token, refreshed = _refresh(token), True
            continue
        wait = next(waits, None) if status == 429 else None
        if wait is None:
            break
        time.sleep(wait)
    result, error = reply.get("result") or {}, reply.get("error") or {}
    text = " ".join(part.get("text", "") for part in result.get("content") or [])
    if error.get("code") == NEEDS_ELICITATION or result.get("resultType") == "input_required":
        raise NeedsApproval("the user must approve %s" % tool)
    if status != 200 or error or result.get("isError"):
        raise RuntimeError("%s %s failed (HTTP %s): %s" % (
            server, tool, status, (error.get("message") or text or "no detail")[:300]))
    if "structuredContent" in result:
        return result["structuredContent"]
    return json.loads(text or "{}")


def _pages(server, tool, args, key):
    items = []
    while True:
        out = call(server, tool, args)
        items += out.get(key) or []
        if not out.get("nextPageToken"):
            return items
        args = {**args, "pageToken": out["nextPageToken"]}


# --- Gmail -----------------------------------------------------------------

def received_ms(message):
    if message.get("internalDate"):
        return int(message["internalDate"])
    return int(datetime.datetime.fromisoformat(message["date"].replace("Z", "+00:00")).timestamp() * 1000)


def search_messages(query):
    """Every message of the threads matching query, without bodies.

    A search returns whole threads, so callers must check each message
    themselves: one that does not match the query can be among them.
    """
    messages = []
    for thread in _pages("gmail", "search_threads", {"query": query, "pageSize": 50}, "threads"):
        found = thread.get("messages") or []
        if thread.get("messageCount", 0) > len(found):  # a search shows at most 5 per thread
            found = call("gmail", "get_thread", {"threadId": thread["id"], "messageFormat": "MINIMAL"})["messages"]
        messages += found
    return messages


def inbox_since(after_ms, limit):
    """Inbox messages newer than after_ms, oldest first; promotions, social and forums skipped."""
    # Search dates are whole days in an unstated zone: start a day early, then compare exactly.
    day = datetime.datetime.fromtimestamp(after_ms / 1000, datetime.timezone.utc) - datetime.timedelta(days=1)
    out = []
    for message in search_messages(INBOX_QUERY + day.strftime(" after:%Y/%m/%d")):
        labels = set(message.get("labelIds") or [])
        if received_ms(message) <= after_ms or "INBOX" not in labels or labels & SKIPPED_LABELS:
            continue
        sender = message.get("sender", "")
        name = next((a.get("displayName") for a in message.get("addressDisplayNames") or []
                     if a.get("emailAddress") == sender), "")
        out.append({"id": message["id"], "received_ms": received_ms(message), "date": message.get("date", ""),
                    "from": "%s <%s>" % (name, sender) if name else sender,
                    "subject": message.get("subject", ""), "snippet": message.get("snippet", "")})
    return sorted(out, key=lambda m: m["received_ms"])[:limit]


# --- Calendar --------------------------------------------------------------

def _when(value):
    """An all-day date, or a start or end time that always carries its UTC offset."""
    if not (value or {}).get("dateTime"):
        return (value or {}).get("date", "")
    moment = datetime.datetime.fromisoformat(value["dateTime"].replace("Z", "+00:00"))
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=ZoneInfo(value.get("timeZone") or TIMEZONE))
    return moment.isoformat()


def calendar_id(title):
    return next((c["id"] for c in _pages("calendar", "list_calendars", {}, "calendars")
                 if c.get("summary") == title), None)


def events(days, calendar=None):
    """One calendar's events (the primary one by default) from now to `days` ahead, in start order."""
    now = datetime.datetime.now(ZoneInfo(TIMEZONE)).replace(tzinfo=None, microsecond=0)
    found = _pages("calendar", "list_events", {
        **({"calendarId": calendar} if calendar else {}),
        "startTime": now.isoformat(), "endTime": (now + datetime.timedelta(days=days)).isoformat(),
        "timeZone": TIMEZONE, "orderBy": "startTime", "pageSize": 250, "eventType": EVENT_TYPES}, "events")
    return [{"id": e.get("id", ""), "status": e.get("status", ""), "summary": e.get("summary", ""),
             "location": e.get("location", ""), "start": _when(e.get("start")), "end": _when(e.get("end")),
             "description": (e.get("description") or "")[:500]} for e in found]


# --- Tasks -----------------------------------------------------------------

def task_lists():
    # ponytail: Google returns at most 100 lists and no page token; fail rather than miss one.
    out = call("tasks", "list_task_lists", {"pageSize": 100})
    if out.get("hasMoreItems"):
        raise RuntimeError("more task lists than one call returns")
    return out.get("taskLists") or []


def list_id(title):
    return next((item["id"] for item in task_lists() if item.get("title") == title), None)


def tasks(task_list_id, completed=False):
    """A list's open tasks, or with completed=True all of them."""
    found = _pages("tasks", "list_tasks", {"pageSize": 100, "filter": {
        "taskListId": task_list_id, "state": "ALL" if completed else "UNCOMPLETED"}}, "tasks")
    return [{"id": t["id"], "title": t.get("title", ""), "notes": t.get("description", ""),
             "due": t.get("scheduledDate") or t.get("deadlineDate") or "",
             "status": "completed" if t.get("completed") else "needsAction",
             "parent": t.get("parentTaskId")} for t in found]


def add_task(task_list_id, title, notes, due=None):
    args = {"taskListId": task_list_id, "title": title, "description": notes}
    if due:
        args.update(scheduledDate=due, timeZone=TIMEZONE)
    return call("tasks", "create_task", args)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Google login for Friday's cron scripts.")
    parser.add_argument("command", choices=("login", "status"))
    if parser.parse_args(argv).command == "login":
        login()
        return 0
    try:
        _load_token()
    except AuthExpired:
        print("not logged in")
        return 1
    task_lists()
    print("logged in")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except AuthExpired as error:
        print(error, file=sys.stderr)
        sys.exit(3)
