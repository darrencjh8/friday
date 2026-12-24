"""Running chats must pick up a changed SOUL.md: Hermes replays each chat's stored prompt."""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

SEED = Path(__file__).resolve().parents[1] / "hermes" / "50-seed-defaults"
START, END = "# Refresh running chats", "# Ensure all seeded files are owned by hermes"


class PromptRefreshTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.data, self.bin, self.calls = self.root / "data", self.root / "bin", self.root / "calls"
        self.data.mkdir()
        self.bin.mkdir()
        (self.data / "SOUL.md").write_text("rules v1\n", encoding="utf-8")
        (self.data / "state.db").touch()
        # su runs its -c argument as the current user; hermes records its arguments.
        self.stub("su", 'while [ "$1" != "-c" ]; do shift; done\nexec sh -c "$2"\n')
        self.hermes_exits(0)

    def stub(self, name, body):
        path = self.bin / name
        path.write_text("#!/bin/sh\n" + body, encoding="utf-8")
        path.chmod(0o755)

    def hermes_exits(self, code):
        self.stub("hermes", f'echo "$HERMES_HOME $*" >> "{self.calls}"\nexit {code}\n')

    def boot(self):
        text = SEED.read_text(encoding="utf-8")
        self.assertIn(START, text)
        block = text.split(START, 1)[1].split(END, 1)[0]
        block = block.replace("/opt/hermes/bin/", f"{self.bin}/").replace("/opt/data", str(self.data))
        subprocess.run(["sh", "-ec", "#" + block], check=True, capture_output=True,
                       env={**os.environ, "PATH": f"{self.bin}:{os.environ['PATH']}"})
        return self.calls.read_text(encoding="utf-8").splitlines() if self.calls.exists() else []

    def test_refreshes_once_per_soul_change(self):
        call = f"{self.data} sessions refresh-prompts"
        self.assertEqual(self.boot(), [call])
        self.assertEqual(self.boot(), [call])
        (self.data / "SOUL.md").write_text("rules v2\n", encoding="utf-8")
        self.assertEqual(self.boot(), [call] * 2)

    def test_failed_refresh_does_not_stop_the_boot_and_is_retried(self):
        self.hermes_exits(1)
        self.assertEqual(len(self.boot()), 1)
        self.hermes_exits(0)
        self.assertEqual(len(self.boot()), 2)
        self.assertEqual(len(self.boot()), 2)

    def test_new_install_has_no_chats_to_refresh(self):
        (self.data / "state.db").unlink()
        self.assertEqual(self.boot(), [])


if __name__ == "__main__":
    unittest.main()
