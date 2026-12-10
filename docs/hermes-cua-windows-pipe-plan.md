QUESTIONS
q: Does the next upstream stable contain PR #166262, making this patch obsolete? | assumption: Not today — stable Dec 8 digest 0e964b is upstream 2e0157dd (same as current pin, verified by running its cua_backend_device.py: no device_os/pipe code). The patch is exact-text fail-closed, so the pin bump that first contains the fix fails the build loudly until this patch is removed. Removal is part of that future bump, not this change.
q: Which cua-driver version runs on the Windows desktop at capture time? | a: Both candidates verified named-pipe capable in desktop diagnostics: bundled 0.52.0 (doctor passes, UIA+D3D11) and upstream-installed 0.73.7 on PATH/scan dir (serve + list_apps + local capture pass). The patch changes only endpoint form and path handling, version-agnostic; backend still resolves the bare `cua-driver` name inside the device shell as today.
q: Is the screenshot_out_file native-path conversion required, or does the Git Bash CLI test prove /c/... works? | a: Required. The manual CLI test passed the path as a shell argument (MSYS2 converts argv for native exes); the backend passes it inside JSON call args, which receives no conversion. Upstream PR #166262 includes the conversion for this reason; backport includes it.

# Plan: Windows named-pipe backport for device="user" computer_use (friday #504)

## Problem (verified live, 2026-12-10)

Route A device bridge: Friday on the laptop gateway calls
`computer_use(action="capture", device="user")` to drive the paired Windows
desktop. Binding and descriptor now pass, but driver start on desktop fails:

```
computer_use backend unavailable: cua-driver could not start on the user's
computer: cua-driver did not start on this computer. Cua Driver daemon is
already running on /c/Users/chong/AppData/Local/Temp/hcua-<id>.sock.
```

Desktop isolation tests (2026-12-11) prove the desktop side healthy:
`cua-driver serve --socket //./pipe/hcua-diag1` passes (status, list_apps
200 apps, local capture 161 elements + screenshot); the Unix-sock form
reproduces the exact laptop error. Root cause: pinned build's
`tools/computer_use/cua_backend_device.py` builds
`<temp>/hcua-<id>.sock` unconditionally; Windows cua-driver expects a named
pipe. Upstream fix PR #166262 (fixes #166200/#166384) is absent from current
pin (276d4468) and from stable Dec 8 (0e964bd7, same upstream 2e0157dd);
present in canary Dec 10 (upstream b8fc393c), whose pin bump breaks 4 of 5
existing fail-closed patches (verified by running them against canary).

## Goal

Capture-only `computer_use(device="user")` reaches the desktop driver:
backend builds `//./pipe/hcua-<token>` for Windows devices, heartbeat/log
paths stay real files, screenshot path is native-form for JSON args.
Interim only: patch removed at the first pin bump whose upstream already
contains the fix (fail-closed build forces that conversation).

## Approach

### 1. `modules/hermes/patches/patch-cua-device-windows-pipe.py` (new)

Fail-closed exact-text backport of upstream PR #166262 for the single file
`tools/computer_use/cua_backend_device.py`, mirroring existing patch style
(`patch_source`, `PatchError`, MARKER `# openclaw-patch:`, idempotent):

- `import re`; `from tools.user_device.paths import shell_path` (exists in pin)
- `_GIT_BASH_DRIVE_RE` + `_windows_native_path()`
- `_DeviceCuaSession.__init__`: keyword-only `device_os`; `shell_path(...)`
  normalization; token-derived `_heartbeat_path`/`_log_path`; Windows →
  `//./pipe/hcua-{token}`, else existing Unix socket construction
- `_heartbeat` → `_heartbeat_path`; `start()`/`stop()` log via `_log_path`
- `_call_tool_via_cli`: `screenshot_out_file` via `_windows_native_path`
  when `device_os == "windows"`
- `DeviceCuaBackend.__init__` + `device_backend()`: thread
  `descriptor["os"]` through as `device_os`

### 2. `modules/hermes/Dockerfile`

Copy + run the patch alongside the existing five patches (build fails
closed on upstream drift, as today).

### 3. Tests

- `modules/hermes/tests/fixtures/upstream_cua_backend_device_stable.py`:
  verbatim file from pinned image (211 lines).
- `modules/hermes/tests/test_cua_device_windows_pipe_patch.py`: fixture
  uses Unix socket; patched output has pipe branch, `device_os`,
  heartbeat/log paths, native screenshot conversion; compiles; idempotent;
  drift raises `PatchError`. RED recorded at base (dev-loop repro).
- `.github/workflows/test.yml`: add unittest step beside the other patch
  tests.

## Verification

- Unit: test above green at HEAD, RED at base (recorded).
- Image: `docker build modules/hermes` succeeds (patch applies to real
  pinned upstream file — the fail-closed proof).
- Deploy: merge → existing CI deploy to friday-laptop, same `/opt/data`
  volume. Post-deploy read-only checks:
  `grep -n "pipe" /opt/hermes/tools/computer_use/cua_backend_device.py`,
  `hermes computer-use status`, `hermes computer-use doctor`.
- Live test (user present at desktop, Ask every time unchanged): fresh
  Friday session, capture-only `device="user"`, one-time approval. Success
  = real desktop screenshot/UIA returned, reported app/title + element
  count. No clicks/typing in this change's verification.

## Rollback

Revert the commit and redeploy previous image; `/opt/data` volume
untouched by this change (no config, state, or schema edits).

## Risks

- Upstream drift: patch fails build loudly (intended), never silently.
- Canary/main drift out of scope: pin bump deferred to stable containing
  fix; patch removal rides that bump.
- Screenshot JSON path: included from PR; if capture still fails after
  socket fix, next error is reported verbatim, no scope expansion here.
