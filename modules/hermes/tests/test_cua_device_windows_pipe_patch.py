"""Remote ``computer_use(device="user")`` on a Windows desktop must use a named pipe endpoint.

Applies patches/patch-cua-device-windows-pipe.py to a verbatim copy of the pinned stable
image's tools/computer_use/cua_backend_device.py. The pinned build constructs a Unix socket
path unconditionally, which Windows cua-driver rejects (upstream #166200/#166384); the patch
backports upstream PR #166262 for this one file.
"""

import ast
import importlib.util
import re
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
PATCH_PATH = HERE.parent / "patches" / "patch-cua-device-windows-pipe.py"
FIXTURE = HERE / "fixtures" / "upstream_cua_backend_device_stable.py"
OLD_SOCKET = 'self._socket = f"{sock_dir}/hcua-{uuid.uuid4().hex[:10]}.sock"'


def load_patch_module():
    spec = importlib.util.spec_from_file_location("patch_cua_device_windows_pipe", PATCH_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class CuaDeviceWindowsPipePatchTest(unittest.TestCase):
    def test_fixture_uses_unix_socket_unconditionally(self):
        text = FIXTURE.read_text()
        self.assertEqual(text.count(OLD_SOCKET), 1)
        self.assertNotIn("//./pipe/", text)

    def test_patch_uses_named_pipe_on_windows(self):
        patched = load_patch_module().patch_source(FIXTURE.read_text())
        self.assertNotIn(OLD_SOCKET, patched)
        self.assertIn('self._socket = f"//./pipe/hcua-{token}"', patched)
        self.assertIn("device_os", patched)
        self.assertIn('route.descriptor.get("os")', patched)
        self.assertIn("device_os=device_os", patched)
        self.assertNotIn('_socket + ".alive"', patched)
        self.assertNotIn("_socket + '.log'", patched)
        self.assertIn("self._heartbeat_path", patched)
        self.assertIn("self._log_path", patched)
        self.assertIn("_windows_native_path(self._temp_dir)", patched)
        compile(patched, "cua_backend_device_patched", "exec")

    def test_windows_native_path_converts_git_bash_drive_paths(self):
        patched = load_patch_module().patch_source(FIXTURE.read_text())
        tree = ast.parse(patched)
        fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "_windows_native_path")
        regex = next(n for n in tree.body if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == "_GIT_BASH_DRIVE_RE")
        ns = {"re": re}
        exec(compile(ast.Module(body=[regex, fn], type_ignores=[]), "patched", "exec"), ns)
        convert = ns["_windows_native_path"]
        self.assertEqual("C:/Users/chong/AppData/" + "Local/" + "Temp", convert("/c/Users/chong/AppData/" + "Local/" + "Temp"))
        self.assertEqual(convert("/c"), "C:/")
        self.assertEqual(convert("/tmp"), "/tmp")
        self.assertEqual(convert("C:/already/native"), "C:/already/native")

    def test_dockerfile_import_smokes_patched_module(self):
        dockerfile = (HERE.parent / "Dockerfile").read_text()
        self.assertIn("import tools.computer_use.cua_backend_device", dockerfile)

    def test_patch_is_idempotent_and_fails_loudly_on_drift(self):
        mod = load_patch_module()
        once = mod.patch_source(FIXTURE.read_text())
        self.assertEqual(mod.patch_source(once), once)
        with self.assertRaises(mod.PatchError):
            mod.patch_source("class Session:\n    pass\n")


if __name__ == "__main__":
    unittest.main()
