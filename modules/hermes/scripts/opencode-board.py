#!/usr/bin/env python3
"""Relay the agent board's opencode issues to laptop opencode sessions.

Muse (agent:friday) hands production-data or coding follow-ups to opencode
(the laptop `opencode serve`, driven here the same way the opencode-host skill
drives it) through issues in the private darrencjh8/friday-os repo. This
no_agent cron (every 10 minutes) is the pipe:

- Each open issue labelled agent:opencode + status:ready, opened by a board
  agent or the owner, starts an opencode session. The session prompt is the
  issue title + body plus a small production bundle (see below). The issue
  moves to status:in-progress and the session id is recorded in
  /opt/data/opencode-board/sessions.json.
- When the session is done, its text is posted on the issue as
  "Opencode reply: ..." (the "REPLY:" marker is dropped, the evidence above it
  is kept) and the issue is closed as status:done. An open-by-design issue
  only gets the comment.
- An in-progress issue with no live mapping and new follow-up activity — the
  withheld-reply rephrase notice, or a marker-free AGENTS comment after the
  last handled comment — is re-picked in the same run, with those comments in
  the session prompt (capped). Per-issue tracking lives under the reserved
  "_followup" state key; at most 2 automatic re-pickups per withholding cycle,
  then a stop comment until a human comments. The 6h orphan reaper stays as
  the backstop, anchored on the tracking timestamp when present so a nudge
  comment never pushes recovery out.

Production values travel only in the opencode session prompt (the owner's
laptop, over authenticated tailnet-local HTTP) and in the local bundle audit
file. Issue comments carry pointers (which sources, row counts) and gated
replies, never raw values: BOARD.md bans personal details in issues. A reply
that trips the personal-information patterns (persona-pii-gate.py pattern set
plus a money-amount guard for the board's no-amounts rule) is withheld from
the issue — the comment names only the matched labels, never the text — and
the issue stays in progress while one Dots line asks for a rephrase.

The bundle is opt-in per issue through a `prod-data:` trailer naming sources
from {"router", "cron", "actual-balances"} (default: router + cron, which hold
no financial data). Unknown names are ignored. actual-balances reuses
wiki-source-snapshot.py's fetch (accounts + window counts only; no
transaction notes) and is skipped when the budget env is unset.

This script never decides anything: it copies text both ways and sets labels.
Prints nothing on a quiet run. Any gh, opencode or fetch failure exits
non-zero, so the cron reports it; a mapping is saved only after its session
started, and a reply is posted before its issue is closed.
ponytail: if the run dies between posting a reply and closing its issue, the
next run posts that reply again. Rare enough to accept; dedupe on the comment
text if it ever happens.
"""

import datetime
import hashlib
import hmac
import importlib.util
import json
import os
import re
import subprocess
import sys
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

REPO = "darrencjh8/friday-os"
LABEL = "agent:opencode"
AGENTS = {"darrencjh8", "app/friday-museai", "app/friday-claude",
          "app/friday-hermes-agent", "app/friday-opencode",
          "app/github-actions"}
MARKER = "<!-- agent:opencode -->"
STATE_PATH = os.environ.get("OPENCODE_BOARD_STATE",
                            "/opt/data/opencode-board/sessions.json")
BUNDLE_DIR = os.environ.get("OPENCODE_BOARD_BUNDLES",
                           "/opt/data/opencode-board/bundles")
BUNDLE_MAX = 6000
REPOS = ("friday-os", "friday", "codex-router", "hermes-dots")
SOURCES = ("router", "cron", "actual-balances")
REPO_TRAILER = re.compile(r"(?im)^repo:\s*([A-Za-z0-9_./-]+)\s*$")
DATA_TRAILER = re.compile(r"(?im)^prod-data:\s*([A-Za-z0-9_,\s-]+)\s*$")
REPLY = re.compile(r"^\s*REPLY\s*:", re.IGNORECASE | re.MULTILINE)
BLOCKED_RE = re.compile(r"(?im)^BLOCKED\s*:", re.MULTILINE)
PR_URL_RE = re.compile(r"github\.com/([^/\s]+)/([^/\s]+)/pull/(\d+)", re.IGNORECASE)
APPROVAL_RE = re.compile(r"(?im)^Opencode approved at ([0-9a-f]{40})\s*$")
REVIEW_STATES = ("APPROVED", "CHANGES_REQUESTED")

# A session with no reply this long is stuck, not slow: opencode sessions
# answer in minutes. Override per cron with OPENCODE_BOARD_STUCK_MINUTES.
DEFAULT_STUCK_AFTER_MINUTES = 90

# An in-progress issue with no live session untouched this long is orphaned
# and re-readied. The 6h default bounds retries to roughly four per day per
# issue. Override per cron with OPENCODE_BOARD_ORPHAN_HOURS.
DEFAULT_ORPHAN_AFTER_HOURS = 6

