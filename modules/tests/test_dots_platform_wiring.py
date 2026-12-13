"""The Dots phone-app platform ships in the Hermes image, off until DOTS_BIND is set."""

from pathlib import Path
import unittest

import yaml

ROOT = Path(__file__).parents[2]
COMPOSE = ROOT / "modules/docker-compose.yml"
CONFIG = ROOT / "modules/hermes/config.yaml"
DOCKERFILE = ROOT / "modules/hermes/Dockerfile"
PLUGIN = ROOT / "modules/hermes/plugins/dots"
REVIEWER_CONFIG = ROOT / "modules/hermes/profiles/code-reviewer/config.yaml"
SEED = ROOT / "modules/hermes/50-seed-defaults"
WORKFLOW = ROOT / ".github/workflows/deploy.yml"


def hermes_service():
    return yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))["services"]["hermes"]


class DotsPlatformWiringTest(unittest.TestCase):
    def test_plugin_is_vendored_and_copied_as_a_bundled_platform(self):
        for name in ("plugin.yaml", "__init__.py", "adapter.py"):
            self.assertTrue((PLUGIN / name).is_file(), name)
        self.assertIn(
            "COPY plugins/dots/ /opt/hermes/plugins/platforms/dots/",
            DOCKERFILE.read_text(encoding="utf-8"),
        )

    def test_gateway_is_published_on_host_loopback_only(self):
        self.assertIn("127.0.0.1:8788:8788", hermes_service()["ports"])

    def test_no_token_and_web_origins_are_optional(self):
        env = hermes_service()["environment"]
        self.assertFalse(any(line.startswith("DOTS_TOKEN") for line in env))
        for line in ("DOTS_BIND=0.0.0.0:8788",
                     "DOTS_ALLOWED_USERS=owner", "DOTS_HOME_CHANNEL=owner"):
            self.assertIn(line, env)
        self.assertIn("DOTS_WEB_ORIGINS=${DOTS_WEB_ORIGINS:-}", env)

    def test_link_page_is_published_on_host_loopback_only(self):
        service = yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))["services"]["dots-link"]
        self.assertEqual(service["build"], {"context": "../modules/hermes-dots", "dockerfile": "web/Dockerfile"})
        self.assertEqual(service["ports"], ["127.0.0.1:8789:8789"])
        self.assertIn("DOTS_WEB_INDEX=link.html", service["environment"])
        self.assertEqual(service["volumes"], ["dots_link_state:/data"])

    def test_all_linking_lives_in_dots_link_not_the_router_or_hermes(self):
        # Owner's rule (friday-os#97): dots-link owns linking, the router is only LiteLLM, and
        # hermes holds only the key to ask dots-link for a PC's code.
        services = yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))["services"]
        link = services["dots-link"]["environment"]
        for line in ("DOTS_LINK_STATE=/data", "CF_ZONE_ID=${CF_ZONE_ID:-}", "CF_CLIENT_CERT_TOKEN=${CF_CLIENT_CERT_TOKEN:-}",
                     "DOTS_UPDATE_CLIENT_ID=${DOTS_UPDATE_CLIENT_ID:-}", "DOTS_UPDATE_CLIENT_SECRET=${DOTS_UPDATE_CLIENT_SECRET:-}",
                     "DOTS_LINK_GATEWAY_KEY=${DOTS_LINK_GATEWAY_KEY:-}"):
            self.assertIn(line, link)
        self.assertIn("DOTS_LINK_GATEWAY_KEY=${DOTS_LINK_GATEWAY_KEY:-}", hermes_service()["environment"])
        for name in ("codex-router-a", "hermes"):
            text = "\n".join(services[name]["environment"] + services[name].get("volumes", []))
            for leak in ("CF_ZONE_ID", "CF_CLIENT_CERT_TOKEN", "DOTS_ROUTER_KEY", "DOTS_UPDATE_CLIENT", "device-keys", "BATTERY_KEYS"):
                self.assertNotIn(leak, text, name)

    def test_updates_are_served_read_only_on_host_loopback(self):
        service = yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))["services"]["updates"]
        self.assertEqual(service["ports"], ["127.0.0.1:8790:8790"])
        self.assertEqual(service["volumes"], ["/home/runner/data/updates:/srv:ro"])
        # The deploy creates it as the runner user, so the release jobs can write there.
        self.assertIn("codex-router,updates/{desktop,android/battery,android/dots}}", WORKFLOW.read_text(encoding="utf-8"))

    def test_the_linking_secrets_come_from_deploy_secrets(self):
        workflow = WORKFLOW.read_text(encoding="utf-8")
        self.assertIn("DOTS_LINK_GATEWAY_KEY: ${{ secrets.DOTS_LINK_GATEWAY_KEY }}", workflow)
        self.assertIn("DOTS_UPDATE_CLIENT_ID: ${{ secrets.DOTS_UPDATE_CLIENT_ID }}", workflow)
        self.assertIn("DOTS_UPDATE_CLIENT_SECRET: ${{ secrets.DOTS_UPDATE_CLIENT_SECRET }}", workflow)

    def test_web_origins_come_from_a_deploy_secret(self):
        self.assertIn("DOTS_WEB_ORIGINS: ${{ secrets.DOTS_WEB_ORIGINS }}", WORKFLOW.read_text(encoding="utf-8"))

    def test_private_release_proxy_is_configured_and_token_authenticated(self):
        env = hermes_service()["environment"]
        self.assertIn("DOTS_UPDATE_REPO=${DOTS_UPDATE_REPO:-darrencjh8/hermes-dots}", env)
        adapter = (PLUGIN / "adapter.py").read_text(encoding="utf-8")
        self.assertIn('app.router.add_get("/dots/releases/latest", self._handle_release_latest)', adapter)
        self.assertIn('app.router.add_get("/dots/releases/assets/{asset_id}", self._handle_release_asset)', adapter)
        self.assertIn('app.router.add_get("/dots/desktop/latest", self._handle_desktop_latest)', adapter)
        self.assertIn('app.router.add_get("/dots/desktop/assets/{asset_id}", self._handle_desktop_asset)', adapter)
        self.assertIn("and self._authorized(request)", adapter)

    def test_there_is_no_gateway_token(self):
        workflow = WORKFLOW.read_text(encoding="utf-8")
        self.assertNotIn("secrets.DOTS_TOKEN", workflow)
        self.assertNotIn("DOTS_TOKEN", (PLUGIN / "adapter.py").read_text(encoding="utf-8"))

    def test_settings_reach_the_profile_secret_scope(self):
        block = SEED.read_text(encoding="utf-8").split("mirrored_exact = (", 1)[1].split("\n)", 1)[0]
        self.assertNotIn('"DOTS_TOKEN"', block)
        for key in ("DOTS_BIND", "DOTS_HOME_CHANNEL", "DOTS_WEB_ORIGINS"):
            self.assertIn(f'"{key}"', block)

    def test_fcm_credentials_are_written_as_an_optional_read_only_file(self):
        deploy = (ROOT / "modules/deploy.sh").read_text(encoding="utf-8")
        workflow = WORKFLOW.read_text(encoding="utf-8")
        service = hermes_service()
        seed = SEED.read_text(encoding="utf-8")

        self.assertIn("DOTS_FCM_SERVICE_ACCOUNT: ${{ secrets.DOTS_FCM_SERVICE_ACCOUNT }}", workflow)
        self.assertIn("base64 -d", deploy)
        self.assertIn("dots_fcm_service_account", deploy)
        self.assertIn('if [ -d /secrets/dots_fcm_service_account.json ]; then', deploy)
        self.assertIn('rmdir /secrets/dots_fcm_service_account.json', deploy)
        self.assertIn('chmod 0400 "$tmp"', deploy)
        self.assertIn('DOTS_FCM_SERVICE_ACCOUNT:-', deploy)
        self.assertIn("DOTS_FCM_CREDENTIALS=/run/secrets/dots_fcm_service_account.json", service["environment"])
        self.assertIn(
            "/home/runner/data/hermes/dots_fcm_service_account.json:/run/secrets/dots_fcm_service_account.json:ro",
            service["volumes"],
        )
        self.assertIn('"DOTS_FCM_CREDENTIALS"', seed.split("mirrored_exact = (", 1)[1].split("\n)", 1)[0])

    def test_reviewer_profile_does_not_build_a_second_adapter(self):
        config = yaml.safe_load(REVIEWER_CONFIG.read_text(encoding="utf-8"))
        self.assertIs(False, config["platforms"]["dots"]["enabled"])
        self.assertIn('("email_intake", "dots")', SEED.read_text(encoding="utf-8"))

    def test_tool_progress_stays_out_of_the_chat(self):
        config = yaml.safe_load(CONFIG.read_text(encoding="utf-8"))
        self.assertEqual("off", config["display"]["platforms"]["dots"]["tool_progress"])


if __name__ == "__main__":
    unittest.main()
