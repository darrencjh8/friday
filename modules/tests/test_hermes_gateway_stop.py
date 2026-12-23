"""Issue #107: a deploy must stop the gateways before it recreates hermes.

Stopping the container leaves s6 to reach the gateways last, and deploys that
recorded no SIGTERM were killed at Docker's 60 s limit. Stopping the supervised
services first gives each gateway its own SIGTERM and its own grace period.
"""

import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest

MODULES = Path(__file__).parents[1]
DEPLOY = MODULES / "deploy.sh"
HELPER = MODULES / "hermes" / "scripts" / "deploy-gateway-stop.sh"


def run_helper(function, docker_exit=0):
    """Run one helper function under `set -e` with docker stubbed, returning (exit, docker args)."""
    with tempfile.TemporaryDirectory() as tmp:
        log = Path(tmp) / "docker.log"
        stub = Path(tmp) / "docker"
        stub.write_text(f'#!/bin/sh\nprintf "%s\\n" "$*" >> "{log}"\nexit {docker_exit}\n')
        stub.chmod(0o755)
        result = subprocess.run(
            ["bash", "-c", f'set -euo pipefail; . "{HELPER}"; {function}'],
            env={**os.environ, "PATH": f"{tmp}:{os.environ['PATH']}"},
        )
        return result.returncode, log.read_text() if log.exists() else ""


def run_wait(answers, **env):
    """Run wait_for_hermes_jobs with docker answering one line per poll, then "" for good.

    An answer of "FAIL" makes that docker call fail. Returns (exit, polls, output)."""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "answers").write_text("".join(f"{a}\n" for a in answers))
        stub = root / "docker"
        stub.write_text(f"""#!/bin/sh
echo poll >> "{root}/polls"
line=$(sed -n "$(wc -l < "{root}/polls")p" "{root}/answers")
[ "$line" = FAIL ] && exit 1
printf '%s' "$line"
""")
        stub.chmod(0o755)
        result = subprocess.run(
            ["bash", "-c", f'set -euo pipefail; . "{HELPER}"; wait_for_hermes_jobs'],
            env={**os.environ, "HERMES_JOB_POLL_SECONDS": "0", "PATH": f"{tmp}:{os.environ['PATH']}", **env},
            capture_output=True, text=True, timeout=30,
        )
        polls = (root / "polls").read_text().count("poll") if (root / "polls").exists() else 0
        return result.returncode, polls, result.stdout + result.stderr


class WaitForJobsTests(unittest.TestCase):
    """A restart fails every scheduled job that is running, so a deploy waits for them first."""

    def test_waits_until_no_job_runs(self):
        code, polls, out = run_wait(["wiki-refresh", "wiki-refresh"])
        self.assertEqual((code, polls), (0, 3))
        self.assertEqual(out.count("wiki-refresh"), 1)

    def test_an_idle_hermes_is_not_waited_for(self):
        self.assertEqual(run_wait([]), (0, 1, ""))

    def test_gives_up_at_the_limit(self):
        code, polls, out = run_wait(["stuck"] * 5, HERMES_JOB_WAIT_SECONDS="0")
        self.assertEqual((code, polls), (0, 1))
        self.assertIn("still running", out)

    def test_a_missing_container_does_not_block_the_deploy(self):
        code, polls, out = run_wait(["FAIL"])
        self.assertEqual((code, polls), (0, 1))
        self.assertIn("could not read the running jobs", out)

    def test_a_forced_deploy_does_not_wait(self):
        self.assertEqual(run_wait(["wiki-refresh"], FORCE_ALL="true")[:2], (0, 0))

    def test_reads_the_running_jobs_from_the_executions_database(self):
        """Run the real query, with the container's paths moved to a fixture."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = sqlite3.connect(root / "executions.db")
            db.execute("create table executions (job_id text, status text)")
            db.executemany("insert into executions values (?, ?)",
                           [("a", "completed"), ("b", "running"), ("c", "claimed"), ("d", "failed")])
            db.commit()
            db.close()
            stub = root / "docker"  # exec -u hermes hermes python3 -c <code>
            stub.write_text(f"""#!/bin/sh
"{sys.executable}" -c "$(printf '%s' "$7" | sed 's#/opt/data/cron#{root}#')"
""")
            stub.chmod(0o755)
            result = subprocess.run(
                ["bash", "-c", f'set -euo pipefail; . "{HELPER}"; wait_for_hermes_jobs'],
                env={**os.environ, "HERMES_JOB_WAIT_SECONDS": "0", "PATH": f"{tmp}:{os.environ['PATH']}"},
                capture_output=True, text=True, timeout=30)
            self.assertIn("b c", result.stdout)
            self.assertNotIn("a b", result.stdout)

    def test_waits_for_chats_that_just_started(self):
        """A stopped chat leaves its record behind, so an old one must not hold a deploy."""
        now = time.time()
        records = [
            {"platform": "dots", "state": "inflight", "created_at": now - 60},
            {"platform": "slack", "state": "resending", "created_at": now - 60},
            {"platform": "telegram", "state": "inflight", "created_at": now - 7200},
            {"platform": "api_server", "state": "interrupted", "created_at": now - 60},
        ]
        for content, expected in ((json.dumps(records), "chat:dots chat:slack\n"), ("not json", ""), (None, "")):
            with self.subTest(content=content), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                db = sqlite3.connect(root / "executions.db")
                db.execute("create table executions (job_id text, status text)")
                db.close()
                if content is not None:
                    (root / "pending-resend.json").write_text(content)
                stub = root / "docker"
                stub.write_text(f"""#!/bin/sh