# Follow-up re-pickup limits: at most this many automatic re-pickups per
# withholding cycle, and the follow-up section of the prompt is the last few
# comments up to a character cap (per comment and in total).
MAX_REPICKUPS = 2
FOLLOWUP_MAX_COMMENTS = 5
FOLLOWUP_PER_COMMENT_MAX = 1200
FOLLOWUP_MAX_CHARS = 6000
WITHHELD_PREFIX = "Opencode reply withheld"


def _stuck_after_minutes():
    try:
        return max(1, int(os.environ.get("OPENCODE_BOARD_STUCK_MINUTES", "")))
    except (TypeError, ValueError):
        return DEFAULT_STUCK_AFTER_MINUTES


def _orphan_after_hours():
    try:
        return max(1, int(os.environ.get("OPENCODE_BOARD_ORPHAN_HOURS", "")))
    except (TypeError, ValueError):
        return DEFAULT_ORPHAN_AFTER_HOURS

# Webhook the bridge alerts through when a session sticks: the Hermes notify
# route (same shape as expense-tracker's notify_user). Cron scrubs secrets
# from the script env, so the HMAC secret falls back to the profile .env.

# Subprocess env for gh calls. None means ambient auth; a minted bot token
# means the bridge posts as the opencode bot App. Set once in main().
_GH_ENV = None


def mint_bot_token():
    """Mint the opencode bot installation token, or None when unconfigured.

    Runs the sibling opencode-bot-token.sh. Exit 3 means no configuration was
    found anywhere (ambient gh auth applies); any other non-zero exit means
    configured-but-broken or a mint failure, which raises so the cron reports
    it instead of silently posting under the wrong identity.
    """
    script = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                          "opencode-bot-token.sh")
    try:
        result = subprocess.run([script], capture_output=True, text=True, timeout=60)
    except OSError as error:
        raise RuntimeError(f"opencode-bot-token.sh not runnable: {error}")
    if result.returncode == 3:
        return None
    if result.returncode != 0:
        raise RuntimeError(
            f"opencode-bot-token.sh failed (rc={result.returncode}): "
            f"{result.stderr.strip()[:200]}")
    token = result.stdout.strip()
    if not token:
        raise RuntimeError("opencode-bot-token.sh printed no token")
    return token
MONEY = re.compile(r"(?i)(?:S\$|\$|SGD|MYR|\bRM)\s?[0-9]")
FOOTER = ("\n\n---\nYou are answering a Friday agent-board task. You are unattended: "
          "nobody will see or answer an interactive prompt in this session, so never "
          "use one and never wait for user input. Answer what you can from the "
          "repository, and state the rest as explicit assumptions. For dev-loop "
          "plan approval, use `plan-approve --author-comment` when policy allows "
          "it, or start the run with `init --autonomous`; if approval still cannot "
          "be recorded, end with a BLOCKED: line naming the plan hash and the "
          "tracked issue. Production "
          "context is attached as JSON under 'prod-data' (already sanitized; "
          "do not paste secrets or credentials anywhere). Before any work, "
          "read the shared llm-wiki at "
          "/home/darren/workspace/claude/hermes-wiki — start at index.md, "
          "then the pages your task touches — and build on what it records; "
          "cite the pages you used. When the task changes code that CI covers, "
          "load the dev-loop skill and follow it (simple fixes use board "
          "self-review instead). When finished, reply with completed work "
          "only — never with just a plan — ending "
          "with a line starting \"REPLY:\" followed by the short result "
          "summary for the board. If you are blocked with no way forward, end "
          "with a line starting \"BLOCKED:\" followed by what you need instead "
          "— a BLOCKED reply keeps the issue open and alerts the owner. "
          "Keep personal details out of the REPLY "
          "lines: no names, amounts, account numbers or addresses.\n"
          "<!-- agent:opencode -->")


def _load_module(name, filename):
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), filename)
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def pattern_hits(text):
    gate = _load_module("persona_pii_gate", "persona-pii-gate.py")
    hits = list(gate.pattern_hits(text))
    if MONEY.search(text):
        hits.append("money amount")
    return hits


class Sessions:
    """The few opencode-server calls the bridge makes, via opencode_host."""

    def __init__(self):
        self.host = _load_module("opencode_host", "opencode_host.py")

    def _call(self, *args):
        try:
            return self.host.call(*args)
        except SystemExit as error:
            raise RuntimeError(f"opencode-host: {error}")

    def start(self, repo, task):
        session = self._call("POST", "/session",
                             {"title": task.splitlines()[0][:80] if task else "board task",
                              "model": self.host.MODEL,
                              "location": {"directory": self.host.directory(repo)}})
        self._call("POST", f"/session/{session['id']}/prompt", {"text": task})
        return session["id"]

    def read(self, session_id):
        return self.host.latest(self._call("GET", f"/session/{session_id}/message"))


