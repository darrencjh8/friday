"""Security contracts for the narrow log-triage plugin tools."""

import datetime as dt
import importlib.util
import io
import json
import os
import re
import shutil
import sqlite3
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

PLUGIN_PATH = Path(__file__).resolve().parents[1] / "plugins/log-issue-triage/__init__.py"
spec = importlib.util.spec_from_file_location("log_issue_triage_plugin", PLUGIN_PATH)
triage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(triage)
REAL_RUN = triage._run


class LogIssueTriagePluginTest(unittest.TestCase):
    def setUp(self):
        triage._SNAPSHOTS.clear()
        triage._PROOFS.clear()
        self.state_tmp = tempfile.TemporaryDirectory()
        self.state_patch = patch.object(triage, "_STATE_ROOT", Path(self.state_tmp.name))
        self.state_patch.start()
        self.addCleanup(self.state_patch.stop)
        self.addCleanup(self.state_tmp.cleanup)
        # Health checks comment recoveries on the board; never call real gh.
        self.run_patch = patch.object(triage, "_run", return_value={"ok": True, "returncode": 0, "stdout": "[]", "stderr": ""})
        self.run_patch.start()
        self.addCleanup(self.run_patch.stop)

    def test_registers_only_narrow_plugin_tools(self):
        class Context:
            def __init__(self):
                self.tools = []

            def register_tool(self, **kwargs):
                self.tools.append(kwargs)

        context = Context()
        triage.register(context)
        self.assertEqual({tool["toolset"] for tool in context.tools}, {"log_issue_triage"})
        self.assertEqual(
            {tool["name"] for tool in context.tools},
            {"triage_collect_snapshot", "triage_run_reproducer", "triage_search_issues", "triage_publish_finding", "triage_check_cron_health", "triage_publish_cron_failure"},
        )

    def test_registered_handlers_return_json_strings(self):
        # The gateway rejects dict tool results ("unsupported result type: dict").
        class Context:
            def __init__(self):
                self.tools = {}

            def register_tool(self, **kwargs):
                self.tools[kwargs["name"]] = kwargs["handler"]

        context = Context()
        with patch.object(triage, "_cron_health", return_value={"status": "healthy"}):
            triage.register(context)
        result = context.tools["triage_check_cron_health"]({})
        self.assertIsInstance(result, str)
        self.assertEqual(json.loads(result), {"status": "healthy"})

    def test_registered_handlers_ignore_dispatcher_context_kwargs(self):
        # Hermes injects task_id/session_id into plugin handlers that accept **kwargs.
        class Context:
            def __init__(self):
                self.tools = {}

            def register_tool(self, **kwargs):
                self.tools[kwargs["name"]] = kwargs["handler"]

        context = Context()
        with patch.object(triage, "_cron_health", lambda args: {"status": "healthy"}):
            triage.register(context)
        result = context.tools["triage_check_cron_health"]({}, task_id="t1", session_id="s1")
        self.assertEqual(json.loads(result), {"status": "healthy"})

    def test_gh_commands_strip_ambient_token_overrides(self):
        # friday-persona#44: a stale GITHUB_TOKEN in the gateway env made gh
        # resolve the private issue repo under the wrong credential.
        completed = type("Completed", (), {"returncode": 0, "stdout": "", "stderr": ""})()
        env = {"GH_TOKEN": "stale-gh", "GITHUB_TOKEN": "stale-github", "GH_CONFIG_DIR": "/drifted", "TRIAGE_KEEP": "1"}
        with patch.dict(os.environ, env), patch.object(triage, "_run", REAL_RUN), patch.object(triage.subprocess, "run", return_value=completed) as run:
            result = triage._run(["gh", "issue", "list", "--repo", "darrencjh8/friday-os"])
            triage._run(["docker", "ps"])
        self.assertTrue(result["ok"])
        gh_env = run.call_args_list[0].kwargs["env"]
        self.assertNotIn("GH_TOKEN", gh_env)
        self.assertNotIn("GITHUB_TOKEN", gh_env)
        self.assertEqual(gh_env["TRIAGE_KEEP"], "1")
        self.assertEqual(gh_env["GH_CONFIG_DIR"], "/opt/data/home/.config/gh")
        self.assertIsNone(run.call_args_list[1].kwargs["env"])

    def test_cron_health_reports_scheduled_failure_and_persists_no_untrusted_finding(self):
        now = dt.datetime(2026, 10, 9, 0, 0, tzinfo=dt.timezone.utc)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "jobs.json").write_text(json.dumps({"jobs": [{
                "id": "job-1", "name": "broken-job", "enabled": True,
                "schedule": {"kind": "cron", "expr": "0 * * * *"},
                "deliver": "telegram", "last_status": "blocked_config",
                "last_run_at": "2026-10-08T23:00:01+00:00",
                "next_run_at": "2026-10-09T01:00:00+00:00",
            }]}), encoding="utf-8")
            (root / "ticker_heartbeat").write_text(str(now.timestamp()), encoding="utf-8")
            db = sqlite3.connect(root / "executions.db")
            db.execute("CREATE TABLE executions (job_id TEXT, status TEXT, claimed_at TEXT, finished_at TEXT, error TEXT, delivery_outcome TEXT, scheduled_instant TEXT)")
            db.execute("INSERT INTO executions VALUES (?, ?, ?, ?, ?, ?, ?)", (
                "job-1", "failed", "2026-10-08T23:00:01+00:00", "2026-10-08T23:00:02+00:00",
                "[blocked_config] Telegram unavailable", "failed", "2026-10-08T23:00:00+00:00",
            ))
            db.commit()
            db.close()
            with patch.object(triage, "_CRON_ROOT", root), patch.object(triage, "_now", return_value=now):
                result = triage._cron_health({})
        self.assertEqual(result["status"], "degraded")
        self.assertEqual(result["finding_count"], 1)
        self.assertEqual(result["findings"][0]["job_id"], "job-1")
        self.assertIn("blocked_config", result["findings"][0]["detail"])
        self.assertNotIn("Authorization", result["findings"][0]["detail"])
        self.assertTrue(result["finding_id"] in triage._CRON_FINDINGS)

        with patch.object(triage, "_MAX_STATE_RECORDS", 2):
            for index in range(3):
                triage._persist_record("proofs", f"{index + 1:032x}", {"index": index})
        records = list((Path(self.state_tmp.name) / "proofs").glob("*.json"))
        self.assertEqual(len(records), 2)

    def _one_time_job_health(self, *, job=None, row=("completed", None, "failed"), hours_ago=9):
        """Check health with one finished job; row is (status, error, delivery_outcome)."""
        now = dt.datetime(2026, 10, 9, 12, 0, tzinfo=dt.timezone.utc)
        ran = (now - dt.timedelta(hours=hours_ago)).isoformat()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "jobs.json").write_text(json.dumps({"jobs": [{
                "id": "job-once", "name": "one-time-job", "enabled": False, "state": "completed",
                "schedule": {"kind": "once", "run_at": ran}, "last_status": "delivery_failed",
                "last_run_at": ran, "next_run_at": None, **(job or {}),
            }]}), encoding="utf-8")
            (root / "ticker_heartbeat").write_text(str(now.timestamp()), encoding="utf-8")
            db = sqlite3.connect(root / "executions.db")
            db.execute("CREATE TABLE executions (job_id TEXT, status TEXT, claimed_at TEXT, finished_at TEXT, error TEXT, delivery_outcome TEXT, scheduled_instant TEXT)")
            if row:
                db.execute("INSERT INTO executions VALUES (?, ?, ?, ?, ?, ?, ?)",
                           ("job-once", row[0], ran, ran, row[1], row[2], ran))
            db.commit()
            db.close()
            with patch.object(triage, "_CRON_ROOT", root), patch.object(triage, "_now", return_value=now):
                return [f["kind"] for f in triage._cron_health({})["findings"]]

    def test_cron_health_reports_one_time_job_whose_message_was_lost(self):
        self.assertEqual(self._one_time_job_health(), ["delivery_failed"])

    def test_cron_health_reports_one_time_job_that_failed(self):
        self.assertEqual(self._one_time_job_health(row=("failed", "boom", None)), ["execution_failed"])

    def test_cron_health_ignores_finished_one_time_jobs_without_a_recent_failure(self):
        self.assertEqual(self._one_time_job_health(
            job={"last_status": "ok"}, row=("completed", None, "delivered")), [])
        self.assertEqual(self._one_time_job_health(hours_ago=49), [])
        self.assertEqual(self._one_time_job_health(row=None), [])

    def test_cron_health_ignores_disabled_recurring_and_paused_jobs(self):
        self.assertEqual(self._one_time_job_health(
            job={"schedule": {"kind": "cron", "expr": "0 * * * *"}, "state": "paused"}), [])
        self.assertEqual(self._one_time_job_health(job={"state": "paused"}), [])

    def test_cron_health_reports_overdue_invocation(self):
        now = dt.datetime(2026, 10, 9, 2, 0, tzinfo=dt.timezone.utc)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "jobs.json").write_text(json.dumps({"jobs": [{
                "id": "job-overdue", "name": "overdue-job", "enabled": True,
                "schedule": {"kind": "cron", "expr": "0 * * * *"},
                "last_status": "ok", "next_run_at": "2026-10-09T01:00:00+00:00",
            }]}), encoding="utf-8")
            (root / "ticker_heartbeat").write_text(str(now.timestamp()), encoding="utf-8")
            db = sqlite3.connect(root / "executions.db")
            db.execute("CREATE TABLE executions (job_id TEXT, status TEXT, claimed_at TEXT, finished_at TEXT, error TEXT, delivery_outcome TEXT, scheduled_instant TEXT)")
            db.commit()
            db.close()
            with patch.object(triage, "_CRON_ROOT", root), patch.object(triage, "_now", return_value=now):
                result = triage._cron_health({})
        self.assertEqual(result["status"], "degraded")
        self.assertEqual(result["findings"][0]["kind"], "invocation_missing")

    def test_cron_health_ignores_fresh_active_execution(self):
        now = dt.datetime(2026, 10, 9, 2, 0, tzinfo=dt.timezone.utc)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "jobs.json").write_text(json.dumps({"jobs": [{
                "id": "job-running", "name": "running-job", "enabled": True,
                "schedule": {"kind": "cron", "expr": "0 * * * *"},
            }]}), encoding="utf-8")
            (root / "ticker_heartbeat").write_text(str(now.timestamp()), encoding="utf-8")
            db = sqlite3.connect(root / "executions.db")
            db.execute("CREATE TABLE executions (job_id TEXT, status TEXT, claimed_at TEXT, finished_at TEXT, error TEXT, delivery_outcome TEXT, scheduled_instant TEXT)")
            db.execute("INSERT INTO executions VALUES (?, ?, ?, ?, ?, ?, ?)", (
                "job-running", "running", "2026-10-09T01:59:00+00:00", None, None, None, "2026-10-09T02:00:00+00:00",
            ))
            db.commit()
            db.close()
            with patch.object(triage, "_CRON_ROOT", root), patch.object(triage, "_now", return_value=now):
                result = triage._cron_health({})
        self.assertEqual(result["status"], "healthy")
        self.assertEqual(result["finding_count"], 0)

    def test_cron_health_ignores_previous_status_of_active_execution(self):
        # The triage job checks health while it runs, so its own last_status is
        # the previous run's. Reporting that made one failure repeat every day.
        now = dt.datetime(2026, 10, 9, 2, 0, tzinfo=dt.timezone.utc)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "jobs.json").write_text(json.dumps({"jobs": [{
                "id": "job-running", "name": "running-job", "enabled": True,
                "schedule": {"kind": "cron", "expr": "0 * * * *"},
                "last_status": "error",
            }]}), encoding="utf-8")
            (root / "ticker_heartbeat").write_text(str(now.timestamp()), encoding="utf-8")
            db = sqlite3.connect(root / "executions.db")
            db.execute("CREATE TABLE executions (job_id TEXT, status TEXT, claimed_at TEXT, finished_at TEXT, error TEXT, delivery_outcome TEXT, scheduled_instant TEXT)")
            db.execute("INSERT INTO executions VALUES (?, ?, ?, ?, ?, ?, ?)", (
                "job-running", "running", "2026-10-09T01:59:00+00:00", None, None, None, "2026-10-09T02:00:00+00:00",
            ))
            db.commit()
            db.close()
            with patch.object(triage, "_CRON_ROOT", root), patch.object(triage, "_now", return_value=now):
                result = triage._cron_health({})
        self.assertEqual(result["status"], "healthy")
        self.assertEqual(result["finding_count"], 0)

    def test_cron_health_rejects_nonfinite_heartbeat(self):
        now = dt.datetime(2026, 10, 9, 2, 0, tzinfo=dt.timezone.utc)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "jobs.json").write_text(json.dumps({"jobs": []}), encoding="utf-8")
            (root / "ticker_heartbeat").write_text("nan", encoding="utf-8")
            db = sqlite3.connect(root / "executions.db")
            db.execute("CREATE TABLE executions (job_id TEXT, status TEXT, claimed_at TEXT, finished_at TEXT, error TEXT, delivery_outcome TEXT, scheduled_instant TEXT)")
            db.commit()
            db.close()
            with patch.object(triage, "_CRON_ROOT", root), patch.object(triage, "_now", return_value=now):
                result = triage._cron_health({})
        self.assertEqual(result["status"], "degraded")
        self.assertEqual(result["findings"][0]["kind"], "ticker_unavailable")

    def test_cron_health_reads_epoch_pid_heartbeat(self):
        # Hermes writes the heartbeat as "<epoch> <pid>" so readers can tell a dead writer from a live one.
        now = dt.datetime(2026, 10, 9, 2, 0, tzinfo=dt.timezone.utc)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "jobs.json").write_text(json.dumps({"jobs": []}), encoding="utf-8")
            (root / "ticker_heartbeat").write_text(f"{now.timestamp()} 1205", encoding="utf-8")
            db = sqlite3.connect(root / "executions.db")
            db.execute("CREATE TABLE executions (job_id TEXT, status TEXT, claimed_at TEXT, finished_at TEXT, error TEXT, delivery_outcome TEXT, scheduled_instant TEXT)")
            db.commit()
            db.close()
            with patch.object(triage, "_CRON_ROOT", root), patch.object(triage, "_now", return_value=now):
                result = triage._cron_health({})
        self.assertEqual(result["finding_count"], 0)

    def test_cron_health_treats_delivery_queued_metadata_as_success(self):
        now = dt.datetime(2026, 10, 9, 2, 0, tzinfo=dt.timezone.utc)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "jobs.json").write_text(json.dumps({"jobs": [{
                "id": "job-queued", "name": "queued-job", "enabled": True,
                "schedule": {"kind": "cron", "expr": "0 * * * *"},
                "last_status": "delivery_queued", "last_delivery_queued": True,
            }]}), encoding="utf-8")
            (root / "ticker_heartbeat").write_text(str(now.timestamp()), encoding="utf-8")
            db = sqlite3.connect(root / "executions.db")
            db.execute("CREATE TABLE executions (job_id TEXT, status TEXT, claimed_at TEXT, finished_at TEXT, error TEXT, delivery_outcome TEXT, scheduled_instant TEXT)")
            db.execute("INSERT INTO executions VALUES (?, ?, ?, ?, ?, ?, ?)", (
                "job-queued", "completed", "2026-10-09T02:00:01+00:00", "2026-10-09T02:00:02+00:00",
                None, "queued", "2026-10-09T02:00:00+00:00",
            ))
            db.commit()
            db.close()
            with patch.object(triage, "_CRON_ROOT", root), patch.object(triage, "_now", return_value=now):
                result = triage._cron_health({})
        self.assertEqual(result["status"], "healthy")
        self.assertEqual(result["finding_count"], 0)

        observed = dt.datetime(2026, 10, 9, 0, 0, tzinfo=dt.timezone.utc)
        first = triage._cron_finding("scheduler", "cron-scheduler", "ticker_stale", "ticker heartbeat is 301 seconds old", observed)
        second = triage._cron_finding("scheduler", "cron-scheduler", "ticker_stale", "ticker heartbeat is 900 seconds old", observed + dt.timedelta(minutes=10))
        self.assertEqual(first["finding_id"], second["finding_id"])

    def test_cron_health_returns_all_findings(self):
        now = dt.datetime(2026, 10, 9, 2, 0, tzinfo=dt.timezone.utc)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            jobs = [{"id": f"job-{i}", "name": f"job-{i}", "enabled": True,
                     "schedule": {"kind": "cron", "expr": "0 * * * *"},
                     "next_run_at": "2026-10-09T01:00:00+00:00"} for i in range(60)]
            (root / "jobs.json").write_text(json.dumps({"jobs": jobs}), encoding="utf-8")
            (root / "ticker_heartbeat").write_text(str(now.timestamp()), encoding="utf-8")
            db = sqlite3.connect(root / "executions.db")
            db.execute("CREATE TABLE executions (job_id TEXT, status TEXT, claimed_at TEXT, finished_at TEXT, error TEXT, delivery_outcome TEXT, scheduled_instant TEXT)")
            db.commit()
            db.close()
            with patch.object(triage, "_CRON_ROOT", root), patch.object(triage, "_now", return_value=now):
                result = triage._cron_health({})
        self.assertEqual(result["finding_count"], 60)
        self.assertEqual(len(result["findings"]), 60)

    def test_cron_health_publication_uses_live_finding_and_verifies_issue(self):
        finding = {
            "finding_id": "f" * 32, "job_id": "job-1", "job_name": "broken-job",
            "kind": "delivery_failed", "detail": "delivery outcome was failed",
            "observed_at": "2026-10-09T00:00:00+00:00", "schedule": {"kind": "cron", "expr": "0 * * * *"},
        }
        triage._CRON_FINDINGS[finding["finding_id"]] = finding
        url = "https://github.com/darrencjh8/friday-os/issues/913"
        captured = {}
        def fake_run(args, **kwargs):
            if args[:3] == ["gh", "issue", "list"]:
                return {"ok": True, "returncode": 0, "stdout": "[]", "stderr": ""}
            if args[:3] == ["gh", "issue", "create"]:
                captured["body"] = Path(args[args.index("--body-file") + 1]).read_text(encoding="utf-8")
                captured["create"] = args
                return {"ok": True, "returncode": 0, "stdout": url + "\n", "stderr": ""}
            if args[:3] == ["gh", "issue", "view"]:
                return {"ok": True, "returncode": 0, "stdout": json.dumps({
                    "number": 913, "title": "[cron] broken-job: delivery_failed",
                    "body": captured["body"], "url": url,
                }), "stderr": ""}
            raise AssertionError(args)
        with patch.object(triage, "_run", side_effect=fake_run):
            result = triage._publish_cron_failure({"finding_id": finding["finding_id"]})
        self.assertEqual(result["status"], "verified")
        self.assertIn(finding["finding_id"], captured["body"])
        self.assertEqual(captured["create"][4], "darrencjh8/friday-os")
        self.assertEqual(captured["create"][-4:], ["--label", "agent:muse", "--label", "status:ready"])

        snapshot = {"component": "hermes", "collection_errors": ["docker log failure"], "truncated": True}
        with patch.object(triage, "_run", return_value={"ok": True, "stdout": "", "stderr": ""}):
            with patch.object(triage.Path, "read_text", return_value=json.dumps(snapshot)):
                result = triage._collect({"component": "hermes"})
        self.assertEqual(result["status"], "partial")
        self.assertNotIn("collection_id", result)
        self.assertNotIn("hermes", triage._SNAPSHOTS)

    def test_cron_publication_not_blocked_for_refresh_job_name(self):
        # Regression (issue #463): the secret filter matched `ref` inside
        # `refresh`, so every wiki-finance-refresh finding was blocked.
        finding = {
            "finding_id": "f" * 32, "job_id": "0123abcd4567", "job_name": "wiki-finance-refresh",
            "kind": "execution_failed", "detail": "job metadata reports status error",
            "observed_at": "2026-12-08T18:30:00+08:00",
            "schedule": {"kind": "cron", "expr": "0 4 * * 1", "display": "every monday 4am"},
        }
        triage._CRON_FINDINGS[finding["finding_id"]] = finding
        url = "https://github.com/darrencjh8/friday-os/issues/914"
        captured = {}

        def fake_run(args, **kwargs):
            if args[:3] == ["gh", "issue", "list"]:
                return {"ok": True, "returncode": 0, "stdout": "[]", "stderr": ""}
            if args[:3] == ["gh", "issue", "create"]:
                captured["body"] = Path(args[args.index("--body-file") + 1]).read_text(encoding="utf-8")
                return {"ok": True, "returncode": 0, "stdout": url + "\n", "stderr": ""}
            if args[:3] == ["gh", "issue", "view"]:
                return {"ok": True, "returncode": 0, "stdout": json.dumps({
                    "number": 914, "title": "[cron] wiki-finance-refresh: execution_failed",
                    "body": captured["body"], "url": url,
                }), "stderr": ""}
            raise AssertionError(args)

        with patch.object(triage, "_run", side_effect=fake_run):
            result = triage._publish_cron_failure({"finding_id": finding["finding_id"]})
        self.assertEqual(result["status"], "verified")

    def _open_cron_issue(self, number, detail, *, title="[cron] finance-portfolio-sync: execution_failed",
                         last_marker=None, episode_count=1, legacy=False):
        episode = "Scheduler health episode: " + "a" * 32 + " 2026-12-19"
        return {
            "number": number, "title": title, "url": f"u{number}",
            "episode_count": episode_count,
            "last_marker": episode if last_marker is None else last_marker,
            "last_episode": episode,
            "hashes": [] if legacy else triage._signature_hashes(triage._detail_signature(detail)),
            "detail": detail if legacy else "",
        }

    def _publish_with_open_issues(self, open_issues, *, detail="2026-12-20T06:30:56+00:00 sync step failed",
                                  observed_at="2026-12-20T10:30:52+00:00", comment_ok=True, list_ok=True):
        # friday-os#507: same failure daily = one issue + dated comment; a
        # materially different detail = a new issue naming the change.
        finding = {
            "finding_id": "e" * 32, "job_id": "aee1c123bb29", "job_name": "finance-portfolio-sync",
            "kind": "execution_failed", "detail": detail,
            "observed_at": observed_at, "schedule": {"kind": "cron", "expr": "30 14 * * *"},
        }
        triage._CRON_FINDINGS[finding["finding_id"]] = finding
        calls, bodies = [], {}

        def fake_run(args, **kwargs):
            calls.append(args)
            if args[:3] == ["gh", "issue", "list"]:
                # Honour --limit, then the jq exact-title select, as gh does.
                issues = open_issues[:int(args[args.index("--limit") + 1])]
                select = re.search(r'select\(\.title == ("(?:[^"\\]|\\.)*")\)',
                                   args[args.index("--jq") + 1]) if "--jq" in args else None
                if select:
                    issues = [issue for issue in issues
                              if issue.get("title") == json.loads(select.group(1))]
                # _run retains only the last stdout_limit chars (12k default).
                stdout = json.dumps(issues)[-kwargs.get("stdout_limit", 12000):]
                return {"ok": list_ok, "returncode": 0 if list_ok else 1,
                        "stdout": stdout, "stderr": "list boom"}
            if args[:3] in (["gh", "issue", "comment"], ["gh", "issue", "create"]):
                bodies[args[2]] = Path(args[args.index("--body-file") + 1]).read_text(encoding="utf-8")
                if args[2] == "comment":
                    return {"ok": comment_ok, "returncode": 0 if comment_ok else 1, "stdout": "", "stderr": "boom"}
                return {"ok": True, "returncode": 0,
                        "stdout": "https://github.com/darrencjh8/friday-os/issues/999\n", "stderr": ""}
            if args[:3] == ["gh", "issue", "view"]:
                return {"ok": True, "returncode": 0, "stdout": json.dumps({
                    "number": 999, "title": "[cron] finance-portfolio-sync: execution_failed",
                    "body": bodies["create"], "url": "https://github.com/darrencjh8/friday-os/issues/999",
                }), "stderr": ""}
            raise AssertionError(args)

        with patch.object(triage, "_run", side_effect=fake_run):
            return triage._publish_cron_failure({"finding_id": finding["finding_id"]}), calls, bodies

    def test_cron_failure_same_detail_next_day_comments_on_open_issue(self):
        title = "[cron] finance-portfolio-sync: execution_failed"
        result, calls, bodies = self._publish_with_open_issues([
            self._open_cron_issue(291, "2026-12-19T06:30:00+00:00 sync step failed"),
            self._open_cron_issue(241, "2026-12-19T06:30:00+00:00 sync step failed"),
        ])
        self.assertEqual(result["status"], "duplicate")
        self.assertEqual(result["issues"][0]["number"], 241)
        self.assertEqual([c[3] for c in calls if c[:3] == ["gh", "issue", "comment"]], ["241"])
        self.assertFalse([c for c in calls if c[:3] == ["gh", "issue", "create"]])
        self.assertIn("Still failing: observed 2026-12-20 (run 2); failure detail unchanged.", bodies["comment"])
        self.assertIn("Scheduler health signature: [\"s", bodies["comment"])

    def test_cron_failure_same_day_retry_does_not_comment_again(self):
        issue = self._open_cron_issue(241, "sync step failed")
        issue["last_episode"] = "Scheduler health episode: " + "b" * 32 + " 2026-12-20"
        issue["last_marker"] = issue["last_episode"]
        result, calls, _ = self._publish_with_open_issues([issue], detail="sync step failed")
        self.assertEqual(result["status"], "duplicate")
        self.assertFalse([c for c in calls if c[2] in ("comment", "create")])

    def test_cron_failure_materially_different_detail_files_new_issue(self):
        result, calls, bodies = self._publish_with_open_issues(
            [self._open_cron_issue(241, "price_update: error (status: 401)")],
            detail="price_update: error (status: 500)\nflex_pull: error (token expired)")
        self.assertEqual(result["status"], "verified")
        self.assertFalse([c for c in calls if c[:3] == ["gh", "issue", "comment"]])
        self.assertIn("Materially different from open #241", bodies["create"])
        self.assertIn("status: 500", bodies["create"])
        self.assertIn("flex_pull", bodies["create"])

    def test_cron_failure_identifier_integer_change_files_new_issue(self):
        result, _, bodies = self._publish_with_open_issues(
            [self._open_cron_issue(241, "shard 2 unavailable")], detail="shard 7 unavailable")
        self.assertEqual(result["status"], "verified")
        self.assertIn("shard 7 unavailable", bodies["create"])

    def test_cron_failure_context_line_change_files_new_issue(self):
        # Review friday-os#518: the identifying line after the error line is
        # material detail and must not disappear from the signature.
        result, calls, bodies = self._publish_with_open_issues(
            [self._open_cron_issue(241, "request failed\ndatabase shard 2")],
            detail="request failed\ndatabase shard 7")
        self.assertEqual(result["status"], "verified")
        self.assertIn("database shard 7", bodies["create"])
        self.assertFalse([c for c in calls if c[:3] == ["gh", "issue", "comment"]])

    def test_cron_failure_detail_beyond_next_line_files_new_issue(self):
        # Review friday-os#518: material detail two lines below the error
        # line must not disappear from the signature.
        result, calls, bodies = self._publish_with_open_issues(
            [self._open_cron_issue(
                241, "request failed\nconnection context\ndatabase shard 2")],
            detail="request failed\nconnection context\ndatabase shard 7")
        self.assertEqual(result["status"], "verified")
        self.assertIn("database shard 7", bodies["create"])
        self.assertFalse([c for c in calls if c[:3] == ["gh", "issue", "comment"]])

    def test_cron_failure_url_path_change_files_new_issue(self):
        # Review friday-os#518: the endpoint path is material detail; only
        # the volatile query/fragment may normalize away.
        result, calls, bodies = self._publish_with_open_issues(
            [self._open_cron_issue(241, "request failed https://example.com/api/prices")],
            detail="request failed https://example.com/api/orders")
        self.assertEqual(result["status"], "verified")
        self.assertIn("/api/orders", bodies["create"])
        self.assertFalse([c for c in calls if c[:3] == ["gh", "issue", "comment"]])

    def test_cron_failure_case_only_detail_change_files_new_issue(self):
        # Review friday-os#518 (High): detail case is material; lowercasing
        # the whole detail before hashing hid a case-only change (endpoint
        # path /API/Orders -> /api/orders) as a duplicate.
        self.assertNotEqual(
            triage._detail_signature("request failed https://example.com/API/Orders"),
            triage._detail_signature("request failed https://example.com/api/orders"))
        result, calls, bodies = self._publish_with_open_issues(
            [self._open_cron_issue(241, "request failed https://example.com/API/Orders")],
            detail="request failed https://example.com/api/orders")
        self.assertEqual(result["status"], "verified")
        self.assertIn("/api/orders", bodies["create"])
        self.assertFalse([c for c in calls if c[:3] == ["gh", "issue", "comment"]])

    def test_cron_failure_url_volatile_words_stay_material(self):
        # Review PR #666 (High): free-text volatile substitutions (attempt
        # counts, dates, ...) must not run inside a URL. Its path, query
        # and fragment are material detail, so /API/Attempt123 ->
        # /API/attempt123 (case only) and any numeric change there file
        # new instead of normalizing to attempt# as a duplicate.
        for old, new in (
                ("https://example.com/API/Attempt123",
                 "https://example.com/API/attempt123"),
                ("https://example.com/API/Attempt123",
                 "https://example.com/API/Attempt456"),
                ("https://example.com/api?attempt=123",
                 "https://example.com/api?attempt=456"),
                ("https://example.com/api#attempt123",
                 "https://example.com/api#attempt456"),
                ("https://example.com/api/2026-12-24",
                 "https://example.com/api/2026-12-25")):
            self.assertNotEqual(
                triage._detail_signature(f"request failed {old}"),
                triage._detail_signature(f"request failed {new}"), (old, new))
        # Volatile detail outside the URL still dedupes.
        self.assertEqual(
            triage._detail_signature(
                "attempt 1 request failed https://example.com/API/Attempt123"),
            triage._detail_signature(
                "attempt 2 request failed https://example.com/API/Attempt123"))
        result, calls, bodies = self._publish_with_open_issues(
            [self._open_cron_issue(
                241, "request failed https://example.com/API/Attempt123")],
            detail="request failed https://example.com/API/attempt123")
        self.assertEqual(result["status"], "verified")
        self.assertIn("/API/attempt123", bodies["create"])
        self.assertFalse([c for c in calls if c[:3] == ["gh", "issue", "comment"]])

    def test_cron_failure_non_url_identifier_case_change_files_new_issue(self):
        # Review PR #666 (High): outside a URL, a case-sensitive identifier
        # that merely starts with a count word (Attempt123) is material
        # detail. The count substitution must require a real delimiter
        # (space, colon or equals) so Attempt123 -> attempt123, and any
        # numeric change there, files new instead of collapsing to
        # attempt# as a duplicate.
        for old, new in (
                ("customer Attempt123 unavailable",
                 "customer attempt123 unavailable"),
                ("customer Attempt123 unavailable",
                 "customer Attempt456 unavailable"),
                ("shard Attempt-123 unavailable",
                 "shard attempt-123 unavailable"),
                ("shard Count123 unavailable", "shard count123 unavailable"),
                ("shard Retry123 unavailable", "shard retry123 unavailable")):
            self.assertNotEqual(
                triage._detail_signature(old),
                triage._detail_signature(new), (old, new))
        # Genuine volatile counts, with a real delimiter, still dedupe.
        for old, new in (
                ("attempt 3 request failed", "attempt 4 request failed"),
                ("attempt: 3 request failed", "attempt: 4 request failed"),
                ("attempt=3 request failed", "attempt=4 request failed"),
                ("attempts=3 request failed", "attempts=4 request failed"),
                ("retry 2 request failed", "retry 3 request failed"),
                ("count: 3 request failed", "count: 4 request failed")):
            self.assertEqual(
                triage._detail_signature(old),
                triage._detail_signature(new), (old, new))
        result, calls, bodies = self._publish_with_open_issues(
            [self._open_cron_issue(241, "shard Attempt123 unavailable")],
            detail="shard attempt123 unavailable")
        self.assertEqual(result["status"], "verified")
        self.assertIn("shard attempt123 unavailable", bodies["create"])
        self.assertFalse([c for c in calls if c[:3] == ["gh", "issue", "comment"]])

    def test_cron_failure_label_prefix_identifier_case_change_files_new_issue(self):
        # Review PR #666 (High): a volatile label must be complete and
        # delimited from its value. JobIdentity123 merely starts with the
        # job-id label; it is a case-sensitive identifier, so a case-only
        # (or numeric) change there files new instead of collapsing to
        # jobid<id> as a duplicate.
        for old, new in (
                ("shard JobIdentity123 unavailable",
                 "shard jobIdentity123 unavailable"),
                ("shard JobIdentity123 unavailable",
                 "shard JobIdentity456 unavailable"),
                ("shard TraceIdentity123 unavailable",
                 "shard traceIdentity123 unavailable")):
            self.assertNotEqual(
                triage._detail_signature(old),
                triage._detail_signature(new), (old, new))
        # Genuine volatile labels, delimited from their value, still dedupe.
        for old, new in (
                ("request failed job_id abc123", "request failed job_id def456"),
                ("request failed job_id=abc123", "request failed job_id=def456"),
                ("request failed trace abcdef0123456789",
                 "request failed trace 0123456789abcdef"),
                ("request failed trace: abcdef0123456789",
                 "request failed trace: 0123456789abcdef")):
            self.assertEqual(
                triage._detail_signature(old),
                triage._detail_signature(new), (old, new))
        result, calls, bodies = self._publish_with_open_issues(
            [self._open_cron_issue(241, "shard JobIdentity123 unavailable")],
            detail="shard jobIdentity123 unavailable")
        self.assertEqual(result["status"], "verified")
        self.assertIn("shard jobIdentity123 unavailable", bodies["create"])
        self.assertFalse([c for c in calls if c[:3] == ["gh", "issue", "comment"]])

    def test_cron_failure_filesystem_path_date_change_files_new_issue(self):
        # Review PR #666 (High): a filesystem path is material detail like
        # a URL path, so a date (or count) inside it must not normalize
        # away; /archive/2026-12-24/... -> /archive/2026-12-25/... files
        # new instead of collapsing to /archive/<date>/... as a duplicate.
        for old, new in (
                ("failed to read /archive/2026-12-24/report.csv",
                 "failed to read /archive/2026-12-25/report.csv"),
                ("failed to read archive/2026-12-24/report.csv",
                 "failed to read archive/2026-12-25/report.csv"),
                ("failed to read /report-2026-12-24.csv",
                 "failed to read /report-2026-12-25.csv"),
                ("failed to read report-2026-12-24.csv",
                 "failed to read report-2026-12-25.csv"),
                ("failed to read /archive/Attempt123/report.csv",
                 "failed to read /archive/attempt123/report.csv")):
            self.assertNotEqual(
                triage._detail_signature(old),
                triage._detail_signature(new), (old, new))
        # Volatile detail outside the path still dedupes.
        self.assertEqual(
            triage._detail_signature(
                "attempt 1 failed to read /archive/2026-12-24/report.csv"),
            triage._detail_signature(
                "attempt 2 failed to read /archive/2026-12-24/report.csv"))
        result, calls, bodies = self._publish_with_open_issues(
            [self._open_cron_issue(
                241, "failed to read /archive/2026-12-24/report.csv")],
            detail="failed to read /archive/2026-12-25/report.csv")
        self.assertEqual(result["status"], "verified")
        self.assertIn("/archive/2026-12-25/report.csv", bodies["create"])
        self.assertFalse([c for c in calls if c[:3] == ["gh", "issue", "comment"]])

    def test_cron_failure_alphanumeric_count_value_change_files_new_issue(self):
        # Review PR #666 (High): the count substitution normalized a
        # numeric prefix without checking the end of the value, so
        # attempt 123ABC and attempt 456ABC both became attempt #ABC.
        # An alphanumeric value after a count word is a material
        # identifier; only a complete numeric token is a volatile count.
        for old, new in (
                ("customer attempt 123ABC unavailable",
                 "customer attempt 456ABC unavailable"),
                ("customer attempt 1.5ABC unavailable",
                 "customer attempt 2.5ABC unavailable"),
                ("customer attempt 123_ABC unavailable",
                 "customer attempt 456_ABC unavailable"),
                ("customer attempt 123-ABC unavailable",
                 "customer attempt 456-ABC unavailable"),
                ("customer attempt -123ABC unavailable",
                 "customer attempt -456ABC unavailable")):
            self.assertNotEqual(
                triage._detail_signature(old),
                triage._detail_signature(new), (old, new))
        # Genuine volatile counts, complete numeric tokens, still dedupe.
        for old, new in (
                ("customer attempt 3 unavailable",
                 "customer attempt 4 unavailable"),
                ("customer attempt 3, unavailable",
                 "customer attempt 4, unavailable"),
                ("customer count 1.5 unavailable",
                 "customer count 2.5 unavailable")):
            self.assertEqual(
                triage._detail_signature(old),
                triage._detail_signature(new), (old, new))
        result, calls, bodies = self._publish_with_open_issues(
            [self._open_cron_issue(241, "customer attempt 123ABC unavailable")],
            detail="customer attempt 456ABC unavailable")
        self.assertEqual(result["status"], "verified")
        self.assertIn("customer attempt 456ABC unavailable", bodies["create"])
        self.assertFalse([c for c in calls if c[:3] == ["gh", "issue", "comment"]])

    def test_cron_failure_long_numeric_shard_change_files_new_issue(self):
        # Review friday-os#518: a long numeric shard id is material detail,
        # not a volatile hash to normalize away.
        result, calls, bodies = self._publish_with_open_issues(
            [self._open_cron_issue(241, f"database shard {'1' * 20} unavailable")],
            detail=f"database shard {'1' * 19}2 unavailable")
        self.assertEqual(result["status"], "verified")
        self.assertIn("1" * 19 + "2", bodies["create"])
        self.assertFalse([c for c in calls if c[:3] == ["gh", "issue", "comment"]])

    def test_cron_failure_query_status_change_files_new_issue(self):
        # Review friday-os#518: query parameters are material detail unless
        # the key is clearly volatile; ?status=401 -> ?status=500 files new.
        result, calls, bodies = self._publish_with_open_issues(
            [self._open_cron_issue(241, "request failed https://example.com/api?status=401")],
            detail="request failed https://example.com/api?status=500")
        self.assertEqual(result["status"], "verified")
        self.assertIn("status=500", bodies["create"])
        self.assertFalse([c for c in calls if c[:3] == ["gh", "issue", "comment"]])

    def test_cron_failure_repeated_query_key_order_files_new_issue(self):
        # Review PR #666: relative order of a repeated material key is
        # material (an endpoint choosing the first tenant targets a
        # different tenant), so swapping it files new instead of deduping.
        result, calls, bodies = self._publish_with_open_issues(
            [self._open_cron_issue(
                241, "request failed https://example.com/api?tenant=alpha&tenant=beta")],
            detail="request failed https://example.com/api?tenant=beta&tenant=alpha")
        self.assertEqual(result["status"], "verified")
        self.assertIn("tenant=beta&tenant=alpha", bodies["create"])
        self.assertFalse([c for c in calls if c[:3] == ["gh", "issue", "comment"]])

    def test_cron_failure_tenant_id_change_files_new_issue(self):
        # Review friday-os#518: an unlabelled or tenant-labelled hex id is
        # material detail, not a volatile hash to normalize away.
        result, calls, bodies = self._publish_with_open_issues(
            [self._open_cron_issue(241, "database tenant abcdef0123456789 unavailable")],
            detail="database tenant 0123456789abcdef unavailable")
        self.assertEqual(result["status"], "verified")
        self.assertIn("0123456789abcdef", bodies["create"])
        self.assertFalse([c for c in calls if c[:3] == ["gh", "issue", "comment"]])

    def test_cron_failure_subset_detail_comments(self):
        result, calls, _ = self._publish_with_open_issues(
            [self._open_cron_issue(241, "a-step: error one\nb-step: error two")],
            detail="a-step: error one")
        self.assertEqual(result["status"], "duplicate")
        self.assertEqual([c[3] for c in calls if c[:3] == ["gh", "issue", "comment"]], ["241"])

    def test_cron_failure_recurrence_after_recovery_files_new_issue(self):
        issue = self._open_cron_issue(
            241, "sync step failed",
            last_marker="Scheduler health recovery: finance-portfolio-sync 2026-12-19")
        result, calls, bodies = self._publish_with_open_issues([issue], detail="sync step failed")
        self.assertEqual(result["status"], "verified")
        self.assertFalse([c for c in calls if c[:3] == ["gh", "issue", "comment"]])
        self.assertIn("Recurrence after recovery on open #241", bodies["create"])

    def test_cron_failure_empty_signature_files_new_issue(self):
        result, calls, _ = self._publish_with_open_issues(
            [self._open_cron_issue(241, "sync step failed")], detail="---")
        self.assertEqual(result["status"], "verified")
        self.assertFalse([c for c in calls if c[:3] == ["gh", "issue", "comment"]])

    def test_cron_failure_legacy_issue_without_markers_still_matches(self):
        issue = self._open_cron_issue(241, "sync step failed", last_marker="", legacy=True)
        result, calls, _ = self._publish_with_open_issues([issue], detail="sync step failed")
        self.assertEqual(result["status"], "duplicate")
        self.assertEqual([c[3] for c in calls if c[:3] == ["gh", "issue", "comment"]], ["241"])

    def test_cron_failure_files_new_when_only_other_failures_open(self):
        result, calls, _ = self._publish_with_open_issues([
            self._open_cron_issue(5, "sync step failed",
                                  title="[cron] finance-portfolio-sync: delivery_failed"),
        ])
        self.assertEqual(result["status"], "verified")
        self.assertFalse([c for c in calls if c[:3] == ["gh", "issue", "comment"]])

    def test_cron_failure_duplicate_found_behind_ten_search_results(self):
        # friday-os#543: the duplicate search read only 10 open issues, so a
        # matching issue behind 10 same-search results was filed again.
        decoys = [self._open_cron_issue(100 + i, "other failure",
                                        title=f"[cron] other-job-{i}: execution_failed")
                  for i in range(10)]
        match = self._open_cron_issue(241, "2026-12-19T06:30:00+00:00 sync step failed")
        result, calls, _ = self._publish_with_open_issues(decoys + [match])
        self.assertEqual(result["status"], "duplicate")
        self.assertEqual(result["issues"][0]["number"], 241)
        self.assertEqual([c[3] for c in calls if c[:3] == ["gh", "issue", "comment"]], ["241"])
        self.assertFalse([c for c in calls if c[:3] == ["gh", "issue", "create"]])
        list_call = next(c for c in calls if c[:3] == ["gh", "issue", "list"])
        self.assertEqual(list_call[list_call.index("--limit") + 1], "1000")
        self.assertIn('select(.title == "[cron] finance-portfolio-sync: execution_failed")',
                      list_call[list_call.index("--jq") + 1])

    def test_cron_failure_duplicate_found_among_many_exact_title_issues(self):
        # Review PR #674: ~10 open exact-title issues with long multi-line
        # failures (33 hashes each) push the projected JSON past _run's
        # 12k stdout cap; truncation broke json.loads and every later
        # failure returned dedupe_check_failed instead of deduping.
        def long_detail(variant):
            return "\n".join(f"failure step {i} variant {variant}" for i in range(33))

        issues = [self._open_cron_issue(100 + i, long_detail(i)) for i in range(20)]
        issues.append(self._open_cron_issue(241, long_detail(99)))
        result, calls, _ = self._publish_with_open_issues(issues, detail=long_detail(99))
        self.assertEqual(result["status"], "duplicate")
        self.assertEqual(result["issues"][0]["number"], 241)
        self.assertEqual([c[3] for c in calls if c[:3] == ["gh", "issue", "comment"]], ["241"])
        self.assertFalse([c for c in calls if c[:3] == ["gh", "issue", "create"]])

    def test_cron_failure_all_digit_overflow_signature_not_blocked(self):
        # friday-os#543: >32 distinct detail lines adds a synthetic
        # overflow:<12 hex> signature line; all-digit hex in the new-detail
        # header tripped the sensitive-data filter and blocked publishing.
        detail = overflow = None
        for nonce in range(10000):
            candidate = "\n".join([f"failure line {i}" for i in range(33)]
                                  + [f"tail variant {nonce}"])
            lines = [line for line in triage._detail_signature(candidate)
                     if re.fullmatch(r"overflow:[0-9a-f]{12}", line)]
            if lines and lines[0].split(":")[1].isdigit():
                detail, overflow = candidate, lines[0]
                break
        self.assertIsNotNone(detail)
        result, _, bodies = self._publish_with_open_issues(
            [self._open_cron_issue(241, "other failure")], detail=detail)
        self.assertEqual(result["status"], "verified")
        self.assertIn("overflow detail changed", bodies["create"])
        self.assertNotIn(overflow, bodies["create"])

    @unittest.skipUnless(shutil.which("jq"), "jq not installed")
    def test_cron_issue_jq_projection_runs_in_real_jq(self):
        # The fake gh above simulates the projection; run it in real jq so
        # scan/marker semantics cannot drift from gh's gojq unnoticed.
        title = "[cron] finance-portfolio-sync: execution_failed"
        body = ("- Detail: sync step failed\n\nScheduler health finding ID: `abc`\n"
                "Scheduler health episode: " + "a" * 32 + " 2026-12-19\n"
                'Scheduler health signature: ["sabc123"]\n')
        issues = [
            {"number": 1, "title": "[cron] other-job: execution_failed", "url": "u1",
             "body": body, "comments": []},
            {"number": 241, "title": title, "url": "u241", "body": body,
             "comments": [{"body": "Scheduler health episode: " + "b" * 32 + " 2026-12-20"}]},
        ]
        for program, expected in ((triage._cron_issue_jq(title), [241]),
                                  (triage._CRON_RECOVERY_JQ, [1, 241])):
            result = subprocess.run(["jq", "-c", program], input=json.dumps(issues),
                                    capture_output=True, text=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual([issue["number"] for issue in json.loads(result.stdout)], expected)
        projected = json.loads(subprocess.run(
            ["jq", "-c", triage._cron_issue_jq(title)], input=json.dumps(issues),
            capture_output=True, text=True, timeout=10).stdout)[0]
        self.assertEqual(projected["episode_count"], 2)
        self.assertEqual(projected["hashes"], ["sabc123"])
        self.assertTrue(projected["last_episode"].endswith("2026-12-20"))

    def test_cron_failure_reports_failed_comment_and_failed_dedupe_fetch(self):
        result, _, _ = self._publish_with_open_issues(
            [self._open_cron_issue(241, "sync step failed")], detail="sync step failed", comment_ok=False)
        self.assertEqual(result, {"status": "publish_failed", "detail": "boom"})
        result, calls, _ = self._publish_with_open_issues([], list_ok=False)
        self.assertEqual(result["status"], "dedupe_check_failed")
        self.assertFalse([c for c in calls if c[2] in ("comment", "create")])

    def test_detail_signature_normalizes_volatile_but_keeps_codes(self):
        self.assertEqual(triage._detail_signature("ticker heartbeat is 301 seconds old"),
                         triage._detail_signature("ticker heartbeat is 90000 seconds old"))
        self.assertNotEqual(triage._detail_signature("request failed status: 401"),
                            triage._detail_signature("request failed status: 500"))
        self.assertNotEqual(triage._detail_signature("HTTP/1.1 401 error"),
                            triage._detail_signature("HTTP/1.1 500 error"))
        # Decimal/version numbers are material detail, not volatile counts;
        # a decimal duration still normalizes away.
        self.assertNotEqual(
            triage._detail_signature("request failed for API version 1.2"),
            triage._detail_signature("request failed for API version 1.3"))
        self.assertEqual(
            triage._detail_signature("request failed after 1.23 seconds"),
            triage._detail_signature("request failed after 4.56 seconds"))
        # Same endpoint, volatile query only: still a duplicate. Query
        # ordering is not material; every other key/value is verbatim.
        self.assertEqual(
            triage._detail_signature("request failed https://example.com/api/prices?ts=1"),
            triage._detail_signature("request failed https://example.com/api/prices?ts=2"))
        self.assertEqual(
            triage._detail_signature(
                "request failed https://example.com/api?status=500&request_id=abcdef0123456789&token=aaa111"),
            triage._detail_signature(
                "request failed https://example.com/api?token=bbb222&status=500&request_id=0123456789abcdef"))
        self.assertNotEqual(
            triage._detail_signature("request failed https://example.com/api?status=401"),
            triage._detail_signature("request failed https://example.com/api?status=500"))
        self.assertNotEqual(
            triage._detail_signature("request failed https://example.com/api?tenant=abcdef0123456789"),
            triage._detail_signature("request failed https://example.com/api?tenant=0123456789abcdef"))
        self.assertNotEqual(
            triage._detail_signature("request failed https://example.com/api#shard-2"),
            triage._detail_signature("request failed https://example.com/api#shard-7"))
        # Only a clearly volatile label makes an identifier volatile;
        # unlabelled, bare-id and tenant/customer/shard ids stay verbatim.
        for label in ("request_id", "trace_id", "correlation-id", "session_id",
                      "run_id", "execution_id", "x-request-id"):
            self.assertEqual(
                triage._detail_signature(f"request failed {label}=abcdef0123456789"),
                triage._detail_signature(f"request failed {label}=0123456789abcdef"), label)
        for detail in ("request failed abcdef0123456789",
                       "request failed id abcdef0123456789",
                       "request failed tenant_id=abcdef0123456789",
                       "request failed customer_id=abcdef0123456789"):
            self.assertNotEqual(
                triage._detail_signature(detail),
                triage._detail_signature(detail.replace("abcdef0123456789", "0123456789abcdef")), detail)
        self.assertNotEqual(triage._detail_signature(f"shard {'3' * 16} unavailable"),
                            triage._detail_signature(f"shard {'3' * 15}4 unavailable"))
        # A letter-bearing hex shard id is material detail too, unlike a
        # volatile request id (friday-os#518).
        self.assertNotEqual(
            triage._detail_signature("database shard abcdef0123456789 unavailable"),
            triage._detail_signature("database shard 0123456789abcdef unavailable"))
        # A bare volatile label does not swallow a following state word,
        # and a loose id label still dedupes a digit-bearing value.
        self.assertNotEqual(triage._detail_signature("session unavailable"),
                            triage._detail_signature("session terminated"))
        self.assertNotEqual(
            triage._detail_signature("request failed https://example.com/api?session=expired"),
            triage._detail_signature("request failed https://example.com/api?session=revoked"))
        self.assertEqual(triage._detail_signature("request failed run_id abc123"),
                         triage._detail_signature("request failed run_id def456"))
        hashes = triage._signature_hashes(["123456789012"])
        self.assertTrue(all(h.startswith("s") for h in hashes))
        self.assertIsNone(triage._SECRET_RE.search(json.dumps(hashes)))
        long_detail = "\n".join(f"step{i}: error {'x' * 60}" for i in range(30))
        self.assertLessEqual(len(triage._detail_signature(long_detail)), 33)

    def _health_with_open_cron_issues(self, open_issues, *, status="completed", error=None,
                                      finished_at="2026-12-20T06:32:00+00:00"):
        now = dt.datetime(2026, 12, 20, 10, 30, tzinfo=dt.timezone.utc)
        calls, bodies = [], []
        def fake_run(args, **kwargs):
            calls.append(args)
            if args[:3] == ["gh", "issue", "list"]:
                return {"ok": True, "returncode": 0, "stdout": json.dumps(open_issues), "stderr": ""}
            if args[:3] == ["gh", "issue", "comment"]:
                bodies.append(Path(args[args.index("--body-file") + 1]).read_text(encoding="utf-8"))
                return {"ok": True, "returncode": 0, "stdout": "", "stderr": ""}
            raise AssertionError(args)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "jobs.json").write_text(json.dumps({"jobs": [{
                "id": "job-1", "name": "finance-portfolio-sync", "enabled": True,
                "schedule": {"kind": "cron", "expr": "30 14 * * *"},
                "last_status": "ok" if status == "completed" and not error else "error",
                "next_run_at": "2026-12-21T06:30:00+00:00",
            }]}), encoding="utf-8")
            (root / "ticker_heartbeat").write_text(str(now.timestamp()), encoding="utf-8")
            db = sqlite3.connect(root / "executions.db")
            db.execute("CREATE TABLE executions (job_id TEXT, status TEXT, claimed_at TEXT, finished_at TEXT, error TEXT, delivery_outcome TEXT, scheduled_instant TEXT)")
            db.execute("INSERT INTO executions VALUES (?, ?, ?, ?, ?, ?, ?)", (
                "job-1", status, "2026-12-20T06:30:00+00:00", finished_at, error, "delivered",
                "2026-12-20T06:30:00+00:00"))
            db.commit()
            db.close()
            with patch.object(triage, "_CRON_ROOT", root), patch.object(triage, "_now", return_value=now), \
                    patch.object(triage, "_run", side_effect=fake_run):
                result = triage._cron_health({})
        return result, calls, bodies

    def test_cron_recovery_commented_once_per_episode(self):
        issue = {"number": 241, "title": "[cron] finance-portfolio-sync: execution_failed",
                 "last_marker": "Scheduler health episode: " + "a" * 32 + " 2026-12-19"}
        result, calls, bodies = self._health_with_open_cron_issues([issue])
        self.assertEqual(result["status"], "healthy")
        self.assertEqual([c[3] for c in calls if c[:3] == ["gh", "issue", "comment"]], ["241"])
        self.assertIn("Recovered: finance-portfolio-sync succeeded", bodies[0])
        self.assertIn("Scheduler health recovery: finance-portfolio-sync 2026-12-19", bodies[0])
        recovered = dict(issue, last_marker="Scheduler health recovery: finance-portfolio-sync 2026-12-19")
        _, calls, _ = self._health_with_open_cron_issues([recovered])
        self.assertFalse([c for c in calls if c[:3] == ["gh", "issue", "comment"]])

    def test_cron_recovery_not_claimed_for_success_before_the_failure(self):
        # Review friday-os#518: success at 06:32, failure episode observed
        # later that day; the earlier success is not a recovery.
        issue = {"number": 241, "title": "[cron] finance-portfolio-sync: invocation_overdue",
                 "last_marker": "Scheduler health episode: " + "a" * 32 + " 2026-12-20T09:00:00+00:00"}
        result, calls, _ = self._health_with_open_cron_issues([issue])
        self.assertFalse([c for c in calls if c[:3] == ["gh", "issue", "comment"]])

    def test_cron_recovery_not_claimed_while_still_failing(self):
        issue = {"number": 241, "title": "[cron] finance-portfolio-sync: execution_failed",
                 "last_marker": "Scheduler health episode: " + "a" * 32 + " 2026-12-19"}
        result, calls, _ = self._health_with_open_cron_issues(
            [issue], status="failed", error="sync step failed")
        self.assertEqual(result["status"], "degraded")
        self.assertFalse([c for c in calls if c[:3] == ["gh", "issue", "comment"]])

    def test_secret_filter_ignores_ordinary_words_starting_with_keywords(self):
        for text in (
            "wiki-finance-refresh failed",
            "ask the accountant to retry",
            "membership renewal due",
            "customer-facing page",
            "see reference the lemons",
        ):
            self.assertIsNone(triage._SECRET_RE.search(text), text)
        for text in ("account 4605", "member number 12345678", "acct_id=SG-4821", "ref: ABCDEF",
                     "accountNumber=ABCDEF", "refId: ABCDEF", "memberNo=ABCDEF"):
            self.assertIsNotNone(triage._SECRET_RE.search(text), text)

    def test_clean_collection_is_persisted_for_a_later_plugin_process(self):
        snapshot = {
            "component": "hermes",
            "container_images": [{"image_id": "sha256:" + "b" * 64, "revision": "a" * 40}],
            "collection_errors": [],
            "truncated": False,
        }
        with tempfile.TemporaryDirectory() as tmp:
            state_root = Path(tmp) / "state"
            snapshot_root = Path(tmp) / "snapshots"
            snapshot_root.mkdir()
            (snapshot_root / "hermes.json").write_text(json.dumps(snapshot), encoding="utf-8")
            with patch.object(triage, "_STATE_ROOT", state_root), patch.object(triage, "_SNAPSHOT_ROOT", snapshot_root):
                with patch.object(triage, "_run", return_value={"ok": True, "stdout": "", "stderr": ""}):
                    result = triage._collect({"component": "hermes"})
                collection_id = result["collection_id"]
                triage._SNAPSHOTS.clear()
                self.assertEqual(triage._load_record("collections", collection_id)["component"], "hermes")

    def test_reproduction_requires_the_exact_collection_id(self):
        revision = "a" * 40
        image_id = "sha256:" + "b" * 64
        triage._SNAPSHOTS["collection-clean"] = {
            "component": "hermes",
            "container_images": [{"image_id": image_id, "revision": revision}],
        }
        with patch.object(triage, "_run") as run:
            result = triage._reproduce({
                "component": "hermes", "collection_id": "collection-two",
                "revision": revision, "command": "true", "fixture": "", "expected_exit_code": 0,
            })
        self.assertEqual(result["status"], "blocked")
        run.assert_not_called()

    def test_trivial_exit_with_model_chosen_code_is_not_reproduction_evidence(self):
        revision = "a" * 40
        triage._SNAPSHOTS["collection-clean"] = {
            "component": "hermes",
            "container_images": [{"image_id": "sha256:" + "b" * 64, "revision": revision}],
        }
        def fake_run(args, **kwargs):
            if args[:3] == ["gh", "repo", "clone"]:
                Path(args[4]).mkdir()
                return {"ok": True, "returncode": 0, "stdout": "", "stderr": ""}
            if args[0] == "docker":
                return {"ok": False, "returncode": 2, "stdout": "", "stderr": ""}
            return {"ok": True, "returncode": 0, "stdout": "", "stderr": ""}
        with patch.object(triage, "_run", side_effect=fake_run):
            result = triage._reproduce({
                "component": "hermes", "collection_id": "collection-clean",
                "revision": revision, "command": "python -m unittest -v tests.test_regression", "fixture": "",
            })
        self.assertEqual(result["status"], "execution_failed")
        self.assertFalse(result["completed"])

    def test_reproducer_enforces_networkless_readonly_container_and_image_revision(self):
        revision = "a" * 40
        image_id = "sha256:" + "b" * 64
        triage._SNAPSHOTS["collection-clean"] = {
            "component": "hermes",
            "container_images": [
                {"image_id": "sha256:" + "c" * 64, "revision": "d" * 40},
                {"image_id": image_id, "revision": revision},
            ],
        }
        seen = []
        docker_inputs = []

        def fake_run(args, **kwargs):
            seen.append(args)
            if args[:3] == ["gh", "repo", "clone"]:
                Path(args[4]).mkdir()
                (Path(args[4]) / "src.py").write_text("fixed source", encoding="utf-8")
                return {"ok": True, "returncode": 0, "stdout": "", "stderr": ""}
            if args[0] == "docker":
                docker_inputs.append(kwargs.get("input_bytes"))
                if len(docker_inputs) == 1:
                    return {"ok": True, "returncode": 0, "stdout": "Ran 1 test in 0.01s\nOK\n", "stderr": ""}
                return {"ok": False, "returncode": 1, "stdout": "test_bug (tests.test_regression.TestCase.test_bug) ... FAIL\n\nFAIL: test_bug (tests.test_regression.TestCase.test_bug)\nRan 1 test in 0.01s\n\nFAILED (failures=1)\n", "stderr": ""}
            return {"ok": True, "returncode": 0, "stdout": "", "stderr": ""}

        with patch.object(triage, "_run", side_effect=fake_run):
            result = triage._reproduce({
                "component": "hermes", "collection_id": "collection-clean", "revision": revision,
                "command": "python -m unittest -v tests.test_regression",
                "fixture": "sanitized fixture",
            })

        self.assertEqual(result["status"], "executed")
        triage._PROOFS.clear()
        self.assertTrue(triage._load_record("proofs", result["reproduction_id"])["completed"])
        docker = next(args for args in seen if args[0] == "docker")
        self.assertIn("--network=none", docker)
        self.assertIn("--read-only", docker)
        self.assertIn("--cap-drop=ALL", docker)
        self.assertIn("--security-opt=no-new-privileges", docker)
        self.assertIn("--pids-limit=64", docker)
        self.assertIn(image_id, docker)
        self.assertIn("-i", docker)
        self.assertNotIn("--mount", docker)
        self.assertIn("/triage:rw,nosuid,nodev,size=64m,mode=1777", docker)
        self.assertIn(revision, result["revision"])
        self.assertTrue(any("ulimit -f 32768" in arg and "head -c 65536" in arg for arg in docker))
        with tarfile.open(fileobj=io.BytesIO(docker_inputs[1])) as archive:
            self.assertEqual(set(archive.getnames()), {"src.py", "fixture.txt"})
        self.assertNotIn("/var/run/docker.sock", " ".join(docker))

    def test_reproducer_blocks_wrong_revision_before_fetch_or_execution(self):
        triage._SNAPSHOTS["collection-clean"] = {
            "component": "hermes",
            "container_images": [{"image_id": "sha256:" + "b" * 64, "revision": "a" * 40}],
        }
        with patch.object(triage, "_run") as run:
            result = triage._reproduce({
                "component": "hermes", "collection_id": "collection-clean", "revision": "c" * 40,
                "command": "python -m unittest -v tests.test_regression", "fixture": "",
            })
        self.assertEqual(result["status"], "blocked")
        run.assert_not_called()

    def test_publication_does_not_authorize_from_persisted_proof(self):
        proof_id = "a" * 32
        proof = {
            "reproduction_id": proof_id, "component": "hermes", "completed": True,
            "revision": "a" * 40, "image_id": "sha256:" + "b" * 64,
            "command": "python -m unittest -v tests.test_regression", "stdout": "failure",
        }
        triage._persist_record("proofs", proof_id, proof)
        result = triage._publish({
            "component": "hermes", "reproduction_id": proof_id,
            "title": "Defect", "body": "Evidence",
        })
        self.assertEqual(result["status"], "blocked")

    def test_reproduction_requires_fixture_sensitive_regression(self):
        revision = "a" * 40
        triage._SNAPSHOTS["collection-clean"] = {
            "component": "hermes",
            "container_images": [{"image_id": "sha256:" + "b" * 64, "revision": revision}],
        }
        docker_calls = []
        def fake_run(args, **kwargs):
            if args[:3] == ["gh", "repo", "clone"]:
                Path(args[4]).mkdir()
                return {"ok": True, "returncode": 0, "stdout": "", "stderr": ""}
            if args[0] == "docker":
                docker_calls.append((args, kwargs.get("input_bytes")))
                if len(docker_calls) == 1:
                    return {"ok": True, "returncode": 0, "stdout": "Ran 1 test in 0.01s\nOK\n", "stderr": ""}
                return {"ok": False, "returncode": 1, "stdout": "FAIL: test_bug (tests.test_regression.TestCase.test_bug)\nRan 1 test in 0.01s\nFAILED (failures=1)\n", "stderr": ""}
            return {"ok": True, "returncode": 0, "stdout": "", "stderr": ""}
        with patch.object(triage, "_run", side_effect=fake_run):
            result = triage._reproduce({
                "component": "hermes", "collection_id": "collection-clean", "revision": revision,
                "command": "python -m unittest -v tests.test_regression", "fixture": "incident",
            })
        self.assertEqual(result["status"], "executed")
        self.assertTrue(result["completed"])
        self.assertEqual(len(docker_calls), 2)
        with tarfile.open(fileobj=io.BytesIO(docker_calls[0][1])) as archive:
            self.assertNotIn("fixture.txt", archive.getnames())
        with tarfile.open(fileobj=io.BytesIO(docker_calls[1][1])) as archive:
            self.assertIn("fixture.txt", archive.getnames())

    def test_publication_blocks_sensitive_content(self):
        triage._PROOFS["proof"] = {"component": "hermes", "completed": True}
        result = triage._publish({
            "component": "hermes", "reproduction_id": "proof",
            "title": "Defect", "body": "Authorization: Basic dXNlcjpwYXNz",
        })
        self.assertEqual(result["status"], "blocked")

    def test_publication_blocks_chat_and_notion_tokens(self):
        triage._PROOFS["proof"] = {"component": "hermes", "completed": True}
        with patch.object(triage, "_run") as run:
            for body in (
                "token 123456789:AAHdqTcvCH1vGWJxfSeofSAs0K5PALDsaw",
                "hook " + "https://hooks" + ".slack.com/services/T000/B000/XXXX",
                "key ntn_abc123def456789",
            ):
                result = triage._publish({
                    "component": "hermes", "reproduction_id": "proof",
                    "title": "Defect", "body": body,
                })
                self.assertEqual(result["status"], "blocked", body)
        run.assert_not_called()

    def test_publication_blocks_phone_and_short_account_identifiers(self):
        triage._PROOFS["proof"] = {
            "component": "hermes", "completed": True, "fixture_sensitive": True,
            "reproduction_id": "proof", "revision": "a" * 40,
            "image_id": "sha256:" + "b" * 64, "command": "python -m unittest -v tests.test_regression",
            "public_stdout": "FAIL: test_bug (tests.test_regression.TestCase.test_bug)\nRan 1 test in 0.01s\nFAILED (failures=1)",
        }
        with patch.object(triage, "_run") as run:
            for body in ("Contact +1-202-555-0123", "Contact 2025550123", "Contact 202/555/0123", "Contact (202)5550123", "Affected account 4605", "Affected account 123", "Affected member number 12345678", "acct_id=SG-4821", "cloud_secret_access_key=cloud-secret"):
                result = triage._publish({
                    "component": "hermes", "reproduction_id": "proof",
                    "title": "Defect", "body": body,
                })
                self.assertEqual(result["status"], "blocked")
        run.assert_not_called()

    def test_publication_rechecks_duplicate_and_verifies_created_issue(self):
        triage._PROOFS["proof"] = {
            "component": "hermes", "completed": True, "fixture_sensitive": True, "reproduction_id": "proof",
            "revision": "a" * 40, "image_id": "sha256:" + "b" * 64,
            "command": "python -m unittest -v tests.test_regression", "stdout": "test_bug (...) ... FAIL\nRan 1 test in 0.01s\nFAILED (failures=1)",
            "public_stdout": "FAIL: test_bug (tests.test_regression.TestCase.test_bug)\nRan 1 test in 0.01s\nFAILED (failures=1)",
        }
        url = "https://github.com/darrencjh8/friday-os/issues/812"
        issue_body = (
            "Sanitized evidence\n\nReproduction evidence ID: `proof` (revision `" + "a" * 40
            + "`, image `sha256:" + "b" * 64 + "`).\n\n"
            "Reproducer command: `python -m unittest -v tests.test_regression`\n\n"
            "```text\n" + "FAIL: test_bug (tests.test_regression.TestCase.test_bug)\nRan 1 test in 0.01s\nFAILED (failures=1)" + "\n```"
            "\n\nCode repository: `darrencjh8/friday`"
        )
        responses = [
            {"ok": True, "returncode": 0, "stdout": "[]", "stderr": ""},
            {"ok": True, "returncode": 0, "stdout": "[]", "stderr": ""},
            {"ok": True, "returncode": 0, "stdout": url + "\n", "stderr": ""},
            {"ok": True, "returncode": 0, "stdout": json.dumps({
                "number": 812, "title": "Defect", "body": issue_body, "url": url,
            }), "stderr": ""},
        ]
        with patch.object(triage, "_run", side_effect=responses) as run:
            result = triage._publish({
                "component": "hermes", "reproduction_id": "proof",
                "title": "Defect", "body": "Sanitized evidence",
            })
        self.assertEqual(result, {
            "status": "verified", "repository": "darrencjh8/friday-os",
            "number": 812, "url": url,
        })
        create = run.call_args_list[2].args[0]
        self.assertEqual(create[:5], ["gh", "issue", "create", "--repo", "darrencjh8/friday-os"])
        self.assertEqual(create[-4:], ["--label", "agent:muse", "--label", "status:ready"])
        self.assertEqual(run.call_args_list[3].args[0][:3], ["gh", "issue", "view"])

    def test_publication_stops_on_exact_title_duplicate(self):
        triage._PROOFS["proof"] = {
            "component": "hermes", "completed": True, "fixture_sensitive": True, "reproduction_id": "proof",
            "revision": "a" * 40, "image_id": "sha256:" + "b" * 64,
            "command": "python -m unittest -v tests.test_regression", "stdout": "Failure test output",
        }
        responses = [
            {"ok": True, "stdout": "[]", "stderr": ""},
            {"ok": True, "stdout": '[{"number":3,"title":"Defect"}]', "stderr": ""},
        ]
        with patch.object(triage, "_run", side_effect=responses) as run:
            result = triage._publish({
                "component": "hermes", "reproduction_id": "proof",
                "title": "Defect", "body": "Sanitized evidence",
            })
        self.assertEqual(result["status"], "duplicate")
        self.assertEqual(run.call_count, 2)


