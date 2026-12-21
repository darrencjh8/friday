"""A cron job paused by a gateway restart must resume once recovery has booked the run.

Applies patches/patch-cron-lift-restart-pause.py to an excerpt of upstream
cron/scheduler_authority.py: the pause helpers, and the two places in reconcile_pending() where a
booked run releases its journal. The image build applies the patch to the full upstream file and
fails if it no longer matches.
"""

import importlib.util
import sys
import unittest
from pathlib import Path
from unittest import mock

PATCH_PATH = Path(__file__).resolve().parents[1] / "hermes/patches/patch-cron-lift-restart-pause.py"
spec = importlib.util.spec_from_file_location("patch_cron_lift_restart_pause", PATCH_PATH)
patch_module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(patch_module)

# Who booked the interrupted run, and whether that was before recovery looked at it.
BOOKED = {"by recovery": False, "by the firer": True}
JOURNAL = "/opt/data/cron/admissions/abc.json"
UPSTREAM = '''
def _pause_identity(paused):
    return {'paused_at': paused.get('paused_at'), 'reason': paused.get('paused_reason')} if paused else True


def _lift_pause(job_id, pause):
    from cron.jobs import get_job, resume_job
    job = get_job(job_id) if isinstance(pause, dict) else None
    if (job is not None and job.get('state') == 'paused'
            and (job.get('paused_at'), job.get('paused_reason')) == (pause['paused_at'], pause['reason'])):
        resume_job(job_id)


def reconcile(record, params, journal, already_booked):
    if True:
        if True:
            if already_booked:
                # interrupt, a crashed tail): the receipt is not a result to save or deliver again.
                return
            if True:
                _lift_pause(params['job_id'], record.get('pause_recorded'))
'''


def resumed(source, reason, already_booked, record=None):
    """Recover one run of a job paused for ``reason``; True when the job was resumed."""
    job = {"id": "job", "state": "paused", "paused_at": "13:26", "paused_reason": reason}
    jobs = mock.MagicMock(get_job=lambda _id: job)
    with mock.patch.dict(sys.modules, {"cron": mock.MagicMock(), "cron.jobs": jobs}):
        scope = {}
        exec(source, scope)
        scope["reconcile"](record or {}, {"job_id": "job"}, JOURNAL, already_booked)
    return jobs.resume_job.called


class CronLiftRestartPausePatchTest(unittest.TestCase):
    restart = f"Cron execution unverified; reconcile {JOURNAL}: "

    def setUp(self):
        self.patched = patch_module.patch_source(UPSTREAM)

    def test_restart_pause_is_lifted_only_when_patched(self):
        for who, booked in BOOKED.items():
            with self.subTest(booked=who):
                self.assertFalse(resumed(UPSTREAM, self.restart, booked))
                self.assertTrue(resumed(self.patched, self.restart, booked))

    def test_other_pauses_are_not_touched(self):
        for reason in (None, "paused by the owner", "Cron execution unverified; reconcile /elsewhere/other.json: "):
            for who, booked in BOOKED.items():
                with self.subTest(reason=reason, booked=who):
                    self.assertFalse(resumed(self.patched, reason, booked))

    def test_a_recorded_pause_still_decides(self):
        record = {"pause_recorded": {"paused_at": "09:00", "reason": "an earlier pause"}}
        self.assertFalse(resumed(self.patched, self.restart, False, record))

    def test_patch_is_idempotent_and_fails_loudly_on_drift(self):
        self.assertEqual(patch_module.patch_source(self.patched), self.patched)
        with self.assertRaises(ValueError):
            patch_module.patch_source("def _lift_pause(job_id):\n    pass\n")


if __name__ == "__main__":
    unittest.main()
