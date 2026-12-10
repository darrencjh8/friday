#!/usr/bin/env python3
"""opencode-board must not be seeded in 50-seed-defaults.

Pickup moved to the Paseo schedule friday-persona-opencode-listener, which
runs opencode-board.py directly. A seeded enabled job on a fresh jobs.json
would double-pickup ready board issues.
"""

import unittest
from pathlib import Path

SEED = Path(__file__).resolve().parent.parent / "50-seed-defaults"


class TestOpencodeBoardUnseed(unittest.TestCase):
    def test_seed_has_no_opencode_board_job(self):
        text = SEED.read_text(encoding="utf-8")
        self.assertNotIn('"name": "opencode-board"', text)
        self.assertNotIn("# Seed opencode-board:", text)


if __name__ == "__main__":
    unittest.main()
