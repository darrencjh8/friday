"""A failed MCP OAuth token refresh must log the provider's error reason, not just the status.

Applies patches/patch-mcp-refresh-error-reason.py to a verbatim copy of the stable image's
tools/mcp/auth/coordinator.py and checks the patched warning line. The fixture omits
upstream's _config_fingerprint helper (see the note at the top of the fixture): CodeQL
flags its SHA256 config fingerprint as weak password hashing, but it only fingerprints
the OAuth config dict to detect changes.
"""

import importlib.util
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
PATCH_PATH = HERE.parent / "patches" / "patch-mcp-refresh-error-reason.py"
FIXTURE = HERE / "fixtures" / "upstream_mcp_auth_coordinator_stable.py"
UPSTREAM_LINE = 'self._hermes_logger.warning("Token refresh failed: %s", response.status_code)'


def load_patch_module():
    spec = importlib.util.spec_from_file_location("patch_mcp_refresh_error_reason", PATCH_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class McpRefreshErrorReasonPatchTest(unittest.TestCase):
    def test_upstream_logs_status_only(self):
        self.assertEqual(FIXTURE.read_text().count(UPSTREAM_LINE), 1)

    def test_patch_logs_sanitized_body_excerpt(self):
        patched = load_patch_module().patch_source(FIXTURE.read_text())
        self.assertNotIn(UPSTREAM_LINE, patched)
        self.assertIn('"Token refresh failed: %s %s", response.status_code,', patched)
        self.assertIn("_sanitize_error(", patched)
        # The helper moved with the MCP package; a stale import only fails at refresh time.
        # Upstream already imports it once, for the code exchange.
        imp = "from tools.mcp.models import _sanitize_error"
        self.assertEqual(patched.count(imp), FIXTURE.read_text().count(imp) + 1)
        compile(patched, "mcp_auth_coordinator_patched", "exec")

    def test_patch_is_idempotent_and_fails_loudly_on_drift(self):
        mod = load_patch_module()
        once = mod.patch_source(FIXTURE.read_text())
        self.assertEqual(mod.patch_source(once), once)
        with self.assertRaises(mod.PatchError):
            mod.patch_source("class Provider:\n    pass\n")


if __name__ == "__main__":
    unittest.main()