"{sys.executable}" -c "$(printf '%s' "$7" | sed 's#/opt/data/cron#{root}#; s#/opt/data/pending#{root}/pending#')"
""")
                stub.chmod(0o755)
                result = subprocess.run(
                    ["bash", "-c", f'set -euo pipefail; . "{HELPER}"; wait_for_hermes_jobs'],
                    env={**os.environ, "HERMES_JOB_WAIT_SECONDS": "0", "PATH": f"{tmp}:{os.environ['PATH']}"},
                    capture_output=True, text=True, timeout=30)
                self.assertEqual(result.stderr, "")
                self.assertTrue(result.stdout.endswith(expected) if expected else result.stdout == "", result.stdout)

    def test_deploy_waits_before_it_stops_the_gateways(self):
        text = DEPLOY.read_text()
        self.assertIn("  wait_for_hermes_jobs\n  stop_hermes_gateways\n", text)


class GatewayStopHelperTests(unittest.TestCase):
    def test_stop_waits_for_every_gateway_to_finish(self):
        _, calls = run_helper("stop_hermes_gateways")
        self.assertIn("exec hermes", calls)
        self.assertIn("/run/hermes-service/gateway-*", calls)
        self.assertIn("-wD -T 45000 -d", calls)

    def test_start_brings_the_gateways_back(self):
        _, calls = run_helper("start_hermes_gateways")
        self.assertIn("/run/hermes-service/gateway-*", calls)
        self.assertIn("-u ", calls)

    def test_start_leaves_a_disabled_gateway_down(self):
        """A started code-reviewer gateway takes the profile lock and keeps the main one from starting."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("gateway-default", "gateway-code-reviewer"):
                (root / "slots" / name).mkdir(parents=True)
            (root / "slots/gateway-code-reviewer/down").touch()
            svc = root / "svc"
            svc.write_text(f'#!/bin/sh\necho "$*" >> "{root}/started"\n')
            svc.chmod(0o755)
            stub = root / "docker"  # runs the container script here, on the fake slots
            stub.write_text(f"""#!/bin/sh
sh -c "$(printf '%s' "$5" | sed 's#/run/hermes-service#{root}/slots#; s#/package/admin/s6/command/s6-svc#{svc}#')"
""")
            stub.chmod(0o755)
            subprocess.run(["bash", "-c", f'set -euo pipefail; . "{HELPER}"; start_hermes_gateways'],
                           env={**os.environ, "PATH": f"{tmp}:{os.environ['PATH']}"}, check=True)
            self.assertEqual(f"-u {root}/slots/gateway-default\n", (root / "started").read_text())

    def test_a_missing_container_does_not_abort_the_deploy(self):
        for function in ("stop_hermes_gateways", "start_hermes_gateways"):
            with self.subTest(function=function):
                code, _ = run_helper(function, docker_exit=1)
                self.assertEqual(0, code)


class DeployOrderTests(unittest.TestCase):
    def setUp(self):
        self.script = DEPLOY.read_text(encoding="utf-8")

    def test_gateways_stop_before_the_container_does(self):
        stop = self.script.index("  stop_hermes_gateways\n")
        self.assertLess(stop, self.script.index("docker stop hermes modules-portfolio-tracker-1"))
        self.assertLess(stop, self.script.index("--force-recreate $UP_TARGETS"))

    def test_gateways_come_back_when_up_leaves_the_container_alone(self):
        """Compose keeps a container whose image did not change, so nothing else restarts them."""
        start = self.script.index("  start_hermes_gateways\n")
        self.assertGreater(start, self.script.index("--remove-orphans $UP_TARGETS"))
        self.assertLess(start, self.script.index("# ---- health checks ----"))

    def test_a_failed_up_still_brings_gateways_back_and_fails_the_deploy(self):
        """Under `set -e` a bare failing `up` would exit before the gateways come back."""
        self.assertIn("--force-recreate $UP_TARGETS || up_status=$?", self.script)
        self.assertIn("--remove-orphans $UP_TARGETS || up_status=$?", self.script)
        self.assertLess(
            self.script.index("  start_hermes_gateways\n"),
            self.script.index('exit "$up_status"'),
        )


if __name__ == "__main__":
    unittest.main()