def gh(run, *args):
    result = run(["gh", *args], capture_output=True, text=True, timeout=60,
                 env=_GH_ENV)
    if result.returncode != 0:
        raise RuntimeError(f"gh {args[0]} {args[1]} failed: {result.stderr.strip()[:300]}")
    return result.stdout


def open_issues(run):
    out = gh(run, "issue", "list", "--repo", REPO, "--label", LABEL, "--state", "open",
             "--json", "number,title,body,labels,author,updatedAt", "--limit", "50")
    issues = []
    for issue in json.loads(out.strip() or "[]"):
        if isinstance(issue.get("number"), int):
            issue["labels"] = {label.get("name") for label in issue.get("labels") or []}
            issues.append(issue)
    return issues


def issue_comments(run, number):
    """Issue comments via the REST API, oldest first, authors normalised.

    REST bot logins are ``<slug>[bot]``; canonicalise to the AGENTS GraphQL
    form ``app/<slug>`` so membership checks compare like with like.
    ponytail: one page of 100 (oldest first); paginate and take the tail if
    a board issue ever passes 100 comments.
    """
    out = gh(run, "api", f"repos/{REPO}/issues/{number}/comments?per_page=100")
    try:
        data = json.loads(out.strip() or "[]")
    except ValueError:
        return []
    rows = []
    for row in data if isinstance(data, list) else []:
        if not isinstance(row, dict):
            continue
        login = str(((row.get("user") or {}).get("login") or ""))
        if login.endswith("[bot]"):
            login = "app/" + login[:-len("[bot]")]
        cid = row.get("id")
        rows.append({"id": cid if isinstance(cid, int) else None,
                     "body": str(row.get("body") or ""), "author": login})
    return rows


def followup_comments(comments, seen):
    """Comments after the last handled id that count as follow-up work.

    A withheld notice qualifies only with its prefix, the bridge marker and
    an author exactly in AGENTS — the format is public in this code, so a
    prefix alone is forgeable. A marker-free AGENTS comment qualifies as a
    human follow-up. Everything else (bridge chatter, strangers, other
    bots) never does. ``seen=None`` (no tracking yet) takes the whole
    fetched history, so issues stranded before tracking existed still play.
    """
    picked = []
    for row in comments:
        cid = row.get("id")
        if isinstance(seen, int) and isinstance(cid, int) and cid <= seen:
            continue
        body = str(row.get("body") or "")
        author = row.get("author") or ""
        if body.startswith(WITHHELD_PREFIX) and MARKER in body and author in AGENTS:
            picked.append(row)
        elif author in AGENTS and MARKER not in body:
            picked.append(row)
    return picked


def load_state():
    """(state, readable): absent or valid dict reads readable; anything else
    (unreadable, corrupt, non-dict JSON) reads unreadable, so the reaper sits
    that run out instead of mistaking lost mappings for no live sessions."""
    try:
        with open(STATE_PATH, encoding="utf-8") as handle:
            data = json.load(handle)
    except FileNotFoundError:
        return {}, True
    except (OSError, ValueError):
        return {}, False
    if not isinstance(data, dict):
        return {}, False
    return {str(k): v for k, v in data.items()}, True


def save_state(state):
    os.makedirs(os.path.dirname(STATE_PATH), exist_ok=True)
    tmp = STATE_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(state, handle, indent=2)
    os.replace(tmp, STATE_PATH)


FOLLOWUP_KEY = "_followup"


def _tracking_get(state, number):
    tracked = state.get(FOLLOWUP_KEY) if isinstance(state, dict) else None
    entry = tracked.get(str(number)) if isinstance(tracked, dict) else None
    return entry if isinstance(entry, dict) else None


def _tracking_set(state, number):
    tracked = state.setdefault(FOLLOWUP_KEY, {})
    if not isinstance(tracked, dict):
        tracked = state[FOLLOWUP_KEY] = {}
    entry = tracked.get(str(number))
    if not isinstance(entry, dict):
        entry = tracked[str(number)] = {}
    return entry


def _tracking_drop(state, number):
    tracked = state.get(FOLLOWUP_KEY) if isinstance(state, dict) else None
    if isinstance(tracked, dict):
        tracked.pop(str(number), None)
        if not tracked:
            del state[FOLLOWUP_KEY]


def pick_repo(body):
    match = REPO_TRAILER.search(str(body or ""))
    repo = match.group(1).strip() if match else "friday-os"
    return repo if repo in REPOS else "friday-os"


