#!/usr/bin/env python3
"""Pre-run gate for the hermes-board-listener cron job.

Lists open issues labelled agent:hermes on friday-persona and prints one line
per issue that still needs a reply. The cron injects stdout into the job
prompt; empty stdout skips the agent run entirely, so a quiet tick costs no
tokens.

An issue needs a reply unless its newest comment is a "Hermes reply:" from
friday-hermes-agent. The agent re-reads live state and keeps its own skip
rule as a guard, so this gate is an optimisation, not the authority.

Prints nothing when nothing needs a reply. Exits non-zero when gh fails, so
the cron reports it. The issue title is cut to one line, without slashes, so
it cannot carry a command of its own.
"""

import json
import re
import subprocess
import sys

REPO = "darrencjh8/friday-persona"
LABEL = "agent:hermes"
HERMES = "friday-hermes-agent"
REPLY_PREFIX = "Hermes reply:"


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
    if not comments:
        return True
    newest = comments[-1]
    author = (newest.get("author") or {}).get("login")
    body = str(newest.get("body") or "")
    return not (author == HERMES and body.startswith(REPLY_PREFIX))


def gate_line(number, title):
    title = re.sub(r"[/\s]+", " ", str(title or "")).strip()[:120] or "(no title)"
    return f"friday-persona#{number}: {title}"


def main(run=subprocess.run):
    lines = []
    for issue in open_issues(run):
        if needs_reply(run, issue["number"]):
            lines.append(gate_line(issue["number"], issue.get("title", "")))
    # Print only after every gh call succeeded: a mid-tick failure must
    # leave stdout empty so the run fails closed instead of running the
    # agent on a partial list.
    for line in lines:
        print(line)


if __name__ == "__main__":
    try:
        main()
    except Exception as error:  # the cron reports a failed run
        print(f"hermes-board-gate: {error}", file=sys.stderr)
        sys.exit(1)
