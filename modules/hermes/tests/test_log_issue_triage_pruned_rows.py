"""Cron health reporting when executions.db pruning removed a job's row."""

import datetime as dt
import importlib.util
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

PLUGIN_PATH = Path(__file__).resolve().parents[1] / "plugins/log-issue-triage/__init__.py"
spec = importlib.util.spec_from_file_location("log_issue_triage_plugin", PLUGIN_PATH)
triage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(triage)


class PrunedRowCronHealthTest(unittest.TestCase):
    def _health(self, last_run_at, last_error=None):
        now = dt.datetime(2026, 10, 9, 2, 0, tzinfo=dt.timezone.utc)
        job = {
            "id": "job-weekly", "name": "weekly-job", "enabled": True,
            "schedule": {"kind": "cron", "expr": "30 2 * * 0"},
            "last_status": "error", "last_run_at": last_run_at,
            "next_run_at": "2026-10-11T18:30:00+00:00",
        }
        if last_error is not None:
            job["last_error"] = last_error
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "jobs.json").write_text(json.dumps({"jobs": [job]}), encoding="utf-8")
            (root / "ticker_heartbeat").write_text(str(now.timestamp()), encoding="utf-8")
            db = sqlite3.connect(root / "executions.db")
            db.execute("CREATE TABLE executions (job_id TEXT, status TEXT, claimed_at TEXT, finished_at TEXT, error TEXT, delivery_outcome TEXT, scheduled_instant TEXT)")
            db.execute("INSERT INTO executions VALUES (?, ?, ?, ?, ?, ?, ?)", (
                "job-other", "completed", "2026-10-07T00:53:00+00:00", "2026-10-07T00:54:00+00:00",
                None, "delivered", "2026-10-07T00:53:00+00:00",
            ))
            db.commit()
            db.close()
            with patch.object(triage, "_CRON_ROOT", root), patch.object(triage, "_now", return_value=now), \
                    patch.object(triage, "_run", return_value={"ok": True, "stdout": "[]", "stderr": ""}):
                return triage._cron_health({})

    def test_pruned_row_reports_metadata_not_missing_record(self):
        # Upstream prunes executions.db to the newest 1000 terminal rows across
        # all jobs, so a weekly job's row is gone within days. Absence then
        # proves pruning, not a missing record: report the metadata status.
        result = self._health("2026-10-04T18:31:00+00:00")
        self.assertEqual(result["status"], "degraded")
        self.assertEqual(result["finding_count"], 1)
        self.assertEqual(result["findings"][0]["kind"], "metadata_failed")
        self.assertIn("error", result["findings"][0]["detail"])

    def test_pruned_row_with_last_error_reports_execution_failed(self):
        # jobs.json keeps last_error after the execution row is pruned, so the
        # pruned branch must surface it as execution_failed (same kind/detail
        # as the row-present path, friday-os#674/#582), not metadata_failed.
        last_error = "incomplete: the source comparisons were not completed"
        result = self._health("2026-10-04T18:31:00+00:00", last_error=last_error)
        self.assertEqual(result["status"], "degraded")
        self.assertEqual(result["finding_count"], 1)
        self.assertEqual(result["findings"][0]["kind"], "execution_failed")
        self.assertEqual(result["findings"][0]["detail"], last_error)

    def test_pruned_row_with_empty_last_error_reports_metadata_failed(self):
        result = self._health("2026-10-04T18:31:00+00:00", last_error="")
        self.assertEqual(result["status"], "degraded")
        self.assertEqual(result["finding_count"], 1)
        self.assertEqual(result["findings"][0]["kind"], "metadata_failed")

    def test_missing_row_within_ledger_horizon_is_execution_failed(self):
        result = self._health("2026-10-08T18:31:00+00:00")
        self.assertEqual(result["status"], "degraded")
        self.assertEqual(result["finding_count"], 1)
        self.assertEqual(result["findings"][0]["kind"], "execution_failed")


if __name__ == "__main__":
    unittest.main()