def pick_sources(body):
    match = DATA_TRAILER.search(str(body or ""))
    if not match:
        return ["router", "cron"]
    wanted = {part.strip() for part in match.group(1).split(",")}
    return [name for name in SOURCES if name in wanted] or ["router", "cron"]


def fetch_router():
    try:
        with urllib.request.urlopen("http://codex-router:4100/health/liveliness",
                                    timeout=10) as response:
            ok = response.status == 200
        return {"router": "ok" if ok else f"down: http {response.status}"}
    except Exception as error:
        return {"router": f"down: {str(error)[:120]}"}


def fetch_cron():
    try:
        with open("/opt/data/cron/jobs.json", encoding="utf-8") as handle:
            jobs = (json.load(handle) or {}).get("jobs", [])
    except (OSError, ValueError) as error:
        return {"cron": f"unavailable: {error}"}
    return {"cron": [{key: job.get(key) for key in
                      ("name", "enabled", "schedule_display", "last_status",
                       "last_delivery_error")} for job in jobs if isinstance(job, dict)]}


def fetch_actual_balances():
    budget = os.environ.get("ACTUAL_PRIMARY_BUDGET_FILE", "")
    if not budget:
        return {"actual-balances": "skipped: ACTUAL_PRIMARY_BUDGET_FILE is unset"}
    try:
        snapshot = _load_module("wiki_source_snapshot", "wiki-source-snapshot.py")
        data, meta = snapshot.actual(budget)
        return {"actual-balances": {"accounts": data.get("accounts", []),
                                    "transactions_in_window": meta.get("transactions"),
                                    "window": meta.get("window")}}
    except Exception as error:
        return {"actual-balances": f"unavailable: {str(error)[:160]}"}


FETCHERS = {"router": fetch_router, "cron": fetch_cron,
            "actual-balances": fetch_actual_balances}


def build_bundle(names, fetch=None):
    bundle = {}
    for name in names:
        if name in SOURCES:
            bundle.update((fetch or FETCHERS[name])())
    if len(json.dumps(bundle, ensure_ascii=False)) <= BUNDLE_MAX:
        return bundle
    # Over the cap: never slice raw JSON (a cut mid-token raises
    # JSONDecodeError and kills the whole run). Trim per source instead:
    # cap lists, keep scalars, and note what was cut.
    trimmed = {}
    for key, value in bundle.items():
        if isinstance(value, list) and len(value) > 5:
            trimmed[key] = value[:5] + [f"... trimmed to 5 of {len(value)}"]
        else:
            trimmed[key] = value
    if len(json.dumps(trimmed, ensure_ascii=False)) <= BUNDLE_MAX:
        return trimmed
    return {"bundle": "withheld: over size cap"}


def session_task(issue, bundle, followups=()):
    title = re.sub(r"\s+", " ", str(issue.get("title") or "")).strip()[:200]
    body = str(issue.get("body") or "").strip()
    task = f"friday-os#{issue['number']}: {title}\n\n{body}"
    task += f"\n\nprod-data: {json.dumps(bundle, ensure_ascii=False)}"
    if followups:
        lines = []
        for row in list(followups)[-FOLLOWUP_MAX_COMMENTS:]:
            author = re.sub(r"\s+", " ", str(row.get("author") or "unknown")).strip()
            text = str(row.get("body") or "").strip()[:FOLLOWUP_PER_COMMENT_MAX]
            lines.append(f"- {author}: {text}")
        section = "\n".join(lines)[:FOLLOWUP_MAX_CHARS]
        task += f"\n\nFollow-up since the last session:\n{section}"
    if linked_pr(body):
        task += ("\n\nThis is a code-review task: verify the diff against the PR goal, "
                 "report findings with file, line and trigger, and finish with findings. "
                 "Add exactly one line `Opencode approved at <head-SHA>` only when the "
                 "review is clean AND you did not implement the work under review. "
                 "Never approve when the current head already has a submitted review.")
    return task + FOOTER


def linked_pr(body):
    """(owner, repo, number) when the issue links a GitHub PR, else None."""
    match = PR_URL_RE.search(str(body or ""))
    return match.groups() if match else None


def pr_head_and_reviews(run, owner, repo, number):
    out = gh(run, "api", f"repos/{owner}/{repo}/pulls/{number}", "--jq", ".head.sha")
    # gh --jq prints string results raw (unquoted), null as "null".
    head = out.strip().strip('"')
    head = head if head and head != "null" else None
    out = gh(run, "api", f"repos/{owner}/{repo}/pulls/{number}/reviews", "--jq",
             "[.[] | {state, commit_id}]")
    reviews = json.loads(out.strip() or "[]")
    return head, reviews if isinstance(reviews, list) else []


