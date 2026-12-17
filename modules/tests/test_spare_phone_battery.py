"""spare-phone-battery: the receiver for the spare phone's battery reports.

Each test runs the real HTTP server on a free local port, with the Dots
notification replaced by a list, so nothing leaves the machine.
"""
import hashlib
import hmac
import importlib.util
import json
from pathlib import Path
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

import yaml

ROOT = Path(__file__).parents[2]
SCRIPT = ROOT / "modules" / "spare-phone-battery" / "receiver.py"

spec = importlib.util.spec_from_file_location("receiver", SCRIPT)
receiver = importlib.util.module_from_spec(spec)
spec.loader.exec_module(receiver)

SECRET = "s3cret"


class ReceiverTest(unittest.TestCase):
    def setUp(self):
        self.state = tempfile.TemporaryDirectory()
        self.sent = []
        self.keys = Path(self.state.name) / "battery-keys.json"
        self.keys.write_text(json.dumps([hashlib.sha256(SECRET.encode()).hexdigest()]))
        self.server = receiver.make_server(
            ("127.0.0.1", 0), Path(self.state.name), self.sent.append, self.keys
        )
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/battery"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.state.cleanup()

    def post(self, level, charging=False, secret=SECRET):
        body = json.dumps({"device_id": "spare-phone-01", "level_pct": level,
                           "charging": charging, "timestamp": 1}).encode()
        req = urllib.request.Request(self.url, body, method="POST", headers={
            "Content-Type": "application/json", "Authorization": f"Bearer {secret}"})
        try:
            with urllib.request.urlopen(req) as r:
                return r.status
        except urllib.error.HTTPError as e:
            return e.code

    def test_a_paired_key_is_accepted_and_a_revoke_applies_at_once(self):
        keys = Path(self.state.name) / "battery-keys.json"
        self.server.shutdown()
        self.server.server_close()
        self.server = receiver.make_server(("127.0.0.1", 0), Path(self.state.name), self.sent.append, keys)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/battery"
        self.assertEqual(self.post(80, secret="paired-key"), 401)  # no keys file yet
        keys.write_text(json.dumps([hashlib.sha256(b"paired-key").hexdigest()]))
        self.assertEqual(self.post(80, secret="paired-key"), 200)
        self.assertEqual(self.post(80, secret=""), 401)  # an empty secret never matches
        keys.write_text("[]")
        self.assertEqual(self.post(80, secret="paired-key"), 401)

    def test_wrong_secret_is_refused_and_not_stored(self):
        self.assertEqual(self.post(10, secret="nope"), 401)
        self.assertFalse((Path(self.state.name) / "battery.json").exists())
        self.assertEqual(self.sent, [])

    def test_alerts_once_per_discharge_and_rearms(self):
        self.assertEqual(self.post(40), 200)
        self.assertEqual(self.post(24), 200)
        self.assertEqual(self.post(20), 200)
        self.assertEqual(len(self.sent), 1)
        self.assertIn("24%", self.sent[0])
        # Still below the 30% reset level: no second alert.
        self.post(27)
        self.post(22)
        self.assertEqual(len(self.sent), 1)
        # Charging re-arms it, so the next discharge alerts again.
        self.post(23, charging=True)
        self.post(21)
        self.assertEqual(len(self.sent), 2)

    def test_reset_at_30_rearms(self):
        self.post(10)
        self.post(30)
        self.post(12)
        self.assertEqual(len(self.sent), 2)

    def test_charging_below_25_does_not_alert(self):
        self.post(5, charging=True)
        self.assertEqual(self.sent, [])

    def test_get_returns_last_report(self):
        self.post(55)
        with urllib.request.urlopen(self.url) as r:
            self.assertEqual(json.load(r)["level_pct"], 55)

    def test_alert_survives_a_restart(self):
        self.post(10)
        again = receiver.make_server(("127.0.0.1", 0), Path(self.state.name), self.sent.append, self.keys)
        again.server_close()
        self.post(9)
        self.assertEqual(len(self.sent), 1)


class NotifyTest(unittest.TestCase):
    def test_signs_like_the_hermes_webhook_expects(self):
        seen = {}

        def fake_urlopen(req, timeout):
            seen["body"] = req.data
            seen["headers"] = {k.lower(): v for k, v in req.header_items()}
            return type("R", (), {"__enter__": lambda s: s, "__exit__": lambda s, *a: None})()

        receiver.notify("hi", "http://hermes:8644/webhooks/notify", "k", urlopen=fake_urlopen, now=lambda: 100)
        body = seen["body"]
        self.assertEqual(json.loads(body), {"message": "hi"})
        h = seen["headers"]
        self.assertEqual(h["x-webhook-timestamp"], "100")
        self.assertEqual(h["x-webhook-signature-v2"],
                         hmac.new(b"k", b"100." + body, hashlib.sha256).hexdigest())

    def test_failure_is_swallowed(self):
        def boom(req, timeout):
            raise OSError("down")
        receiver.notify("hi", "http://x", "k", urlopen=boom)


class ComposeWiringTest(unittest.TestCase):
    def test_service_runs_on_the_server_with_its_secrets(self):
        compose = yaml.safe_load((ROOT / "modules" / "docker-compose.server-lan.yml").read_text())
        svc = compose["services"]["spare-phone-battery"]
        env = "\n".join(svc["environment"])
        self.assertNotIn("BATTERY_SECRET", env)  # only paired keys (friday-os#97)
        self.assertIn("BATTERY_KEYS=/link/battery.json", env)
        for var in ("NOTIFY_URL", "HERMES_WEBHOOK_SECRET"):
            self.assertIn(var, env)
        self.assertTrue(any(":8765:8765" in p for p in svc["ports"]))
        workflow = (ROOT / ".github" / "workflows" / "deploy.yml").read_text()
        self.assertIn("LITELLM_MASTER_KEY: ${{ secrets.LITELLM_MASTER_KEY }}", workflow)
        self.assertIn("spare-phone-battery", (ROOT / "modules" / "deploy.sh").read_text())

    def test_hermes_on_the_laptop_can_read_the_last_report(self):
        # Plain text: the laptop file uses compose's own !reset tag, which safe_load refuses.
        laptop = (ROOT / "modules" / "docker-compose.laptop.yml").read_text()
        self.assertIn('- "spare-phone-battery:${SERVER_LAN_HOST:?SERVER_LAN_HOST is required on the hermes runner}"', laptop)
        skill = (ROOT / "modules" / "hermes" / "skills" / "phone-battery" / "SKILL.md").read_text()
        self.assertIn("curl -s http://spare-phone-battery:8765/battery", skill)


if __name__ == "__main__":
    unittest.main()
