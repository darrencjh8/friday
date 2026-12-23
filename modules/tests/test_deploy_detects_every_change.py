"""A changed path that no detection rule matches is never dropped (friday-os#464).

Runs the "Detect changed modules" step of deploy.yml on throwaway repos.
"""
import subprocess
import tempfile
import unittest
from pathlib import Path

from test_deploy_hermes_runner import split
from test_issue_144 import extract_detect_step, run_step


def detect(*paths):
    with tempfile.TemporaryDirectory() as td:
        repo = Path(td) / "repo"
        repo.mkdir()

        def git(*args):
            return subprocess.run(
                ["git", "-c", "user.email=test@example.com", "-c", "user.name=test", *args],
                cwd=repo, check=True, capture_output=True, text=True).stdout.strip()

        git("init", "-q")
        git("commit", "-q", "--allow-empty", "-m", "base")
        base = git("rev-parse", "HEAD")
        for path in paths:
            target = repo / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text("changed\n")
        git("add", ".")
        git("commit", "-qm", "change")
        code, components, err = run_step(td, repo, extract_detect_step(),
                                         {"LAST_SUCCESSFUL_DEPLOY_SHA": base})
        assert code == 0, err
        return sorted(set(components.split()))


HERMES = "modules/hermes/config.yaml"


class DetectEveryChangeTests(unittest.TestCase):
    def test_hermes_sync_next_to_hermes_reaches_the_server_job(self):
        found = detect(HERMES, "modules/hermes-sync/sync.sh")
        self.assertEqual(found, ["hermes", "hermes-sync"])
        self.assertEqual(split(" ".join(found), target="friday-laptop"),
                         {"hermes": "true", "components": "hermes-sync"})

    def test_spare_phone_battery_next_to_hermes_is_deployed(self):
        self.assertEqual(detect(HERMES, "modules/spare-phone-battery/receiver.py"),
                         ["hermes", "spare-phone-battery"])

    def test_laptop_compose_file_deploys_hermes(self):
        self.assertEqual(detect("modules/docker-compose.laptop.yml"), ["hermes"])

    def test_persona_media_script_deploys_its_consumer(self):
        self.assertEqual(detect(HERMES, "scripts/fetch-persona-media.sh"),
                         ["dots-link", "hermes"])

    def test_any_other_unlisted_change_deploys_everything(self):
        for path in ("modules/lan-guard/guard.sh", "modules/actual-gate/Caddyfile",
                     "modules/whisper/server.py", "modules/docker-compose.server-lan.yml",
                     "modules/build.sh", "modules/a-new-module/app.py"):
            with self.subTest(path=path):
                self.assertEqual(detect(HERMES, path), ["all"])

    def test_paths_no_service_uses_do_not_widen_a_deploy(self):
        self.assertEqual(
            detect(HERMES, "docs/operations.md", "README.md", ".gitignore",
                   "scripts/check-docs-drift.sh", "modules/tests/test_a.py",
                   "modules/hermes-sync/tests/test_b.py", ".github/workflows/test.yml"),
            ["hermes"])

    def test_docs_only_and_tests_only_deploy_nothing(self):
        self.assertEqual(detect("docs/operations.md", "README.md"), ["none"])
        self.assertEqual(detect("modules/tests/test_a.py"), ["none"])


if __name__ == "__main__":
    unittest.main()
