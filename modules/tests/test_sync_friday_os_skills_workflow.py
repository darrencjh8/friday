"""A friday-os merge redeploys hermes, which stops running jobs, only when the skills it installs changed."""

import os
from pathlib import Path
import subprocess
import tempfile
import unittest

import yaml

WORKFLOW = Path(__file__).parents[2] / ".github/workflows/sync-friday-os-skills.yml"

# Stands in for gh: no unfinished deploy, one successful deploy run, and the tree of .agents/skills per friday-os commit.
GH = """#!/bin/sh
case "$*" in
  "run list"*) echo 0 ;;
  *"page=1 "*) echo 7 ;;
  *"page="*) ;;
  "run download"*) [ -n "$DEPLOYED" ] || exit 1
    mkdir -p SHA_DIR; echo "$DEPLOYED" > SHA_DIR/friday-os-sha.txt ;;
  *"ref=docs-only "*|*"ref=old "*) echo tree-a ;;
  *"ref=new-skill "*) echo tree-b ;;
  *) echo "unexpected: $*" >&2; exit 1 ;;
esac
"""


class SyncTriggerTests(unittest.TestCase):
    def decide(self, remote, deployed):
        """Run the workflow's own compare step with gh stubbed; returns (exit code, will it deploy)."""
        steps = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["jobs"]["deploy-if-updated"]["steps"]
        script = next(s["run"] for s in steps if s.get("id") == "friday-os")
        with tempfile.TemporaryDirectory() as tmp:
            sha_dir = f"{tmp}/sha"
            gh, out = Path(tmp) / "gh", Path(tmp) / "out"
            gh.write_text(GH.replace("SHA_DIR", sha_dir))
            gh.chmod(0o755)
            out.touch()
            script = script.replace("${{ github.repository }}", "o/friday").replace("/tmp/friday-os-sha", sha_dir)
            done = subprocess.run(
                ["bash", "-e", "-c", script], capture_output=True, text=True,
                env={**os.environ, "PATH": f"{tmp}:{os.environ['PATH']}", "GITHUB_OUTPUT": str(out),
                     "REMOTE_SHA": remote, "DEPLOYED": deployed, "FRIDAY_OS_TOKEN": "stub"},
            )
            return done.returncode, "deploy=true" in out.read_text().splitlines()

    def test_deploys_only_when_the_skills_changed(self):
        self.assertEqual((0, False), self.decide("old", "old"))
        self.assertEqual((0, False), self.decide("docs-only", "old"))
        self.assertEqual((0, True), self.decide("new-skill", "old"))

    def test_deploys_when_no_deployed_revision_is_known(self):
        self.assertEqual((0, True), self.decide("docs-only", ""))

    def test_a_failed_lookup_fails_the_run_instead_of_guessing(self):
        code, deploy = self.decide("unreadable", "old")
        self.assertNotEqual(0, code)
        self.assertFalse(deploy)


if __name__ == "__main__":
    unittest.main()
