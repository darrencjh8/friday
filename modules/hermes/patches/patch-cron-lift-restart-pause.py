#!/usr/bin/env python3
"""Build-time patch for upstream cron/scheduler_authority.py: lift a pause caused by a restart.

A gateway restart during a cron run pauses that job ("Cron execution unverified; reconcile
<journal>"). Upstream lifts the pause once startup recovery has booked the run, but only when the
run's journal holds ``pause_recorded``. That field is written last, during the shutdown, and the
write can be cut off (a ``.tmp`` file is left next to the journal). The job then stays paused with
nothing to say so. Upstream also never lifts the pause when the firer had already booked the run.

The pause reason names the journal, so this patch falls back to it, in both places. A pause set by
the owner, or by another run, does not name this journal and is never touched.

Usage: patch-cron-lift-restart-pause.py [path]   (default /opt/hermes/cron/scheduler_authority.py)
Idempotent; exits non-zero if the upstream text has drifted, so an image bump that changes this
code fails the build instead of silently dropping the fix.
"""

import sys
from pathlib import Path

DEFAULT_PATH = "/opt/hermes/cron/scheduler_authority.py"
MARKER = "# openclaw-patch: lift a pause whose record a restart cut off"

REPLACEMENTS = (
    (
        "def _lift_pause(job_id, pause):\n",
        MARKER + '''
def _pause_of(record, job_id, journal):
    """The pause this journal's run caused: the recorded one, else a pause whose reason names it."""
    pause = record.get('pause_recorded')
    if isinstance(pause, dict):
        return pause
    from cron.jobs import get_job
    job = get_job(job_id)
    if job is not None and job.get('state') == 'paused' and str(journal) in (job.get('paused_reason') or ''):
        return _pause_identity(job)
    return pause


def _lift_pause(job_id, pause):
''',
    ),
    (
        "                # interrupt, a crashed tail): the receipt is not a result to save or deliver again.\n",
        "                # interrupt, a crashed tail): the receipt is not a result to save or deliver again.\n"
        "                _lift_pause(params['job_id'], _pause_of(record, params['job_id'], journal))\n",
    ),
    (
        "_lift_pause(params['job_id'], record.get('pause_recorded'))\n",
        "_lift_pause(params['job_id'], _pause_of(record, params['job_id'], journal))\n",
    ),
)


def patch_source(text: str) -> str:
    if MARKER in text:
        return text
    for old, new in REPLACEMENTS:
        if text.count(old) != 1:
            raise ValueError(f"upstream text not found exactly once; update the patch: {old.strip()[:80]}")
        text = text.replace(old, new)
    return text


if __name__ == "__main__":
    path = Path(sys.argv[1] if len(sys.argv) > 1 else DEFAULT_PATH)
    path.write_text(patch_source(path.read_text(encoding="utf-8")), encoding="utf-8")
    print(f"patch-cron-lift-restart-pause: patched {path}")
