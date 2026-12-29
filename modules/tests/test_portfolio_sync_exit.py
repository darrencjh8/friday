"""portfolio-sync.sh runs as a no_agent cron that Hermes judges by exit code alone (#81),
so a failed balance-sync target must fail the run."""

from __future__ import annotations

import datetime
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "hermes" / "scripts" / "portfolio-sync.sh"


def run_sync(body: dict, **extra) -> tuple:
    """Run the script against a stubbed curl serving `body`; return (exit code, stdout)."""
    with tempfile.TemporaryDirectory() as tmp:
        Path(tmp, "body").write_text(json.dumps(body))
        curl = Path(tmp, "curl")
        curl.write_text('#!/bin/sh\ncat "$(dirname "$0")/body"; printf "\\n200"\n')
        curl.chmod(0o755)
        env = {**os.environ, "PATH": f"{tmp}:{os.environ['PATH']}", "PRICE_MISSES_FILE": f"{tmp}/misses", **extra}
        proc = subprocess.run(["bash", str(SCRIPT)], env=env, capture_output=True, text=True)
        return proc.returncode, proc.stdout


class PortfolioSyncExitTest(unittest.TestCase):
    def test_failed_target_exits_nonzero(self) -> None:
        body = {"sync_targets": [{"name": "Emergency Funds - MYR", "status": "error", "delta": 0}],
                "pull": {"status": "ok", "detail": "downloaded"}, "push": {"status": "ok", "detail": "uploaded"}}
        self.assertNotEqual(run_sync(body)[0], 0)

    def test_1003_skipped_flex_pull_prints_skipped_and_exits_zero(self) -> None:
        # IBKR 1003 (statement not available) is skipped, not failed: the run
        # exits 0 but still leaves one line in the daily summary.
        error = "IBKR Flex error 1003: Statement is not available."
        body = {**HEALTHY, "flex_pull": {"success": False, "skipped": True, "error": error}}
        code, out = run_sync(body)
        self.assertEqual(code, 0)
        self.assertIn(f"  flex_pull: skipped ({error})", out.splitlines())

    def test_cash_check_is_printed_and_a_gap_does_not_fail_the_run(self) -> None:
        check = {"currency": "USD", "date": "2026-06-17", "broker": 100.0, "recorded": 101.0}
        body = {**HEALTHY, "flex_import": {"status": "ok", "trades_imported": 1, "cash_checks": [
            check, {**check, "currency": "SGD", "recorded": 100.03}]}}
        code, out = run_sync(body)
        self.assertEqual(code, 0)
        self.assertIn("  USD cash on 2026-06-17: 101.00, IBKR has 100.00 (gap +1.00)", out.splitlines())
        self.assertIn("  SGD cash on 2026-06-17: 100.03, matches IBKR", out.splitlines())

    def test_not_configured_flex_pull_stays_silent(self) -> None:
        body = {**HEALTHY, "flex_pull": {"success": False, "skipped": True, "error": "Not configured"}}
        code, out = run_sync(body)
        self.assertEqual(code, 0)
        self.assertNotIn("flex_pull", out)


EXPIRED = {"pull": {"status": "error", "detail": "Token HTTP 400: invalid_grant AADSTS70000"},
           "push": {"status": "ok", "detail": "uploaded"}}
HEALTHY = {"pull": {"status": "ok", "detail": "downloaded"}, "push": {"status": "ok", "detail": "uploaded"}}


def run_relogin(bodies: list, login_ok: bool = True) -> tuple:
    """Serve `bodies` to successive curl calls; return (exit code, login runs, curl calls)."""
    with tempfile.TemporaryDirectory() as tmp:
        for i, body in enumerate(bodies):
            Path(tmp, f"body{i}").write_text(json.dumps(body))
        curl = Path(tmp, "curl")
        curl.write_text('#!/bin/sh\nd=$(dirname "$0"); echo x >> "$d/calls"\n'
                        'cat "$d/body$(($(wc -l < "$d/calls") - 1))"; printf "\\n200"\n')
        login = Path(tmp, "login")
        login.write_text(f'#!/bin/sh\necho x >> "$(dirname "$0")/logins"\nexit {0 if login_ok else 1}\n')
        curl.chmod(0o755)
        login.chmod(0o755)
        env = {**os.environ, "PATH": f"{tmp}:{os.environ['PATH']}", "ONEDRIVE_LOGIN": str(login)}
        code = subprocess.run(["bash", str(SCRIPT)], env=env, capture_output=True).returncode
        count = lambda name: len(Path(tmp, name).read_text().split()) if Path(tmp, name).exists() else 0
        return code, count("logins"), count("calls")


