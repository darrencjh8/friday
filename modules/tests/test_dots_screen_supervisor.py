"""The Dots live screen attaches to the browser Hermes runs, and never launches one."""

import asyncio
import importlib.util
import json
from pathlib import Path
import sys
import time
import types
import unittest
from unittest.mock import MagicMock, patch

PLUGIN = Path(__file__).parents[1] / "hermes/plugins/dots"
TASK = "task-1"
SESSION_URL = "http://127.0.0.1:9222"
RESOLVED_URL = "ws://127.0.0.1:9222/devtools/browser/abc"


class CapturedCDPInvalid(Exception):
    pass


def load_adapter():
    """Import the plugin with only the Hermes seams it needs at import time stubbed."""
    stubs = {name: MagicMock() for name in (
        "gateway", "gateway.config", "gateway.platforms", "gateway.platforms._shared",
        "gateway.platforms.event", "gateway.platforms.helpers", "hermes_constants",
    )}
    stubs["gateway.platforms.base"] = types.SimpleNamespace(BasePlatformAdapter=object, SendResult=MagicMock())
    spec = importlib.util.spec_from_file_location(
        "dots_under_test", PLUGIN / "adapter.py", submodule_search_locations=[str(PLUGIN)])
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, {**stubs, "dots_under_test": module}):
        spec.loader.exec_module(module)
    return module


class ScreenSupervisorTest(unittest.TestCase):
    def setUp(self):
        self.adapter_module = load_adapter()
        self.registry = MagicMock()
        self.session = {"cdp_url": SESSION_URL}
        self.override = ""
        self.cdp = MagicMock(task_id=TASK)
        self.cdp.call.side_effect = lambda method, *a, **k: {"result": {
            "Page.getLayoutMetrics": {"cssVisualViewport": {"clientWidth": 100, "clientHeight": 50}},
            "Page.captureScreenshot": {"data": "jpeg"},
            "Page.getNavigationHistory": {"currentIndex": 0, "entries": [{"url": "https://example.com/", "title": "T"}]},
        }[method]}

        tools = {
            "tools": MagicMock(),
            "tools.browser_supervisor": types.SimpleNamespace(SUPERVISOR_REGISTRY=self.registry),
            "tools.browser_supervisor_capture": types.SimpleNamespace(CapturedCDPInvalid=CapturedCDPInvalid),
            "tools.browser_session": types.SimpleNamespace(session_for_task=lambda task: self.session),
            "tools.browser_session_cdp": types.SimpleNamespace(
                get_cdp_override=lambda: self.override,
                get_dialog_policy_config=lambda: ("must_respond", 300.0),
                resolve_cdp_override=lambda url: RESOLVED_URL,
            ),
        }
        patcher = patch.dict(sys.modules, tools)
        patcher.start()
        self.addCleanup(patcher.stop)

        self.adapter = self.adapter_module.DotsAdapter.__new__(self.adapter_module.DotsAdapter)
        self.adapter._browser_task = TASK
        self.adapter._screen_cdp = None
        self.adapter._screen_sessions = {}
        self.adapter._screen_viewport = (1280, 720)
        self.adapter._screen_attach_warned = None
        self.adapter._screen_fit = None
        self.adapter._visible_page_session = lambda cdp: "page"

    def test_attaches_to_the_session_browser_when_no_supervisor_is_live(self):
        started = []
        self.registry.get_or_start.side_effect = lambda **kw: started.append(kw)

        def capture(task, timeout):
            if not started:
                raise CapturedCDPInvalid("no supervisor")
            return self.cdp

        self.registry.capture.side_effect = capture

        frame = self.adapter._capture_frame(1.0)

        self.assertEqual("jpeg", frame["data"])
        self.assertEqual(
            [{"task_id": TASK, "cdp_url": RESOLVED_URL, "dialog_policy": "must_respond", "dialog_timeout_s": 300.0}],
            started,
        )

    def test_cdp_override_wins_like_hermes_own_attach(self):
        self.override = "ws://override/devtools/browser/x"
        self.registry.capture.return_value = self.cdp

        self.adapter._capture_frame(1.0)

        self.assertEqual("ws://override/devtools/browser/x", self.registry.get_or_start.call_args.kwargs["cdp_url"])

    def test_no_browser_session_never_starts_anything(self):
        self.session = {}
        self.registry.capture.side_effect = CapturedCDPInvalid("no supervisor")

        self.assertIsNone(self.adapter._capture_frame(1.0))
        self.registry.get_or_start.assert_not_called()

    def test_attach_failure_warns_once_per_task_with_the_cause(self):
        self.registry.get_or_start.side_effect = OSError("connection refused")
        self.registry.capture.side_effect = CapturedCDPInvalid("no supervisor")

        with self.assertLogs(self.adapter_module.logger, "WARNING") as logs:
            self.assertIsNone(self.adapter._capture_frame(1.0))
            self.assertIsNone(self.adapter._capture_frame(1.0))

        self.assertEqual(1, len(logs.records))
        self.assertIn("connection refused", logs.output[0])


