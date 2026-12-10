#!/usr/bin/env python3
"""opencode-board must not be seeded in 50-seed-defaults.

Pickup moved to the Paseo schedule friday-persona-opencode-listener, which
runs opencode-board.py directly. A seeded enabled job on a fresh jobs.json
would double-pickup ready board issues.
"""

import json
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
        # History-independent on purpose: CI checks out shallow (depth 1) and
        # the branch is squash-merged, so git-log provenance cannot be the
        # oracle. The exact tuples committed in the allowlist are the guard.
        entries = json.loads(
            (REPO / "scripts/pii-scan-allowlist.json").read_text(encoding="utf-8")
        )["entries"]
        for value in VALUES:
            matches = [
                e for e in entries
                if e.get("value") == value and e.get("file") == PLAN
            ]
            self.assertTrue(matches, value)
            for entry in matches:
                self.assertEqual(
                    entry.get("commit"),
                    "fb59cc3d120ce707039bf3fa53c1f1124c1d9c7f",
                    value,
                )


if __name__ == "__main__":
    unittest.main()
