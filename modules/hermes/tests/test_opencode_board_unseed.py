#!/usr/bin/env python3
"""opencode-board must not be seeded in 50-seed-defaults.

Pickup moved to the Paseo schedule friday-persona-opencode-listener, which
runs opencode-board.py directly. A seeded enabled job on a fresh jobs.json
would double-pickup ready board issues.
"""

import json
import subprocess
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
SEED = Path(__file__).resolve().parent.parent / "50-seed-defaults"
PLAN = "docs/plans/unseed-opencode-board.md"
VALUES = ("The Paseo", "The Hermes", "Fresh Hermes", "Fresh-volume Hermes")


class TestOpencodeBoardUnseed(unittest.TestCase):
    def test_seed_has_no_opencode_board_job(self):
        text = SEED.read_text(encoding="utf-8")
        self.assertNotIn('"name": "opencode-board"', text)
        self.assertNotIn("# Seed opencode-board:", text)

    def test_allowlist_commit_introduces_values(self):
        entries = json.loads(
            (REPO / "scripts/pii-scan-allowlist.json").read_text(encoding="utf-8")
        )["entries"]
        for value in VALUES:
            introducing = subprocess.run(
                ["git", "log", "--reverse", "--format=%H", "-S", value, "HEAD", "--", PLAN],
                cwd=REPO, capture_output=True, text=True, check=True,
            ).stdout.split()
            self.assertTrue(introducing, f"no commit introduces {value!r}")
            for entry in entries:
                if entry.get("value") == value and entry.get("file") == PLAN:
                    self.assertEqual(entry.get("commit"), introducing[0], value)


if __name__ == "__main__":
    unittest.main()