class ScreenStreamTest(unittest.TestCase):
    """The live view: page shaped like the phone while the owner drives, frames paced by the app."""

    def setUp(self):
        self.mod = load_adapter()
        tools = {
            "tools": MagicMock(),
            "tools.browser_supervisor": types.SimpleNamespace(SUPERVISOR_REGISTRY=MagicMock()),
            "tools.browser_supervisor_capture": types.SimpleNamespace(CapturedCDPInvalid=CapturedCDPInvalid),
        }
        patcher = patch.dict(sys.modules, tools)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.calls = []
        self.view = {"clientWidth": 765, "clientHeight": 380}
        self.cdp = MagicMock(task_id=TASK)
        self.cdp.call.side_effect = self.cdp_call
        self.adapter = self.mod.DotsAdapter.__new__(self.mod.DotsAdapter)
        self.adapter.name = "dots"
        self.adapter._browser_task = TASK
        self.adapter._screen_cdp = self.cdp
        self.adapter._screen_viewport = (1280, 720)
        self.adapter._screen_fit = None
        self.adapter._screen_task = None
        self.adapter._screen_wake = asyncio.Event()
        self.adapter._screen_moving_until = 0.0
        self.adapter._clients = {}
        self.adapter._outward = lambda frame: frame
        self.adapter._visible_page_session = lambda cdp: "page"

    def cdp_call(self, method, params=None, **kw):
        self.calls.append((method, params, kw.get("session_id")))
        return {"result": {
            "Page.getLayoutMetrics": {"cssVisualViewport": self.view},
            "Page.captureScreenshot": {"data": "jpeg"},
            "Page.getNavigationHistory": {"currentIndex": 0, "entries": [{"url": "https://example.com/", "title": "T"}]},
        }.get(method, {})}

    def named(self, method):
        return [c for c in self.calls if c[0] == method]

    def client(self, **state):
        ws = MagicMock(closed=False)
        ws.sent = []

        async def send_str(text):
            ws.sent.append(json.loads(text))

        ws.send_str = send_str
        self.adapter._clients[ws] = {"foreground": True, "watch": False, "takeover": False, "web": None, **state}
        return ws

    # -- Page size --------------------------------------------------------------------------------

    def test_page_takes_the_phone_size_once_and_gets_its_own_back(self):
        self.view = {"clientWidth": 380, "clientHeight": 600}
        self.adapter._capture_frame(1.0, size=(380, 600))
        self.adapter._capture_frame(1.0, size=(380, 600))
        self.assertEqual(
            [("Emulation.setDeviceMetricsOverride",
              {"width": 380, "height": 600, "deviceScaleFactor": 2, "mobile": True}, "page")],
            self.named("Emulation.setDeviceMetricsOverride"))
        self.adapter._capture_frame(0.6)
        self.assertEqual(1, len(self.named("Emulation.clearDeviceMetricsOverride")))
        self.adapter._capture_frame(0.6)
        self.assertEqual(1, len(self.named("Emulation.clearDeviceMetricsOverride")))

    def test_a_page_wider_than_the_phone_is_sent_at_phone_resolution(self):
        self.view = {"clientWidth": 1000, "clientHeight": 1500}
        self.adapter._capture_frame(1.0, size=(400, 600))
        self.assertAlmostEqual(0.4, self.named("Page.captureScreenshot")[0][1]["clip"]["scale"])
        self.assertEqual((1000, 1500), self.adapter._screen_viewport)  # taps map onto the whole page

    def test_a_new_tab_is_fitted_and_the_old_one_released(self):
        self.adapter._capture_frame(1.0, size=(380, 600))
        self.adapter._visible_page_session = lambda cdp: "popup"
        self.adapter._capture_frame(1.0, size=(380, 600))
        self.assertEqual(["page"], [c[2] for c in self.named("Emulation.clearDeviceMetricsOverride")])
        self.assertEqual(["page", "popup"], [c[2] for c in self.named("Emulation.setDeviceMetricsOverride")])

    def test_size_from_the_app_is_checked(self):
        self.assertEqual((380, 600), self.mod._screen_size({"width": 380, "height": 600}))
        for bad in ({}, {"width": 380}, {"width": "x", "height": 600}, {"width": 10, "height": 600},
                    {"width": 380, "height": 99999}, {"width": float("nan"), "height": 600}, {"width": True, "height": 600}):
            with self.subTest(frame=bad):
                self.assertIsNone(self.mod._screen_size(bad))

    watch_delay = 0.01

    # -- Stream -----------------------------------------------------------------------------------

    def stream(self, scenario, shots=None):
        """Run the real stream over fake captures while ``scenario`` plays the app."""
        captured = []

        def capture(scale, size=None):
            captured.append((scale, size))
            self.adapter._screen_fit = (self.cdp, "page", size) if size else None
            data = shots(len(captured)) if shots else "same"
            return {"data": data, "url": "u", "title": "t", "width": 1, "height": 1}

        self.adapter._capture_frame = capture
        self.released = []
        self.adapter._fit_page = lambda cdp, session, size: self.released.append(size)

        async def run():
            self.adapter._screen_wake = asyncio.Event()
            self.adapter._set_screen_watch()
            await scenario()
            for state in self.adapter._clients.values():
                state["watch"] = False
            self.adapter._screen_wake.set()
            await asyncio.wait_for(self.adapter._screen_task, 3)

        with patch.object(self.mod, "SCREEN_FPS_DELAY", self.watch_delay), patch.object(self.mod, "TAKEOVER_FPS_DELAY", 0.01):
            asyncio.run(run())
        return captured

    def test_an_unchanged_page_is_sent_once_and_only_to_the_watcher(self):
        watcher, other = self.client(watch=True), self.client()
        self.stream(lambda: asyncio.sleep(0.2))
        self.assertEqual(1, len(watcher.sent))
        self.assertEqual([], other.sent)

    def test_frames_wait_for_the_app_to_catch_up(self):
        ws = self.client(watch=True, ack=True)

        async def scenario():
            await asyncio.sleep(0.2)
            self.before = len(ws.sent)
            await self.adapter._on_frame({"type": "screen_ack", "ts": ws.sent[-1]["ts"]}, ws)
            await asyncio.sleep(0.1)

        self.stream(scenario, shots=str)
        self.assertEqual(self.mod.SCREEN_IN_FLIGHT, self.before)
        self.assertGreater(len(ws.sent), self.before)
        self.assertTrue(all(f["ack"] for f in ws.sent))

    def test_acks_do_not_speed_up_plain_watching(self):
        ws = self.client(watch=True, ack=True)

        async def scenario():
            for _ in range(20):
                await asyncio.sleep(0.01)
                if ws.sent:
                    await self.adapter._on_frame({"type": "screen_ack", "ts": ws.sent[-1]["ts"]}, ws)

        with patch.object(self, "watch_delay", 0.1):
            self.stream(scenario, shots=str)
        self.assertLessEqual(len(ws.sent), 5)

    def test_a_malformed_ack_is_ignored(self):
        ws = self.client(watch=True, ack=True, in_flight=[(5, 0.0, False)])
        for ts in ("x", None, [], {}):
            asyncio.run(self.adapter._on_frame({"type": "screen_ack", "ts": ts}, ws))
        self.assertEqual([(5, 0.0, False)], self.adapter._clients[ws]["in_flight"])

    def test_a_lost_ack_does_not_freeze_the_view(self):
        ws = self.client(watch=True, ack=True)
        with patch.object(self.mod, "SCREEN_ACK_TIMEOUT", 0.05):
            self.stream(lambda: asyncio.sleep(0.3), shots=str)
        self.assertGreater(len(ws.sent), self.mod.SCREEN_IN_FLIGHT)

    def test_an_app_without_acks_still_gets_every_change(self):
        ws = self.client(watch=True)
        self.stream(lambda: asyncio.sleep(0.2), shots=str)
        self.assertGreater(len(ws.sent), self.mod.SCREEN_IN_FLIGHT)
        self.assertNotIn("ack", ws.sent[0])

    def test_light_frames_while_the_page_moves_then_a_sharp_one(self):
        ws = self.client(watch=True, takeover=True, ack=True, size=(380, 600))

        async def scenario():
            self.adapter._screen_moving_until = time.monotonic() + 0.1
            await asyncio.sleep(0.05)
            await self.adapter._on_frame({"type": "screen_ack", "ts": ws.sent[-1]["ts"]}, ws)
            await asyncio.sleep(0.2)

        scales = [scale for scale, size in self.stream(scenario) if size == (380, 600)]
        self.assertEqual(self.mod.SCREEN_LIGHT, scales[0])
        self.assertEqual(1.0, scales[-1])

    def test_sharp_frames_leave_room_on_a_slow_link(self):
        ws = self.client(watch=True, takeover=True, ack=True, size=(380, 600))

        async def scenario():
            await asyncio.sleep(0.1)
            self.assertEqual(1, len(ws.sent))  # nothing piles up behind a sharp frame
            await self.adapter._on_frame({"type": "screen_ack", "ts": ws.sent[-1]["ts"]}, ws)
            await asyncio.sleep(0.1)
            self.assertEqual(1, len(ws.sent))  # it took 0.1 s: the next one waits three times that
            await asyncio.sleep(0.35)
            self.assertEqual(2, len(ws.sent))

        self.stream(scenario, shots=str)

    def test_the_page_is_released_when_the_app_leaves(self):
        self.client(watch=True, takeover=True, ack=True, size=(380, 600))
        self.stream(lambda: asyncio.sleep(0.05))
        self.assertEqual([None], self.released)

    def test_an_old_app_keeps_the_wide_page(self):
        self.client(watch=True, takeover=True)
        captured = self.stream(lambda: asyncio.sleep(0.05))
        self.assertEqual({(self.mod.SCREEN_SCALE, None)}, set(captured))

    def test_input_captures_at_once(self):
        self.client(watch=True, takeover=True, ack=True, size=(380, 600))
        asyncio.run(self.adapter._screen_input({"action": "scroll", "x": 0.5, "y": 0.5, "dy": 0.1}))
        self.assertTrue(self.adapter._screen_wake.is_set())
        self.assertGreater(self.adapter._screen_moving_until, time.monotonic())


if __name__ == "__main__":
    unittest.main()