def already_reviewed(head, reviews):
    """Submitted reviews (approve or request-changes) on this exact head.

    A stale review on an older commit does not count: the board rule needs a
    fresh verdict per head commit. Only real GitHub reviews are checked;
    board-comment approvals from a parallel handoff are Muse's call.
    """
    return [r for r in reviews if isinstance(r, dict)
            and r.get("state") in REVIEW_STATES and r.get("commit_id") == head]


def _profile_env_value(key):
    if os.environ.get(key):
        return os.environ[key]
    # Last match wins (shell convention for duplicate assignments), matching
    # opencode-bot-token.sh which reads the same file with tail -1.
    found = None
    try:
        home = os.environ.get("HERMES_HOME", "/opt/data")
        with open(os.path.join(home, ".env"), encoding="utf-8") as handle:
            for line in handle:
                stripped = line.strip()
                if stripped.startswith("export "):
                    stripped = stripped[len("export "):].lstrip()
                if stripped.startswith(key + "="):
                    value = stripped[len(key) + 1:].strip()
                    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\'\"":
                        value = value[1:-1]
                    found = value
    except OSError:
        pass
    return found or ""


def webhook_notify(text):
    """Report to Hermes through the webhook notify route (no new secrets).

    Same shape as expense-tracker's notify_user: POST {message} with an
    HMAC-SHA256 over the raw body. Never fatal: the stdout Dots line is the
    fallback delivery, so a webhook failure only leaves a stderr note.
    """
    url = os.environ.get("NOTIFY_URL", "http://127.0.0.1:8644/webhooks/notify")
    body = json.dumps({"message": text}).encode()
    headers = {"Content-Type": "application/json"}
    secret = _profile_env_value("HERMES_WEBHOOK_SECRET")
    if secret:
        # V1 stays alongside for older receivers; the gateway verifies V2
        # (timestamp.body) and rejects body-only HMAC as replayable.
        headers["X-Webhook-Signature"] = hmac.new(
            secret.encode(), body, hashlib.sha256).hexdigest()
        timestamp = headers["X-Webhook-Timestamp"] = str(
            int(datetime.datetime.now(datetime.timezone.utc).timestamp()))
        headers["X-Webhook-Signature-V2"] = hmac.new(
            secret.encode(), timestamp.encode() + b"." + body, hashlib.sha256).hexdigest()
    try:
        request = urllib.request.Request(url, data=body, headers=headers)
        with urllib.request.urlopen(request, timeout=30) as response:
            if response.status != 200:
                raise RuntimeError(f"webhook answered {response.status}")
    except Exception as error:
        print(f"opencode-board: webhook notify failed: {error}", file=sys.stderr)


def entry_of(value, now):
    """Normalize a sessions.json mapping value to the dict form.

    Plain session ids are the pre-watch format: adopt them with a fresh
    start time (never alert on upgrade) rather than guessing an age.
    """
    if isinstance(value, dict) and "session" in value:
        entry = dict(value)
        entry.setdefault("started", now)
        entry.setdefault("alerted", False)
    else:
        entry = {"session": value, "started": now, "alerted": False}
    try:
        entry["started"] = datetime.datetime.fromisoformat(entry["started"]).isoformat()
    except (ValueError, TypeError, AttributeError):
        entry["started"] = now
    return entry


def entry_age_minutes(entry, now):
    try:
        started = datetime.datetime.fromisoformat(entry.get("started", ""))
        if started.tzinfo is None:
            started = started.replace(tzinfo=datetime.timezone.utc)
        base = datetime.datetime.fromisoformat(now)
        if base.tzinfo is None:
            base = base.replace(tzinfo=datetime.timezone.utc)
        return (base - started).total_seconds() / 60
    except (ValueError, TypeError):
        return None


def _parse_instant(value):
    text = str(value or "").strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.datetime.fromisoformat(text)
    except ValueError:
        return None
    return parsed.replace(tzinfo=datetime.timezone.utc) if parsed.tzinfo is None else parsed


# Standing states the reaper must never auto-ready: blocked work awaits a
# human decision, and open-by-design issues stay open by design.
ORPHAN_SKIP_LABELS = {"blocked", "needs-darren", "status:in-review", "open-by-design"}


