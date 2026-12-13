"""Actual's budget server is reached only through Cloudflare (friday-os#97).

The sync server on Fly.io has no public address; its tunnel and Access app
are the way in. On this server, actual-gate is the one machine path: it adds
Actual's own Access service token and publishes no port, so nothing outside
the compose network can use it to skip Cloudflare.
"""

from pathlib import Path
import tomllib
import unittest

import yaml

MODULES = Path(__file__).parents[1]


def services(name="docker-compose.yml"):
    return yaml.safe_load((MODULES / name).read_text(encoding="utf-8"))["services"]


class ActualGateTest(unittest.TestCase):
    def test_gate_publishes_no_port(self):
        self.assertNotIn("ports", services()["actual-gate"])
        lan = (MODULES / "docker-compose.server-lan.yml").read_text(encoding="utf-8")
        self.assertNotIn("actual-gate", lan)

    def test_services_reach_actual_only_through_the_gate(self):
        for name in ("actual-api", "portfolio-tracker"):
            env = services()[name]["environment"]
            self.assertIn("ACTUAL_BUDGET_URL=http://actual-gate:5006", env, name)
            self.assertIn("actual-gate", services()[name]["depends_on"], name)

    def test_gate_sends_actuals_own_service_token(self):
        caddy = (MODULES / "actual-gate" / "Caddyfile").read_text(encoding="utf-8")
        self.assertIn("reverse_proxy https://actual.fridayos.fyi", caddy)
        self.assertIn("{$ACTUAL_ACCESS_CLIENT_ID}", caddy)
        self.assertIn("{$ACTUAL_ACCESS_CLIENT_SECRET}", caddy)

    def test_hermes_holds_no_actual_token(self):
        env = " ".join(services()["hermes"]["environment"])
        self.assertNotIn("ACTUAL_ACCESS_CLIENT", env)

    def test_fly_app_has_no_public_service(self):
        fly = tomllib.loads((MODULES / "actual-fly" / "fly.toml").read_text(encoding="utf-8"))
        self.assertNotIn("services", fly)
        self.assertNotIn("http_service", fly)


if __name__ == "__main__":
    unittest.main()
