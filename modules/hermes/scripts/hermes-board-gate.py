#!/usr/bin/env python3
"""Pre-run gate for the hermes-board-listener cron job.

Lists open issues labelled agent:hermes on friday-os and prints one line for
the oldest that still needs a reply, so each run finishes one issue. The cron
injects stdout into the job prompt; empty stdout skips the agent run entirely,
so a quiet tick costs no tokens.

An issue needs a reply unless its newest comment is a "Hermes reply:" from
friday-hermes-agent. A comment starting with INCOMPLETE_PREFIX is an unfinished
attempt: the issue is offered again until MAX_INCOMPLETE stand in a row.

Prints nothing when nothing needs a reply. Exits non-zero when gh fails, so
the cron reports it. The issue title is cut to one line, without slashes, so
it cannot carry a command of its own.
"""

import json
import re
import subprocess
import sys

REPO = "darrencjh8/friday-os"
LABEL = "agent:hermes"
HERMES = "friday-hermes-agent"
REPLY_PREFIX = "Hermes reply:"
INCOMPLETE_PREFIX = "Hermes incomplete:"
MAX_INCOMPLETE = 3


def gh(run, *args):
    result = run(["gh", *args], capture_output=True, text=True, timeout=60)
    if result.returncode != 0:
        raise RuntimeError(f"gh {args[0]} {args[1]} failed: {result.stderr.strip()[:300]}")
    return result.stdout


def open_issues(run):
    out = gh(run, "issue", "list", "--repo", REPO, "--label", LABEL, "--state", "open",
             "--json", "number,title", "--limit", "20")
    return [i for i in json.loads(out or "[]") if isinstance(i.get("number"), int)]


def needs_reply(run, number):
    out = gh(run, "issue", "view", str(number), "--repo", REPO, "--json", "comments")
    comments = json.loads(out or "{}").get("comments") or []
    incomplete = 0
    for comment in reversed(comments):
        body = str(comment.get("body") or "")
        if (comment.get("author") or {}).get("login") != HERMES:
            return True
        if body.startswith(REPLY_PREFIX):
            return incomplete > 0
        if not body.startswith(INCOMPLETE_PREFIX):
            return True
        incomplete += 1
        if incomplete >= MAX_INCOMPLETE:
            return False
    return True


def gate_line(number, title):
    title = re.sub(r"[/\s]+", " ", str(title or "")).strip()[:120] or "(no title)"
    return f"friday-os#{number}: {title}"


def main(run=subprocess.run):
    # ponytail: oldest first, so an issue whose runs die without a comment holds
    # up the rest; rotate if that ever happens.
    for issue in sorted(open_issues(run), key=lambda i: i["number"]):
        if needs_reply(run, issue["number"]):
            print(gate_line(issue["number"], issue.get("title", "")))
            return


if __name__ == "__main__":
    try:
        main()
    except Exception as error:  # the cron reports a failed run
        print(f"hermes-board-gate: {error}", file=sys.stderr)
        sys.exit(1)
