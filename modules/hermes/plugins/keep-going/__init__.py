"""A tool that puts the current job under Hermes' built-in /goal loop.

Only a typed /goal started that loop, so a long job ended whenever the model
chose to stop, with work left that it could do itself. After each turn the loop
asks a judge whether the job is done: if not, it continues; if only the owner
can go on, it waits for a reply. The owner stops it with /goal clear.
"""

from __future__ import annotations

import json

# Turns before the loop pauses by itself; the built-in default is far larger.
_MAX_TURNS = 12
# The loop skips a goal set after the turn's message arrived, because a typed /goal starts its own
# turn. This goal is set inside the turn that works on it, so it is dated before any live turn.
_BACKDATE_SECONDS = 24 * 3600

_SCHEMA = {
    "name": "keep_going",
    "description": (
        "Call this first when the owner asks for a job with several steps (for example several accounts, "
        "documents or records). After each of your turns the job is checked, and you are sent back in until "
        "it is finished or only the owner can go on. Not for a question or a single step. It gives no new "
        "permission: everything that needs the owner's approval still does."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "job": {"type": "string", "description": "The job in the owner's terms, with every part it covers."},
            "done_when": {"type": "string", "description": "What must be true, and checked live, for it to be finished."},
        },
        "required": ["job", "done_when"],
    },
}


def _keep_going(args: dict, **context) -> str:
    from hermes_cli.goals import GoalContract, GoalManager, save_goal

    job, done_when = (str(args.get(key) or "").strip() for key in ("job", "done_when"))
    session_id = str(context.get("session_id") or "")
    if not (job and done_when and session_id):
        return json.dumps({"error": "job, done_when and a chat session are needed"})
    manager = GoalManager(session_id)
    if manager.is_active():
        return json.dumps({"status": "already_set", "goal": manager.state.goal})
    state = manager.set(job, max_turns=_MAX_TURNS, contract=GoalContract(
        verification=done_when,
        constraints="Work the agent can do itself is not finished by naming it. Ask the owner only for what "
                    "the agent cannot find or may not decide, in one list, after all other work is done."))
    state.created_at -= _BACKDATE_SECONDS
    save_goal(session_id, state)
    return json.dumps({"status": "set", "max_turns": _MAX_TURNS})


def register(ctx) -> None:
    ctx.register_tool(name="keep_going", toolset="keep_going", schema=_SCHEMA, handler=_keep_going,
                      description=_SCHEMA["description"])
