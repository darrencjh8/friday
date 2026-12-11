"""Guard for the PR #507 revert: the Windows named-pipe cua backport stays out.

PR #507 added modules/hermes/patches/patch-cua-device-windows-pipe.py, its
Dockerfile wiring, fixture, unittest, CI step, and plan doc. Live capture never
worked end to end (computer_use absent from desktop session tool lists), so the
owner reverted the whole change. This test fails if the patch or its wiring
comes back without a deliberate new decision.
"""

import unittest
from pathlib import Path

HERMES = Path(__file__).resolve().parent.parent
REPO = HERMES.parents[1]


class CuaWindowsPipeAbsentTest(unittest.TestCase):
    def test_pipe_patch_fully_reverted(self):
        self.assertFalse((HERMES / "patches" / "patch-cua-device-windows-pipe.py").exists())
        self.assertFalse((HERMES / "tests" / "test_cua_device_windows_pipe_patch.py").exists())
        self.assertFalse(
            (HERMES / "tests" / "fixtures" / "upstream_cua_backend_device_stable.py").exists()
        )
        self.assertFalse((REPO / "docs" / "hermes-cua-windows-pipe-plan.md").exists())
        hermes_dir = HERMES
        self.assertNotIn(
            "patch-cua-device-windows-pipe", (hermes_dir / "Dockerfile").read_text()
        )
        self.assertNotIn(
            "test_cua_device_windows_pipe_patch",
            (REPO / ".github" / "workflows" / "test.yml").read_text(),
        )


if __name__ == "__main__":
    unittest.main()