def orphan_numbers(issues, state, now, min_age_hours, handled=frozenset()):
    """Numbers of orphaned in-progress issues to flip back to ready.

    Orphan = board issue still in-progress, no session mapping, not handled
    earlier this run (the in-memory snapshot predates this run's deliveries),
    AGENTS-authored, none of the standing labels, and untouched for at least
    min_age_hours. The age anchors on the tracking "last" delivery time when
    the bridge recorded one, so a nudge comment (which moves updatedAt)
    never pushes recovery out; issues with no tracking fall back to
    updatedAt. Stopped (budget-exhausted) tracking is never reaped.
    Unparseable anchor never reaps.
    """
    found = set()
    for issue in issues:
        number = issue.get("number")
        labels = issue.get("labels") or set()
        if not isinstance(number, int) or "status:in-progress" not in labels:
            continue
        if str(number) in state or number in handled:
            continue
        if labels & ORPHAN_SKIP_LABELS:
            continue
        if (issue.get("author") or {}).get("login") not in AGENTS:
            continue
        track = _tracking_get(state, number) or {}
        if track.get("stopped"):
            continue
        updated = _parse_instant(track.get("last")) if track.get("last") \
            else _parse_instant(issue.get("updatedAt"))
        if updated is None or (now - updated).total_seconds() < min_age_hours * 3600:
            continue
        found.add(number)
    return found


def relabel(run, number, add=(), remove=()):
    args = ["issue", "edit", str(number), "--repo", REPO]
    for name in add:
        args += ["--add-label", name]
    for name in remove:
        args += ["--remove-label", name]
    gh(run, *args)


def parse_reply(text):
    text = str(text or "").strip()
    matches = list(REPLY.finditer(text))
    if not matches:
        return text
    # Opencode puts the evidence above the marker and the short summary after
    # it. Keeping only the summary dropped the evidence the board then asked
    # for again on the next reopen, so relay both and drop just the marker.
    head = text[:matches[-1].start()].rstrip()
    tail = text[matches[-1].end():].strip()
    return f"{head}\n\n{tail}".strip() if head else tail


def deliver_reply(run, issue, reply):
    number = issue["number"]
    match = APPROVAL_RE.search(reply or "")
    approval = match.group(1) if (match and linked_pr(str(issue.get("body")))) else None
    if match and not approval:
        # An approval nobody can count: strip it so no merger mistakes it
        # for a verdict, and say why.
        reply = APPROVAL_RE.sub("", reply).strip()
        dropped = " (approval line dropped: the issue links no PR)"
    else:
        dropped = ""
    if approval:
        reply = APPROVAL_RE.sub("", reply).strip()
    hits = pattern_hits(reply)
    if hits:
        gh(run, "issue", "comment", str(number), "--repo", REPO, "--body",
           f"Opencode reply withheld (personal-information gate: {', '.join(hits)}). "
           f"Rephrase without personal details and end with a REPLY: line.{dropped}\n{MARKER}")
        return f"Opencode reply on friday-os#{number} needs a rephrase ({', '.join(hits)})"
    if not (reply or "").strip():
        # A finished session with nothing to say is not a done deal: keep
        # the issue open exactly as it is (no done, no close) and let the
        # next deliberate re-ready start fresh. Closing here is what fuelled
        # the #151 close-reopen loop on empty relays.
        gh(run, "issue", "comment", str(number), "--repo", REPO, "--body",
           f"Opencode reply: empty — the session finished with no REPLY: line and no text.{dropped}\n\n_Relayed from the laptop opencode server by Hermes's opencode-board bridge._\n{MARKER}")
        return f"Opencode reply on friday-os#{number} was empty; needs a fresh attempt"
    text = reply or "(The opencode session finished without a REPLY: line.)"
    if BLOCKED_RE.search(reply or ""):
        # A blocked session stays open: the owner (or the next handoff) must
        # act. Mirror gemini-board: needs-darren plus in-review, one Dots
        # line, never a close.
        text = BLOCKED_RE.sub("", reply).strip() or "(blocked, no reason given)"
        gh(run, "issue", "comment", str(number), "--repo", REPO, "--body",
           f"Opencode blocked: {text}{dropped}\n\n_Relayed from the laptop opencode server by Hermes's opencode-board bridge._\n{MARKER}")
        relabel(run, number, add=["needs-darren", "status:in-review"],
                remove=[name for name in ("status:in-progress", "status:ready")
                        if name in issue["labels"]])
        first = text.splitlines()[0][:150] if text else "see the issue"
        return f"Opencode is blocked on friday-os#{number}: {first}"
    if approval:
        text += f"\n\nOpencode approved at {approval}"
    gh(run, "issue", "comment", str(number), "--repo", REPO, "--body",
       f"Opencode reply: {text}{dropped}\n\n_Relayed from the laptop opencode server by Hermes's opencode-board bridge._\n{MARKER}")
    if "open-by-design" in issue["labels"]:
        return None
    relabel(run, number, add=["status:done"],
            remove=[name for name in ("status:in-progress", "status:ready") if name in issue["labels"]])
    gh(run, "issue", "close", str(number), "--repo", REPO)
    return None


def save_bundle(number, bundle):
    try:
        os.makedirs(BUNDLE_DIR, exist_ok=True)
        with open(os.path.join(BUNDLE_DIR, f"{number}.json"), "w", encoding="utf-8") as handle:
            json.dump(bundle, handle, indent=2, ensure_ascii=False)
    except OSError:
        pass


