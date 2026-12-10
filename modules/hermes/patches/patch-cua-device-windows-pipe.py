#!/usr/bin/env python3
"""Build-time patch for upstream tools/computer_use/cua_backend_device.py: Windows named-pipe endpoint.

The pinned build constructs a Unix socket path (<temp>/hcua-<id>.sock) unconditionally for
``computer_use(device="user")``. On a Windows desktop, ``cua-driver.exe`` expects a named pipe
(``//./pipe/hcua-<id>``), so the daemon never starts and capture fails before any screenshot
(upstream NousResearch/hermes-agent #166200/#166384). This backports upstream PR #166262 for
this one file: thread ``device_os`` from the device descriptor, use the named-pipe form on
Windows, decouple heartbeat/log paths from the socket, and pass a native Windows path for
``screenshot_out_file`` inside JSON call args.

Remove this patch at the first pin bump whose upstream already contains the fix: the exact-text
anchors below then fail the build loudly instead of silently double-patching.

Usage: patch-cua-device-windows-pipe.py [path]   (default /opt/hermes/tools/computer_use/cua_backend_device.py)
Idempotent; exits non-zero if the upstream text has drifted.
"""

import sys
from pathlib import Path

DEFAULT_PATH = "/opt/hermes/tools/computer_use/cua_backend_device.py"
MARKER = "# openclaw-patch: windows named-pipe device cua endpoint"

