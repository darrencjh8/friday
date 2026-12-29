"""Nett signs with its own key, publishes nothing without it, and the server gets a matching manifest."""

import base64
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

import yaml

WORKFLOW = Path(__file__).parents[2] / ".github/workflows/nett-android.yml"
JOBS = yaml.safe_load(WORKFLOW.read_text())["jobs"]
STEPS = JOBS["build"]["steps"]

# Stands in for apksigner: signs only when it finds the decoded key and the password in the environment.
APKSIGNER = """#!/bin/sh
[ "$1" = sign ] || exit 0
[ "$(cat "$3")" = the-key ] && [ "$KEY_PASSWORD" = right ] || exit 1
while [ "$1" != --out ]; do shift; done
cp "$3" "$2"
"""


class NettAndroidTests(unittest.TestCase):
    def sign(self, keystore, password="right"):
        """Runs the workflow's own Sign step; returns its exit code, its outputs and the files it leaves."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            signer = tmp / "sdk/build-tools/36.0.0/apksigner"
            signer.parent.mkdir(parents=True)
            signer.write_text(APKSIGNER)
            signer.chmod(0o755)
            (tmp / "scratch/android").mkdir(parents=True)
            (tmp / "scratch/android/unsigned.apk").write_text("app")
            (tmp / "runner").mkdir()
            (tmp / "out").touch()
            run = next(s["run"] for s in STEPS if s.get("id") == "sign")
            done = subprocess.run(["bash", "-eo", "pipefail", "-c", run], cwd=tmp, capture_output=True, text=True, env={
                **os.environ, "KEYSTORE_BASE64": keystore, "KEY_PASSWORD": password, "VERSION_CODE": "7",
                "ANDROID_HOME": str(tmp / "sdk"), "RUNNER_TEMP": str(tmp / "runner"), "GITHUB_OUTPUT": str(tmp / "out")})
            return done.returncode, (tmp / "out").read_text().replace(str(tmp), ""), sorted(p.name for p in (tmp / "runner").iterdir())

    def test_without_the_key_nothing_is_released(self):
        self.assertEqual((0, "", []), self.sign(""))
        after = STEPS[[s.get("id") for s in STEPS].index("sign") + 1:]
        self.assertEqual(2, len(after))
        self.assertTrue(all(s["if"] == "steps.sign.outputs.apk" for s in after))

    def test_signs_and_removes_the_key(self):
        key = base64.b64encode(b"the-key").decode()
        self.assertEqual((0, "apk=/runner/nett-7.apk\n", ["nett-7.apk"]), self.sign(key))
        self.assertEqual((1, "", []), self.sign(key, "wrong"))

    def test_publishes_the_apk_its_manifest_names_and_drops_the_old_one(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp / "nett-7.apk").write_text("signed app")
            (tmp / "dest").mkdir()
            (tmp / "dest/nett-6.apk").write_text("old")
            manifest = next(s["run"] for s in STEPS if s.get("name") == "Write the update manifest")
            publish = next(s["run"] for s in JOBS["publish-updates"]["steps"] if s.get("id") == "publish")
            for run in (manifest, publish):
                subprocess.run(["bash", "-eo", "pipefail", "-c", run], cwd=tmp, check=True, env={
                    **os.environ, "APK": str(tmp / "nett-7.apk"), "VERSION_CODE": "7", "DEST": str(tmp / "dest")})
            self.assertEqual(["latest.json", "nett-7.apk"], sorted(p.name for p in (tmp / "dest").iterdir()))
            self.assertEqual({"versionCode": 7, "apk": "nett-7.apk", "sha256": hashlib.sha256(b"signed app").hexdigest()},
                             json.loads((tmp / "dest/latest.json").read_text()))

    def test_never_uses_the_dots_key(self):
        self.assertNotIn("secrets.SIGNING_", WORKFLOW.read_text())


if __name__ == "__main__":
    unittest.main()