def main(run=subprocess.run, sessions=None, state=None, fetch=None, mint=mint_bot_token,
         notify=webhook_notify):
    global _GH_ENV
    sessions = sessions or Sessions()
    token = mint()
    _GH_ENV = {**os.environ, "GH_TOKEN": token} if token else None
    persist = state is None
    if persist:
        state, state_readable = load_state()
    else:
        state_readable = True
    now = datetime.datetime.now(datetime.timezone.utc).isoformat()
    migrated = False
    for number in list(state):
        if not str(number).isdigit():
            continue  # reserved keys (e.g. "_followup") are not session entries
        entry = entry_of(state[number], now)
        if entry != state[number]:
            state[number] = entry
            migrated = True
    if persist and migrated:
        save_state(state)
    issues = {issue["number"]: issue for issue in open_issues(run)}
    lines = []

    # Replies first, so an issue answered and reopened in one run is not re-sent.
    # A ready issue with a mapping is stale (sends finish by moving off
    # ready): drop the mapping without reposting and let the sends loop
    # start a fresh session with the current body in this same run.
    # A mapping whose issue is no longer open leaked (closed elsewhere):
    # sweep it and its follow-up tracking without reposting. Skipped when
    # state was unreadable, and when the open list hit its limit of 50 and
    # may merely have truncated the issue off the page.
    handled = set()
    for number, entry in sorted(((k, v) for k, v in state.items() if str(k).isdigit()),
                                key=lambda kv: int(kv[0])):
        if int(number) not in issues:
            if state_readable and len(issues) < 50:
                del state[number]
                _tracking_drop(state, int(number))
                if persist:
                    save_state(state)
            continue
        if number.isdigit() and int(number) in issues:
            if "status:ready" in issues[int(number)]["labels"]:
                del state[number]
                handled.add(int(number))
                if persist:
                    save_state(state)
                continue
            reply, done = sessions.read(entry["session"])
            if done:
                line = deliver_reply(run, issues[int(number)], parse_reply(reply))
                del state[number]
                handled.add(int(number))
                # Follow-up bookkeeping before the save below, so it is never
                # lost when the run ends right after this delivery.
                if line and "needs a rephrase" in line:
                    track = _tracking_set(state, int(number))
                    current = track.get("withholds")
                    track["withholds"] = (current if isinstance(current, int) else 0) + 1
                    track["last"] = now
                    track.setdefault("seen", None)
                elif line is None:
                    _tracking_drop(state, int(number))
                else:
                    track = _tracking_get(state, int(number))
                    if track is not None:
                        track["last"] = now
                if persist:
                    save_state(state)
                if line:
                    lines.append(line)
            else:
                # Not done: watch for a stuck session. One alert per session
                # (metadata only, never values), then stay quiet — the next
                # deliberate re-ready starts fresh.
                age = entry_age_minutes(entry, now)
                if (age is not None and age > _stuck_after_minutes()
                        and not entry.get("alerted")):
                    text = (f"Opencode session stuck on friday-os#{number}: "
                            f"session {entry['session']} started "
                            f"{int(age)} min ago with no reply.")
                    notify(text)
                    lines.append(text)
                    entry["alerted"] = True
                    state[number] = entry
                    if persist:
                        save_state(state)

    # Tracking-only follow-up state has no mapping to visit above (withheld
    # delivery deleted it), so sweep closed issues' tracking here too, under
    # the same guards as the mapping sweep.
    if state_readable and len(issues) < 50:
        tracked = state.get(FOLLOWUP_KEY)
        if isinstance(tracked, dict):
            swept = False
            for key in list(tracked):
                if str(key).isdigit() and int(key) not in issues:
                    _tracking_drop(state, int(key))
                    swept = True
            if swept and persist:
                save_state(state)

    # Re-pick follow-ups first: an in-progress issue with no live mapping and
    # new follow-up activity (withheld notice, or a marker-free AGENTS
    # comment since the last handled comment) goes straight back to the
    # pickup loop below with those comments in its prompt, instead of
    # waiting out the orphan timer. Budget: at most MAX_REPICKUPS automatic
    # re-pickups per withholding cycle; past that, one stop comment and no
    # auto-start (orphan reaper included) until a human comment resets it.
    # Skipped when state was unreadable: an unknown mapping must never read
    # as "no live session" here either.
    pending = {}
    if state_readable:
        for number, issue in sorted(issues.items()):
            if number in handled or str(number) in state:
                continue
            labels = issue["labels"]
            if "status:in-progress" not in labels or labels & ORPHAN_SKIP_LABELS:
                continue
            if (issue.get("author") or {}).get("login") not in AGENTS:
                continue
            track = _tracking_get(state, number) or {}
            seen = track.get("seen") if isinstance(track.get("seen"), int) else None
            picked = followup_comments(issue_comments(run, number), seen)
            if not picked:
                continue
            human = any(not str(row.get("body") or "").startswith(WITHHELD_PREFIX)
                        for row in picked)
            withholds = track.get("withholds") if isinstance(track.get("withholds"), int) else 0
            ids = [row["id"] for row in picked if isinstance(row.get("id"), int)]
            max_seen = max(ids) if ids else seen
            if withholds > MAX_REPICKUPS and not human:
                if not track.get("stopped"):
                    track = _tracking_set(state, number)
                    track["stopped"] = True
                    track["seen"] = max_seen
                    gh(run, "issue", "comment", str(number), "--repo", REPO, "--body",
                       "Opencode bridge: automatic retries stopped after repeated withheld "
                       "replies. This needs the owner or Muse to edit the issue body, "
                       f"then a human comment here re-arms it.\n{MARKER}")
                    lines.append(f"Opencode stopped auto-retrying friday-os#{number} "
                                 "after repeated withheld replies")
                    if persist:
                        save_state(state)
                handled.add(number)
                continue
            if track.get("stopped") and not human:
                continue
            pending[number] = {
                "comments": picked,
                "seen": max_seen,
                "reset": bool(human and (track.get("stopped") or withholds > MAX_REPICKUPS)),
            }
            handled.add(number)
            labels.discard("status:in-progress")
            labels.add("status:ready")

    # Reap orphans: in-progress issues no live session owns (their session
    # ended without a mapping, or delivery cleared one on an older run).
    # Skipped when the state file was unreadable (lost mappings must not read
    # as no live sessions) and for anything handled above this run, whose
    # in-memory snapshot predates its delivery.
    if state_readable:
        for number in sorted(orphan_numbers(issues.values(), state,
                                             datetime.datetime.now(datetime.timezone.utc),
                                             _orphan_after_hours(), handled)):
            relabel(run, number, add=["status:ready"], remove=["status:in-progress"])
            gh(run, "issue", "comment", str(number), "--repo", REPO, "--body",
               f"Opencode bridge: recovered orphaned in-progress issue (no live session) "
               f"back to ready.\n{MARKER}")
            issues[number]["labels"].discard("status:in-progress")
            issues[number]["labels"].add("status:ready")

    for number, issue in sorted(issues.items()):
        if "status:ready" not in issue["labels"]:
            continue
        if (issue.get("author") or {}).get("login") not in AGENTS:
            continue
        if str(number) not in state:
            pr = linked_pr(issue.get("body"))
            if pr:
                # Review handoff: first reviewer wins. A submitted review on
                # this exact head means another agent got there first, so no
                # session starts and no model tokens are spent.
                head, reviews = pr_head_and_reviews(run, *pr)
                if already_reviewed(head, reviews):
                    gh(run, "issue", "comment", str(number), "--repo", REPO, "--body",
                       f"Opencode stood down (PR already has a submitted review on {head}).\n{MARKER}")
                    relabel(run, number, add=["status:done"],
                            remove=[name for name in ("status:in-progress", "status:ready")
                                    if name in issue["labels"]])
                    gh(run, "issue", "close", str(number), "--repo", REPO)
                    continue
            bundle = build_bundle(pick_sources(issue.get("body")), fetch=fetch)
            save_bundle(number, bundle)
            state[str(number)] = {
                "session": sessions.start(
                    pick_repo(issue.get("body")),
                    session_task(issue, bundle,
                                 followups=pending.get(number, {}).get("comments", ()))),
                "started": now,
                "alerted": False,
            }
            # The session really started: now advance the follow-up cursor.
            # A re-pickup that a human comment reset starts a fresh cycle; a
            # deliberate manual ready start does the same when tracking exists.
            if number in pending:
                track = _tracking_set(state, number)
                track["seen"] = pending[number]["seen"]
                track["last"] = now
                if pending[number]["reset"]:
                    track["withholds"] = 0
                    track["stopped"] = False
            else:
                track = _tracking_get(state, number)
                if track is not None:
                    track["withholds"] = 0
                    track["stopped"] = False
                    track["last"] = now
            if persist:
                save_state(state)
            gh(run, "issue", "comment", str(number), "--repo", REPO, "--body",
               f"Opencode picked this up (session started on the laptop opencode server).\n{MARKER}")
        relabel(run, number, add=["status:in-progress"], remove=["status:ready"])

    for line in lines:
        print(line)


if __name__ == "__main__":
    try:
        main()
    except Exception as error:  # the cron reports a failed run
        print(f"opencode-board: {error}", file=sys.stderr)
        sys.exit(1)