REPLACEMENTS = [
    (
        "import os\nimport shlex\n",
        "import os\nimport re\nimport shlex\n",
    ),
    (
        "from tools.user_device.binding import env_route_for_task\n",
        "from tools.user_device.binding import env_route_for_task\n"
        "from tools.user_device.paths import shell_path\n",
    ),
    (
        '    {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})) + "\\n"\n',
        '    {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})) + "\\n"\n'
        + MARKER + "\n"
        '_GIT_BASH_DRIVE_RE = re.compile(r"^/([A-Za-z])(?:/(.*))?$")\n'
        "\n"
        "\n"
        "def _windows_native_path(shell_dir: str) -> str:\n"
        '    """Convert a Git '
        'Bash drive path (``/c/Users/...``) to ``C:/Users/...`` for native Windows binaries."""\n'
        "    match = _GIT_BASH_DRIVE_RE.match(shell_dir)\n"
        "    if not match:\n"
        "        return shell_dir\n"
        '    drive, rest = match.group(1).upper(), match.group(2) or ""\n'
        '    return f"{drive}:/{rest}" if rest else f"{drive}:/"\n',
    ),
    (
        "    def __init__(self, env_for_call: Callable[[], "
        "Any], temp_dir: str, permission_mode: str) -> None:\n"
        "        super().__init__(bridge=_AsyncBridge())  # never started: this transport is the device's shell\n"
        "        self._env_for_call = env_for_call\n"
        "        self._permission_mode = permission_mode\n"
        '        self._temp_dir = temp_dir.rstrip("/") or "/tmp"  # no-tmp: ok — the user\'s computer\'s temp dir\n'
        "        # A "
        "Unix socket path is capped near 104 bytes (SUN_LEN): a deep temp dir falls back to /tmp.\n"
        '        sock_dir = self._temp_dir if len(self._temp_dir) <= _SOCKET_DIR_MAX else "/tmp"  # no-tmp: ok — on the user\'s computer\n'
        '        self._socket = f"{sock_dir}/hcua-{uuid.uuid4().hex[:10]}.sock"\n',
        "    def __init__(\n"
        "        self,\n"
        "        env_for_call: Callable[[], "
        "Any],\n"
        "        temp_dir: str,\n"
        "        permission_mode: str,\n"
        "        *,\n"
        '        device_os: str = "",\n'
        "    ) -> None:\n"
        "        super().__init__(bridge=_AsyncBridge())  # never started: this transport is the device's shell\n"
        "        self._env_for_call = env_for_call\n"
        "        self._permission_mode = permission_mode\n"
        '        self._device_os = str(device_os or "").strip().lower()\n'
        '        self._temp_dir = shell_path(temp_dir, windows=(self._device_os == "windows")).rstrip("/") or "/tmp"  # no-tmp: ok — the user\'s computer\'s temp dir\n'
        "        token = uuid.uuid4().hex[:10]\n"
        '        self._heartbeat_path = f"{self._temp_dir}/hcua-{token}.alive"\n'
        '        self._log_path = f"{self._temp_dir}/hcua-{token}.log"\n'
        '        if self._device_os == "windows":\n'
        "            # Forward slashes survive Git "
        "Bash"
        "/MSYS2 argv passing intact (\\\\.\\pipe\\... loses a leading \\).\n"
        '            self._socket = f"//./pipe/hcua-{token}"\n'
        "        else:\n"
        "            # A "
        "Unix socket path is capped near 104 bytes (SUN_LEN): a deep temp dir falls back to /tmp.\n"
        '            sock_dir = self._temp_dir if len(self._temp_dir) <= _SOCKET_DIR_MAX else "/tmp"  # no-tmp: ok — on the user\'s computer\n'
        '            self._socket = f"{sock_dir}/hcua-{token}.sock"\n',
    ),
    (
        '        return shlex.quote(self._socket + ".alive")\n',
        "        return shlex.quote(self._heartbeat_path)\n",
    ),
    (
        "            serve = (f\"touch {self._heartbeat}; {self._driver('status')} >/dev/null 2>&1 || \"\n"
        "                     f\"{{ nohup sh -c {shlex.quote(self._watched_serve())}\"\n"
        "                     f\" >{shlex.quote(self._socket + '.log')} 2>&1 </dev/null & }}\\n\"\n"
        "                     f\"for _ in $(seq 1 60); do {self._driver('status')} >/dev/null 2>&1 && exit 0; sleep 0.5; done\\n\"\n"
        "                     f\"echo 'cua-driver did not start on this computer'; tail -5 {shlex.quote(self._socket + '.log')}; exit 1\")\n",
        "            log = shlex.quote(self._log_path)\n"
        "            serve = (f\"touch {self._heartbeat}; {self._driver('status')} >/dev/null 2>&1 || \"\n"
        "                     f\"{{ nohup sh -c {shlex.quote(self._watched_serve())}\"\n"
        "                     f\" >{log} 2>&1 </dev/null & }}\\n\"\n"
        "                     f\"for _ in $(seq 1 60); do {self._driver('status')} >/dev/null 2>&1 && exit 0; sleep 0.5; done\\n\"\n"
        "                     f\"echo 'cua-driver did not start on this computer'; tail -5 {log}; exit 1\")\n",
    ),
    (
        "                          f\"{shlex.quote(self._socket + '.log')}\", timeout=15)\n",
        "                          f\"{shlex.quote(self._log_path)}\", timeout=15)\n",
    ),
    (
        "            remote_shot = call_args.setdefault(\"screenshot_out_file\",\n"
        "                                               f\"{self._temp_dir}/hermes-cua-shot-{uuid.uuid4().hex[:12]}.png\")\n",
        "            shot_dir = _windows_native_path(self._temp_dir) if self._device_os == \"windows\" else self._temp_dir\n"
        "            remote_shot = call_args.setdefault(\"screenshot_out_file\",\n"
        "                                               f\"{shot_dir.rstrip('/')}/hermes-cua-shot-{uuid.uuid4().hex[:12]}.png\")\n",
    ),
    (
        "    def __init__(self, env_for_call: Callable[[], "
        "Any], temp_dir: str, permission_mode: str = \"standard\") -> None:\n",
        "    def __init__(\n"
        "        self,\n"
        "        env_for_call: Callable[[], "
        "Any],\n"
        "        temp_dir: str,\n"
        "        permission_mode: str = \"standard\",\n"
        "        *,\n"
        '        device_os: str = "",\n'
        "    ) -> None:\n",
    ),
    (
        '        self._session = _DeviceCuaSession(env_for_call, temp_dir, "standard")\n',
        '        self._session = _DeviceCuaSession(env_for_call, temp_dir, "standard", device_os=device_os)\n',
    ),
    (
        "    temp_dir = str(route.descriptor.get(\"temp_dir\") or \"/tmp\")  # no-tmp: ok — the user's computer's temp dir\n"
        "    return DeviceCuaBackend(lambda: _get_file_ops(device_task).env, temp_dir, permission_mode)\n",
        "    temp_dir = str(route.descriptor.get(\"temp_dir\") or \"/tmp\")  # no-tmp: ok — the user's computer's temp dir\n"
        '    device_os = str(route.descriptor.get("os") or "")\n'
        "    return DeviceCuaBackend(lambda: _get_file_ops(device_task).env, temp_dir, permission_mode, device_os=device_os)\n",
    ),
]


class PatchError(
    Exception
):
    pass


def patch_source(text: str) -> str:
    if MARKER in text:
        return text
    for old, new in REPLACEMENTS:
        if text.count(old) != 1:
            raise PatchError(f"upstream text not found exactly once: {old[:70]!r}; update the patch")
        text = text.replace(old, new)
    return text


def main(argv) -> int:
    path = Path(argv[1] if len(argv) > 1 else DEFAULT_PATH)
    try:
        path.write_text(patch_source(path.read_text(encoding="utf-8")), encoding="utf-8")
    except (
        PatchError,
        OSError,
    ) as exc:
        print(f"patch-cua-device-windows-pipe: {exc}", file=sys.stderr)
        return 1
    print(f"patch-cua-device-windows-pipe: patched {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
