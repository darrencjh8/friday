"""Release decision of hermes-dots-release.yml (Android).

Runs the real check step inside a scratch git repo with a stubbed `gh`:
the APK is released only when Android inputs changed since the last
Android release, never for a desktop- or web-only change.
"""

import os
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml

WORKFLOW = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "hermes-dots-release.yml"


def check_step():
    workflow = yaml.safe_load(WORKFLOW.read_text())
    return next(s for s in workflow["jobs"]["check"]["steps"] if s.get("id") == "check")


def git(repo, *args):
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True,
                   env={**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
                        "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"})


def run_check(change, force="false", tag="v0.2.0.9"):
    with tempfile.TemporaryDirectory() as tmp:
        repo = Path(tmp) / "repo"
        (repo / "app").mkdir(parents=True)
        (repo / "app" / "a").write_text("1")
        git(repo, "init", "-q")
        git(repo, "add", "-A")
        git(repo, "commit", "-qm", "base")
        git(repo, "tag", tag)
        path = repo / change
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("2")
        git(repo, "add", "-A")
        git(repo, "commit", "-qm", "change")
        stub = Path(tmp) / "bin"
        stub.mkdir()
        gh = stub / "gh"
        gh.write_text(f"#!/bin/sh\nprintf '%s' '[{{\"tagName\":\"{tag}\"}},{{\"tagName\":\"desktop-v0.1.9\"}}]'\n")
        gh.chmod(gh.stat().st_mode | stat.S_IXUSR)
        out = Path(tmp) / "out"
        env = {**os.environ, "PATH": f"{stub}{os.pathsep}{os.environ['PATH']}",
               "GITHUB_OUTPUT": str(out), "FORCE": force}
        result = subprocess.run(["bash", "-eo", "pipefail", "-c", check_step()["run"]], cwd=repo, env=env,
                                capture_output=True, text=True, timeout=30)
        assert result.returncode == 0, result.stderr
        return dict(line.split("=", 1) for line in out.read_text().splitlines())["release"]


class TestAndroidReleaseCheck(unittest.TestCase):
    def test_android_change_releases(self):
        self.assertEqual(run_check("app/src/x"), "true")
        self.assertEqual(run_check("gradle.properties"), "true")

    def test_desktop_or_web_only_change_skips(self):
        self.assertEqual(run_check("desktop/x"), "false")
        self.assertEqual(run_check("web/x"), "false")

    def test_force_releases_anyway(self):
        self.assertEqual(run_check("desktop/x", force="true"), "true")


if __name__ == "__main__":
    unittest.main()
