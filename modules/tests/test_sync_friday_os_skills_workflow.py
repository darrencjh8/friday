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

    def test_the_revision_lookup_fails_in_its_own_step(self):
        """gh prints the error body on stdout, so echo "sha=$(gh ...)" passed a 404 on as the revision."""
        steps = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["jobs"]["deploy-if-updated"]["steps"]
        script = next(s["run"] for s in steps if s.get("id") == "remote")
        for gh, code, output in (("echo abc123", 0, "sha=abc123\n"), ("echo '{\"status\":\"404\"}'; exit 1", 1, "")):
            with self.subTest(gh=gh), tempfile.TemporaryDirectory() as tmp:
                stub, out = Path(tmp) / "gh", Path(tmp) / "out"
                stub.write_text(f"#!/bin/sh\n{gh}\n")
                stub.chmod(0o755)
                out.touch()
                done = subprocess.run(
                    ["bash", "-e", "-c", script], capture_output=True,
                    env={**os.environ, "PATH": f"{tmp}:{os.environ['PATH']}", "GITHUB_OUTPUT": str(out)},
                )
                self.assertEqual((code, output), (done.returncode, out.read_text()))

    def test_friday_os_is_read_with_the_app_token(self):
        """SUBMODULE_PAT is not granted friday-os; the App credentials exist only in the darren-prod environment."""
        job = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["jobs"]["deploy-if-updated"]
        self.assertEqual("darren-prod", job["environment"])
        steps = {s.get("id"): s for s in job["steps"]}
        token = "${{ steps.friday_os_token.outputs.token }}"
        self.assertEqual("friday-os", steps["friday_os_token"]["with"]["repositories"])
        self.assertEqual("read", steps["friday_os_token"]["with"]["permission-contents"])
        self.assertEqual(token, steps["remote"]["env"]["GH_TOKEN"])
        self.assertEqual(token, steps["friday-os"]["env"]["FRIDAY_OS_TOKEN"])


if __name__ == "__main__":
    unittest.main()
