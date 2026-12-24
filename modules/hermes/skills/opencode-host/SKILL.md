---
name: opencode-host
description: Use for any OpenCode or OpenCode CLI request, and to hand a coding task to OpenCode on the host (implement, fix, refactor, review code in friday, codex-router or hermes-dots), and to follow up on it.
version: 1.0.0
author: Hermes Agent
license: MIT-0
metadata:
  hermes:
    tags: [opencode, coding, delegation]
    related_skills: [hermes-troubleshooting]
---

# OpenCode on the host

`opencode serve` runs on the machine that runs Hermes (the laptop) as the systemd user service `opencode-serve`. The `opencode-host` CLI drives it over its API; the `opencode` binary is not in this container, so use this instead of `opencode run`.

- Start a task: `opencode-host start <repo> "<task>"`. `<repo>` is a checkout under `/home/darren/workspace` on the host (`friday`, `codex-router`, `hermes-dots`) or an absolute host path. Write the task like a GitHub issue: goal, acceptance criteria, constraints. The task prompt already tells opencode to read the llm-wiki first; say so explicitly for hand-written tasks too. It prints the session id.
- Check on it: `opencode-host read <session-id>` prints `done` or `still working`, then the latest reply. Tasks take minutes; check back rather than polling in a tight loop.
- Follow up: `opencode-host send <session-id> "<message>"`.
- Recent sessions: `opencode-host list`.

The user can watch and steer the same sessions in the OpenCode web UI. OpenCode uses the models behind codex-router.

If it is unreachable, the service may be down on the host: `systemctl --user status opencode-serve` there (the user's laptop), not in this container.

## Wiki write tasks

Hermes accepts a wiki write from a current `agent:hermes` board issue, or from the Hermes API when the request names the owner, Claude or OpenCode as the asker. The owner can also ask for it in the Dots owner chat (see SOUL.md). Never from any other chat, DM, an unidentified API caller, or any other channel, and never self-initiated. The request must provide the source, what was checked live, and when, with the evidence sanitized, or Hermes must check the claim against a live source herself before writing. No proof means no write; she replies saying exactly what proof is missing. After a write, her reply cites the page, the exact lines written, and where it can be checked: repo + commit SHA for the experience wiki; host path + verbatim lines for the llm-wiki.

## Code review tasks (board `agent:opencode` handoffs)

A review handoff links the PR in the issue body. Verify the diff against the PR goal, report findings with file, line and trigger, then finish with a `REPLY:` summary.

- Reply with completed work only, never with just a plan; an empty reply never closes the issue.
- End the summary with exactly one line `Opencode approved at <head-SHA>` only when the review is clean **and** you did not implement the work under review.
- Never approve when the current head already has a submitted review — the bridge stands down in that case, so a second review never starts.
- Review handoffs must link the PR; an approval on an issue with no linked PR is dropped by the bridge.
- Endings: finish with `REPLY:` plus the result summary, or — when blocked with no way forward — `BLOCKED:` plus what you need. A `BLOCKED` reply keeps the issue open and alerts the owner; it never closes.
