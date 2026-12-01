"""The last-weekday gate wakes the sgd-myr-monthly job only on the month's last Mon-Fri."""

import os
import subprocess
import sys
import unittest
from pathlib import Path

GATE = Path(__file__).resolve().parents[1] / "hermes" / "scripts" / "last-weekday-gate.py"


def run(day):
    env = dict(os.environ, GATE_TODAY=day)
    return subprocess.run([sys.executable, str(GATE)], env=env, text=True, capture_output=True, check=True).stdout


class LastWeekdayGateTest(unittest.TestCase):
    def test_wakes_on_the_last_weekday(self):
        for day in ("2026-11-30", "2026-10-30", "2027-01-29", "2026-12-31", "2027-02-26"):
            with self.subTest(day=day):
                self.assertIn(day, run(day))

    def test_silent_on_other_days(self):
        # 2026-10-31 is a Saturday after the last weekday; 2027-01-31 a Sunday;
        # 2026-11-27 a Friday that is not the last weekday.
        for day in ("2026-10-31", "2027-01-31", "2026-11-27", "2026-12-01", "2027-02-25"):
            with self.subTest(day=day):
                self.assertEqual(run(day), "")


if __name__ == "__main__":
    unittest.main()
