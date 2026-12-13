import importlib.util
import json
import os
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("home", Path(__file__).parents[1] / "scripts" / "home.py")
home = importlib.util.module_from_spec(spec)
spec.loader.exec_module(home)


class FakeSystem:
    """Stands in for a smart home system: a fixed device list, switches recorded."""

    name = "fake"

    class Error(Exception):
        pass

    def __init__(self):
        self.listed = 0
        self.switched = []
        self.found = [
            {"id": 1, "name": "Speaker L", "type": "plug", "on": False},
            {"id": 2, "name": "Speaker R", "type": "plug", "on": False},
            {"id": 3, "name": "Toilet Light", "type": "light", "on": True},
        ]

    def ready(self):
        return True

    def devices(self):
        self.listed += 1
        return [dict(d) for d in self.found]

    def set_on(self, device, on):
        if device["name"] == "Broken":
            raise self.Error("gateway did not answer")
        self.switched.append((device["id"], on))

    def error(self):
        return self.Error


class HomeTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.system = FakeSystem()
        patcher = patch.multiple(home, CACHE=os.path.join(self.dir.name, "devices.json"),
                                 SCENES_CACHE=os.path.join(self.dir.name, "scenes.json"), SYSTEMS=(lambda: self.system,))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_list_tags_system_and_caches(self):
        found = home.fresh(home.systems())
        self.assertEqual({d["system"] for d in found}, {"fake"})
        self.assertEqual(home.cached(), found)
        self.assertEqual(os.stat(home.CACHE).st_mode & 0o777, 0o600)

    def test_switch_uses_cache_without_listing(self):
        home.fresh(home.systems())
        self.system.listed = 0
        self.assertEqual(home.switch(["speaker l", "Speaker R"], True), ["Speaker L", "Speaker R"])
        self.assertEqual(self.system.listed, 0)
        self.assertEqual(sorted(self.system.switched), [(1, True), (2, True)])
        self.assertTrue(all(d["on"] for d in home.cached() if d["name"].startswith("Speaker")))

    def test_unknown_name_lists_afresh_once(self):
        home.fresh(home.systems())
        self.system.found.append({"id": 4, "name": "Fan", "type": "plug", "on": False})
        self.system.listed = 0
        home.switch(["fan"], True)
        self.assertEqual(self.system.listed, 1)
        self.assertEqual(self.system.switched, [(4, True)])

    def test_ambiguous_and_missing_names_list_choices(self):
        with self.assertRaisesRegex(home.HomeError, "several devices match 'speaker': Speaker L, Speaker R"):
            home.switch(["speaker"], True)
        with self.assertRaisesRegex(home.HomeError, "no devices match 'oven'"):
            home.switch(["oven"], True)
        self.assertEqual(self.system.switched, [])

    def test_failed_device_reported_others_still_switch(self):
        self.system.found.append({"id": 5, "name": "Broken", "type": "plug", "on": False})
        with self.assertRaisesRegex(home.HomeError, "Broken: gateway did not answer"):
            home.switch(["Broken", "Speaker L"], True)
        self.assertEqual(self.system.switched, [(1, True)])

    def test_nothing_set_up(self):
        self.system.ready = lambda: False
        with self.assertRaisesRegex(home.HomeError, "no smart home system set up"):
            home.systems()

    def test_cached_list_skips_systems(self):
        home.save([{"name": "Lamp", "type": "light", "on": True, "system": "fake", "id": 9}])
        with patch("builtins.print") as out:
            self.assertEqual(home.main(["list", "--cached"]), 0)
        self.assertEqual(json.loads(out.call_args[0][0]), [{"name": "Lamp", "type": "light", "on": True, "system": "fake"}])
        self.assertEqual(self.system.listed, 0)

    def test_ikea_backend_loads_from_installed_script(self):
        self.assertTrue(hasattr(home._backend("ikea"), "set_on"))


class SceneTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.system = FakeSystem()
        patcher = patch.multiple(home, CACHE=os.path.join(self.dir.name, "devices.json"),
                                 SCENES_CACHE=os.path.join(self.dir.name, "scenes.json"), SYSTEMS=(lambda: self.system,))
        patcher.start()
        self.addCleanup(patcher.stop)
        home.fresh(home.systems())

    def write_scenes(self, scenes):
        with open(home.SCENES_CACHE, "w") as f:
            json.dump(scenes, f)

    def test_scene_runs_steps_in_order(self):
        self.write_scenes({"evening": [{"on": ["Speaker L", "Speaker R"]}, {"off": ["Toilet Light"]}]})
        steps = home.scene_steps(home.load_scenes(), "evening")
        self.assertEqual(home.run_steps(steps), ["Speaker L: on", "Speaker R: on", "Toilet Light: off"])
        self.assertEqual(self.system.switched, [(1, True), (2, True), (3, False)])

    def test_scene_name_partial_and_unknown_lists_names(self):
        self.write_scenes({"evening": [{"on": ["Speaker L"]}], "morning": [{"off": ["Speaker L"]}]})
        self.assertEqual(home.scene_steps(home.load_scenes(), "even"), [{"on": ["Speaker L"]}])
        with self.assertRaisesRegex(home.HomeError, "no scene matches 'nope': evening, morning"):
            home.scene_steps(home.load_scenes(), "nope")

    def test_scene_picks_variant_by_time_of_day(self):
        self.write_scenes({"room": [
            {"when": ["06:00", "18:00"], "steps": [{"on": ["Speaker L"]}]},
            {"steps": [{"off": ["Speaker L"]}]},
        ]})
        scenes = home.load_scenes()
        self.assertEqual(home.scene_steps(scenes, "room", now=datetime(2026, 1, 1, 10, 0)), [{"on": ["Speaker L"]}])
        self.assertEqual(home.scene_steps(scenes, "room", now=datetime(2026, 1, 1, 6, 0)), [{"on": ["Speaker L"]}])
        self.assertEqual(home.scene_steps(scenes, "room", now=datetime(2026, 1, 1, 18, 0)), [{"off": ["Speaker L"]}])
        self.assertEqual(home.scene_steps(scenes, "room", now=datetime(2026, 1, 1, 5, 59)), [{"off": ["Speaker L"]}])
        self.assertTrue(home._in_window("23:00", "18:00", "06:00"))
        self.assertTrue(home._in_window("05:59", "18:00", "06:00"))
        self.assertFalse(home._in_window("12:00", "18:00", "06:00"))

    def test_scene_delay_schedules_rest_detached_and_stops(self):
        steps = [{"on": ["Speaker L"]}, {"delay": 300}, {"off": ["Speaker L"]}]
        with patch.object(home, "schedule_later") as later:
            self.assertEqual(home.run_steps(steps), ["Speaker L: on"])
        later.assert_called_once_with(300, [{"off": ["Speaker L"]}])
        self.assertEqual(self.system.switched, [(1, True)])

    def test_later_sleeps_then_runs_remaining_steps(self):
        with patch.object(home.time, "sleep") as sleep:
            self.assertEqual(home.later(5, [{"off": ["Speaker L"]}]), ["Speaker L: off"])
        sleep.assert_called_once_with(5)

    def test_missing_scenes_file_and_bad_step(self):
        with self.assertRaisesRegex(home.HomeError, "no scenes file"):
            home.load_scenes()
        self.write_scenes({"bad": [{"sideways": ["Speaker L"]}]})
        with self.assertRaisesRegex(home.HomeError, "bad step"):
            home.run_steps(home.scene_steps(home.load_scenes(), "bad"))


class BackendTest(unittest.TestCase):
    def test_every_system_script_loads_and_is_skipped_until_set_up(self):
        with tempfile.TemporaryDirectory() as d, patch.dict(os.environ, IKEA_CONFIG=f"{d}/i.json", TUYA_CONFIG=f"{d}/t.json",
                                                              BROADLINK_CONFIG=f"{d}/b.json", XIAOMI_CONFIG=f"{d}/x.json"):
            for make in home.SYSTEMS:
                system = make()
                self.assertFalse(system.ready(), system.name)
                self.assertTrue(issubclass(system.error(), Exception))


if __name__ == "__main__":
    unittest.main()
