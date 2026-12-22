#!/usr/bin/env python3
"""Relay the agent board's Gemini issues through Google Tasks.

Tasks in Gemini cannot reach GitHub: a custom GitHub app never finishes
Google's account linking. It can read and edit Google Tasks, so this
no_agent cron (every 10 minutes) is the pipe between the board (issues in the
private darrencjh8/friday-os repo, see BOARD.md there) and the "Gemini"
task list:

- Each open issue labelled agent:gemini + status:ready, opened by a board agent
  or the owner, becomes a task titled "#<n> <title>" with the issue body in its
  notes. The issue moves to status:in-progress.
- When Gemini completes a task, the text after its last "REPLY:" line is posted
  on the issue as "Gemini reply: ..." and the issue is closed as status:done.
  "BLOCKED:" instead sets needs-darren + status:in-review and prints one line
  for Dots, so the owner hears about it. On an open-by-design issue (the
  monthly clean-up log) the reply is only posted. The task is then retitled
  "Done: #<n> ...", so it is not read again: Google lets no script delete a task
  without the user's approval.
- Gemini may also add a task itself titled "#<n> ..." to report on an issue,
  but only an open agent:gemini issue is ever written to, so a task cannot
  steer the bridge at any other issue.

This script never decides anything: it copies text both ways and sets labels.
Prints nothing on a quiet run. Any gh or Tasks API failure exits non-zero, so
the cron reports it; a task is retitled only after its reply is on the issue.
ponytail: if the run dies between posting a reply and retitling its task, the
next run posts that reply again. Rare enough to accept; dedupe on the comment
text if it ever happens.
"""

import json
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

REPO = "darrencjh8/friday-os"
LABEL = "agent:gemini"
TASK_LIST = os.environ.get("GEMINI_BOARD_LIST", "Gemini")
AGENTS = {"darrencjh8", "app/friday-museai", "app/friday-claude",
          "app/friday-hermes-agent", "app/github-actions"}
NOTES_MAX = 7000  # Google Tasks caps notes at 8192 characters.
MARKER = "<!-- agent:gemini -->"
TITLE_NUMBER = re.compile(r"^\s*#(\d+)\b")
REPLY = re.compile(r"^\s*(REPLY|BLOCKED)\s*:", re.IGNORECASE | re.MULTILINE)
FOOTER = ("\n\n---\nWhen done, write your answer on a new line starting \"REPLY:\" "
          "below this one (or \"BLOCKED:\" if only the owner can decide), then mark "
          "this task complete. Full issue: https://github.com/%s/issues/%d")


class Tasks:
    """The few task calls the bridge makes, through google_mcp.py."""

    def __init__(self, list_name=TASK_LIST):
        import google_mcp
        self.g = google_mcp
        self.list_id = google_mcp.list_id(list_name)
        if not self.list_id:
            raise RuntimeError(f"Google Tasks list not found: {list_name}")

    def all(self):
        return self.g.tasks(self.list_id, completed=True)

    def add(self, title, notes):
        self.g.add_task(self.list_id, title, notes)

    def finish(self, task):
        self.g.call("tasks", "update_task", {"taskId": task["id"], "title": "Done: " + task["title"].strip()})


def gh(run, *args):
    result = run(["gh", *args], capture_output=True, text=True, timeout=60)
    if result.returncode != 0:
        raise RuntimeError(f"gh {args[0]} {args[1]} failed: {result.stderr.strip()[:300]}")
    return result.stdout


def open_issues(run):
    out = gh(run, "issue", "list", "--repo", REPO, "--label", LABEL, "--state", "open",
             "--json", "number,title,body,labels,author", "--limit", "50")
    issues = []
    for issue in json.loads(out or "[]"):
        if isinstance(issue.get("number"), int):
            issue["labels"] = {label.get("name") for label in issue.get("labels") or []}
            issues.append(issue)
    return issues


def issue_number(task):
    match = TITLE_NUMBER.match(str(task.get("title") or ""))
    return int(match.group(1)) if match else None


def task_notes(issue):
    body = str(issue.get("body") or "").strip()
    if len(body) > NOTES_MAX:
        body = body[:NOTES_MAX].rstrip() + "\n(cut here; read the rest on GitHub)"
    return body + FOOTER % (REPO, issue["number"])


def parse_reply(notes):
    """(kind, text): the text after the last REPLY:/BLOCKED: line."""
    matches = list(REPLY.finditer(str(notes or "")))
    if not matches:
        return "REPLY", ""
    last = matches[-1]
    return last.group(1).upper(), notes[last.end():].strip()


def relabel(run, number, add=(), remove=()):
    args = ["issue", "edit", str(number), "--repo", REPO]
    for name in add:
        args += ["--add-label", name]
    for name in remove:
        args += ["--remove-label", name]
    gh(run, *args)


def deliver_reply(run, issue, task):
    number = issue["number"]
    kind, text = parse_reply(task.get("notes"))
    text = text or "(Gemini marked the task done without writing a reply.)"
    gh(run, "issue", "comment", str(number), "--repo", REPO, "--body",
       f"Gemini reply: {text}\n\n_Relayed from Google Tasks by Hermes's gemini-board bridge._\n{MARKER}")
    if "open-by-design" in issue["labels"]:
        return None
    if kind == "BLOCKED":
        relabel(run, number, add=["needs-darren", "status:in-review"],
                remove=[name for name in ("status:in-progress", "status:ready") if name in issue["labels"]])
        first = text.splitlines()[0][:150] if text else "see the issue"
        return f"Gemini needs you on friday-os#{number}: {first}"
    relabel(run, number, add=["status:done"],
            remove=[name for name in ("status:in-progress", "status:ready") if name in issue["labels"]])
    gh(run, "issue", "close", str(number), "--repo", REPO)
    return None


def main(run=subprocess.run, tasks=None):
    tasks = tasks or Tasks()
    issues = {issue["number"]: issue for issue in open_issues(run)}
    existing = tasks.all()
    mirrored = set()
    lines = []

    # Replies first, so an issue answered and reopened in one run is not re-sent.
    for task in existing:
        number = issue_number(task)
        if number is None:
            continue
        mirrored.add(number)
        if task.get("status") != "completed" or number not in issues:
            continue
        line = deliver_reply(run, issues[number], task)
        tasks.finish(task)
        if line:
            lines.append(line)

    for number, issue in sorted(issues.items()):
        if "status:ready" not in issue["labels"]:
            continue
        if (issue.get("author") or {}).get("login") not in AGENTS:
            continue
        if number not in mirrored:
            title = re.sub(r"\s+", " ", str(issue.get("title") or "")).strip()[:200]
            tasks.add(f"#{number} {title}", task_notes(issue))
            gh(run, "issue", "comment", str(number), "--repo", REPO, "--body",
               f"Gemini picked this up (copied to Google Tasks by Hermes's gemini-board bridge).\n{MARKER}")
        relabel(run, number, add=["status:in-progress"], remove=["status:ready"])

    for line in lines:
        print(line)


if __name__ == "__main__":
    try:
        main()
    except Exception as error:  # the cron reports a failed run
        print(f"gemini-board: {error}", file=sys.stderr)
        sys.exit(1)