class MissingPriceTest(unittest.TestCase):
    """One price missing for a day or two is a warning; for longer, or everywhere, a failure."""

    ONE = ["RON/USD: Kraken --> [bad pair]"]

    def run_prices(self, errors, state=None, updated=5):
        with tempfile.TemporaryDirectory() as tmp:
            store = Path(tmp, "misses.json")
            if state is not None:
                store.write_text(state if isinstance(state, str) else json.dumps(state))
            body = {**HEALTHY, "price_update": {"status": "partial" if errors else "ok",
                                                "updated_securities": updated, "errors": errors}}
            code, out = run_sync(body, PRICE_MISSES_FILE=str(store))
            return code, out, json.loads(store.read_text())

    @staticmethod
    def days_ago(n):
        return (datetime.date.today() - datetime.timedelta(days=n)).isoformat()

    def test_a_new_miss_warns_and_is_remembered(self) -> None:
        code, out, state = self.run_prices(self.ONE)
        self.assertEqual(code, 0)
        self.assertIn("price_update: warning (1 security failed to update - RON/USD", out)
        self.assertEqual(state, {"RON/USD": self.days_ago(0)})

    def test_a_miss_on_the_third_day_fails(self) -> None:
        code, out, state = self.run_prices(self.ONE, {"RON/USD": self.days_ago(3)})
        self.assertEqual(code, 1)
        self.assertIn("price_update: error (", out)
        self.assertEqual(state, {"RON/USD": self.days_ago(3)})

    def test_a_price_that_came_back_is_forgotten(self) -> None:
        self.assertEqual(self.run_prices([], {"RON/USD": self.days_ago(2)})[2], {})

    def test_another_missing_price_starts_its_own_count(self) -> None:
        code, _, state = self.run_prices(self.ONE, {"OLD": self.days_ago(9)})
        self.assertEqual((code, state), (0, {"RON/USD": self.days_ago(0)}))

    def test_no_price_updated_at_all_fails_at_once(self) -> None:
        self.assertEqual(self.run_prices(self.ONE, updated=0)[0], 1)

    def test_a_record_that_cannot_be_written_fails(self) -> None:
        body = {**HEALTHY, "price_update": {"status": "partial", "updated_securities": 5, "errors": self.ONE}}
        code, out = run_sync(body, PRICE_MISSES_FILE="/nonexistent/misses.json")
        self.assertEqual(code, 1)
        self.assertIn("price_update: error (", out)

    def test_an_unreadable_record_starts_again(self) -> None:
        self.assertEqual(self.run_prices(self.ONE, "not json")[0], 0)


class OneDriveReloginTest(unittest.TestCase):
    def test_expired_login_logs_in_and_reruns_once(self) -> None:
        self.assertEqual(run_relogin([EXPIRED, HEALTHY]), (0, 1, 2))

    def test_still_failing_after_login_does_not_loop(self) -> None:
        self.assertEqual(run_relogin([EXPIRED, EXPIRED]), (1, 1, 2))

    def test_failed_login_fails_without_rerun(self) -> None:
        self.assertEqual(run_relogin([EXPIRED], login_ok=False), (1, 1, 1))

    def test_other_failures_do_not_log_in(self) -> None:
        body = {**HEALTHY, "pull": {"status": "error", "detail": "Download failed: HTTP 503"}}
        self.assertEqual(run_relogin([body]), (1, 0, 1))


if __name__ == "__main__":
    unittest.main()