class MainRepoOverrideTest(unittest.TestCase):
    """The repo is moving; TRIAGE_MAIN_REPO retargets every in-repo component."""

    def _load(self, env):
        with patch.dict("os.environ", env, clear=False):
            s = importlib.util.spec_from_file_location("triage_override", PLUGIN_PATH)
            mod = importlib.util.module_from_spec(s)
            s.loader.exec_module(mod)
        return mod

    def test_env_override_retargets_main_components(self):
        mod = self._load({"TRIAGE_MAIN_REPO": "darrencjh8/friday"})
        for comp in ("hermes", "expense-tracker", "portfolio-tracker", "actual-api"):
            self.assertEqual(mod._COMPONENT_REPOS[comp], "darrencjh8/friday")
        self.assertEqual(mod._COMPONENT_REPOS["codex-router"], "darrencjh8/codex-router")
        self.assertEqual(mod._MAIN_REPO, "darrencjh8/friday")

    def test_default_without_env(self):
        mod = self._load({"TRIAGE_MAIN_REPO": ""})
        self.assertEqual(mod._MAIN_REPO, "darrencjh8/friday")


class ActualApiCoverageTest(unittest.TestCase):
    """#740: actual-api is a production service, so triage must cover it."""

    def test_actual_api_routes_to_this_repo(self):
        self.assertEqual(triage._COMPONENT_REPOS["actual-api"], "darrencjh8/friday")
        self.assertIn("actual-api", triage._COMPONENTS)

    def test_collector_and_seed_prompt_list_actual_api(self):
        collect = (PLUGIN_PATH.parents[2] / "scripts/log-issue-triage-collect.py").read_text(encoding="utf-8")
        self.assertRegex(collect, r"ALLOWED_COMPONENTS = \{[^}]*\"actual-api\"")
        seed = (PLUGIN_PATH.parents[2] / "50-seed-defaults").read_text(encoding="utf-8")
        self.assertIn("expense-tracker/portfolio-tracker/actual-api code is `darrencjh8/friday`", seed)
        self.assertIn("File every issue in the private `darrencjh8/friday-os`", seed)


if __name__ == "__main__":
    unittest.main()
