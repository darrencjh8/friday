"""Cron sessions recall Mnemosyne memory but never write it; proactive-tick is seeded to use it.

The patch is applied to a stand-in provider module with the same method names
the pinned mnemosyne-hermes 0.7.1 provider has, because the real plugin is not
installed in CI. The pinned-hash guard is what binds the patch to the real file.
"""

import hashlib
import importlib.util
import json
import os
import re
import shutil
import sqlite3
import subprocess
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
PATCH_PATH = HERE.parent / "patches" / "patch-mnemosyne-cron-readonly.py"
SEED = (HERE.parent / "50-seed-defaults").read_text(encoding="utf-8")
DOCKERFILE = (HERE.parent / "Dockerfile").read_text(encoding="utf-8")
TICK_SCRIPT = HERE.parent / "scripts" / "proactive-tick.py"
PLUGIN_PATH = HERE.parent / "plugins" / "mnemosyne-cron-readonly" / "__init__.py"
BEAM_PATCH_PATH = HERE.parent / "patches" / "patch-mnemosyne-degrade-savepoint.py"

STUB = '''
import json

DEFAULT_SKIP = {"cron", "flush", "subagent", "background", "skill_loop"}


class MnemosyneMemoryProvider:
    def __init__(self, configured=None):
        self._skip_contexts = set(DEFAULT_SKIP)
        self._configured = configured
        self._agent_context = "primary"
        self.writes = []
        self.active = False

    def _read_config_key(self, key):
        return self._configured if key == "skip_contexts" else None

    def initialize(self, session_id, **kwargs):
        self._agent_context = kwargs.get("agent_context", "primary")
        raw = kwargs.get("skip_contexts")
        if raw is None:
            raw = self._read_config_key("skip_contexts")
        if raw is not None:
            self._skip_contexts = set(raw.split(",")) if isinstance(raw, str) else set(raw)
        self.active = self._agent_context not in self._skip_contexts

    def sync_turn(self, user_content, assistant_content, *, session_id="", messages=None):
        self.writes.append(("sync_turn", user_content))

    def on_session_end(self, messages):
        self.writes.append(("on_session_end", len(messages)))

    def on_memory_write(self, action, target, content):
        self.writes.append(("on_memory_write", content))

    def handle_tool_call(self, tool_name, args, **kwargs):
        self.writes.append((tool_name, args))
        return json.dumps({"ok": tool_name})
'''


def load_patch_module():
    spec = importlib.util.spec_from_file_location("patch_mnemosyne_cron_readonly", PATCH_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def patched_provider_class():
    mod = load_patch_module()
    text = mod.patch(STUB, expected_sha256=hashlib.sha256(STUB.encode("utf-8")).hexdigest())
    ns = {}
    exec(compile(text, "mnemosyne_hermes/__init__.py", "exec"), ns)
    return ns["MnemosyneMemoryProvider"]


class PatchGuardTest(unittest.TestCase):
    def test_refuses_a_module_that_is_not_the_pinned_one(self):
        mod = load_patch_module()
        with self.assertRaises(mod.PatchError):
            mod.patch(STUB)

    def test_is_idempotent(self):
        mod = load_patch_module()
        digest = hashlib.sha256(STUB.encode("utf-8")).hexdigest()
        once = mod.patch(STUB, expected_sha256=digest)
        self.assertEqual(mod.patch(once, expected_sha256=digest), once)
        self.assertEqual(once.count(mod.MARKER), 1)

    def test_cli_leaves_an_unpinned_file_untouched_and_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "__init__.py"
            path.write_text(STUB, encoding="utf-8")
            result = subprocess.run(["python3", str(PATCH_PATH), str(path)], text=True, capture_output=True)
            self.assertEqual(result.returncode, 1)
            self.assertIn("not the pinned 0.7.1", result.stderr)
            self.assertEqual(path.read_text(encoding="utf-8"), STUB)


def load_stub_module(path):
    spec = importlib.util.spec_from_file_location("mnemosyne_hermes", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class InProcessApplyTest(unittest.TestCase):
    """A dependency rebuild after boot leaves the live module unpatched and already
    imported by the gateway, so the patch is applied to the loaded module too."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "__init__.py"
        self.path.write_text(STUB, encoding="utf-8")
        self.digest = hashlib.sha256(STUB.encode("utf-8")).hexdigest()
        self.patch = load_patch_module()

    def tearDown(self):
        self.tmp.cleanup()

    def cron_provider(self, module):
        p = module.MnemosyneMemoryProvider()
        p.initialize("s1", agent_context="cron")
        return p

    def test_patches_the_loaded_class_and_the_file(self):
        module = load_stub_module(self.path)
        self.patch.apply(module, expected_sha256=self.digest)
        p = self.cron_provider(module)
        self.assertTrue(p.active)
        p.sync_turn("CRON PROMPT", "[SILENT]")
        self.assertEqual(p.writes, [])
        self.assertEqual(self.path.read_text(encoding="utf-8").count(self.patch.MARKER), 1)

    def test_is_idempotent_in_process(self):
        module = load_stub_module(self.path)
        self.patch.apply(module, expected_sha256=self.digest)
        once = module.MnemosyneMemoryProvider.sync_turn
        self.patch.apply(module, expected_sha256=self.digest)
        self.assertIs(module.MnemosyneMemoryProvider.sync_turn, once)
        self.assertEqual(self.path.read_text(encoding="utf-8").count(self.patch.MARKER), 1)

    def test_a_module_loaded_from_a_patched_file_is_not_wrapped_twice(self):
        self.path.write_text(self.patch.patch(STUB, expected_sha256=self.digest), encoding="utf-8")
        module = load_stub_module(self.path)
        before = module.MnemosyneMemoryProvider.sync_turn
        self.patch.apply(module, expected_sha256=self.digest)
        self.assertIs(module.MnemosyneMemoryProvider.sync_turn, before)

    def test_an_unpinned_module_is_left_alone(self):
        module = load_stub_module(self.path)
        before = module.MnemosyneMemoryProvider.sync_turn
        with self.assertRaises(self.patch.PatchError):
            self.patch.apply(module)
        self.assertIs(module.MnemosyneMemoryProvider.sync_turn, before)
        self.assertEqual(self.path.read_text(encoding="utf-8"), STUB)


class PluginTest(unittest.TestCase):
    def load_plugin(self):
        spec = importlib.util.spec_from_file_location("friday_mnemosyne_cron_readonly", PLUGIN_PATH)
        plugin = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(plugin)
        plugin.PATCH = PATCH_PATH
        return plugin

    def test_register_applies_the_patch_to_the_live_module(self):
        import sys
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "__init__.py"
            path.write_text(STUB, encoding="utf-8")
            module = load_stub_module(path)
            plugin = self.load_plugin()
            plugin.EXPECTED_SHA256 = hashlib.sha256(STUB.encode("utf-8")).hexdigest()
            sys.modules["mnemosyne_hermes"] = module
            try:
                plugin.register(object())
            finally:
                del sys.modules["mnemosyne_hermes"]
            p = module.MnemosyneMemoryProvider()
            p.initialize("s1", agent_context="cron")
            self.assertTrue(p.active)

    def test_register_never_raises(self):
        import sys
        plugin = self.load_plugin()
        sys.modules["mnemosyne_hermes"] = None  # import fails: plugin not installed
        try:
            plugin.register(object())
        finally:
            del sys.modules["mnemosyne_hermes"]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "__init__.py"
            path.write_text(STUB, encoding="utf-8")
            sys.modules["mnemosyne_hermes"] = load_stub_module(path)
            try:
                with self.assertLogs(level="WARNING"):
                    plugin.register(object())  # hash mismatch: logged, not raised
            finally:
                del sys.modules["mnemosyne_hermes"]


class CronReadOnlyTest(unittest.TestCase):
    def provider(self, context, configured=None):
        cls = patched_provider_class()
        p = cls(configured)
        p.initialize("s1", agent_context=context, platform=context)
        return p

    def test_cron_initializes_instead_of_being_skipped(self):
        p = self.provider("cron")
        self.assertTrue(p.active)
        self.assertNotIn("cron", p._skip_contexts)
        self.assertEqual(p._skip_contexts, {"flush", "subagent", "background", "skill_loop"})

    def test_cron_keeps_an_operator_skip_list_minus_cron(self):
        p = self.provider("cron", configured="cron,subagent")
        self.assertEqual(p._skip_contexts, {"subagent"})

    def test_cron_write_hooks_are_no_ops(self):
        p = self.provider("cron")
        p.sync_turn("CRON PROMPT", "[SILENT]", session_id="s1")
        p.on_session_end([{"role": "user"}])
        p.on_memory_write("add", "memory", "x")
        self.assertEqual(p.writes, [])

    def test_cron_allows_read_tools_and_blocks_every_other_tool(self):
        p = self.provider("cron")
        self.assertEqual(json.loads(p.handle_tool_call("mnemosyne_recall_canonical", {"category": "goal"})),
                         {"ok": "mnemosyne_recall_canonical"})
        self.assertEqual(json.loads(p.handle_tool_call("mnemosyne_recall", {"query": "car"})),
                         {"ok": "mnemosyne_recall"})
        for tool in ("mnemosyne_remember", "mnemosyne_remember_canonical", "mnemosyne_forget",
                     "mnemosyne_sleep", "mnemosyne_some_future_tool"):
            self.assertIn("read-only in cron", json.loads(p.handle_tool_call(tool, {}))["error"])
        self.assertEqual([w[0] for w in p.writes], ["mnemosyne_recall_canonical", "mnemosyne_recall"])

    def test_chat_sessions_are_unchanged(self):
        p = self.provider("primary")
        self.assertIn("cron", p._skip_contexts)
        p.sync_turn("hi", "hello", session_id="s1")
        p.handle_tool_call("mnemosyne_remember", {"content": "x"})
        self.assertEqual([w[0] for w in p.writes], ["sync_turn", "mnemosyne_remember"])

    def test_other_skipped_contexts_stay_skipped(self):
        self.assertFalse(self.provider("subagent").active)


BLOCKS = re.findall(r"<<'PYEOF'[^\n]*\n(.*?)\nPYEOF", SEED, re.DOTALL)
TICK_SEED = next(b for b in BLOCKS if '"proactive-tick"' in b)


class ProactiveTickSeedTest(unittest.TestCase):
    def run_seed(self, jobs):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "jobs.json"
            path.write_text(json.dumps({"jobs": jobs}), encoding="utf-8")
            result = subprocess.run(["python3", "-c", TICK_SEED.replace("/opt/data/cron/jobs.json", str(path))],
                                    text=True, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            return json.loads(path.read_text(encoding="utf-8"))["jobs"]

    def test_new_install_gets_an_hourly_script_gated_attached_job(self):
        [job] = self.run_seed([])
        self.assertEqual(job["name"], "proactive-tick")
        self.assertEqual(job["script"], "proactive-tick.py")
        self.assertEqual(job["schedule"]["expr"], "0 8-21 * * *")
        self.assertIs(job["attach_to_session"], True)
        self.assertNotIn("skills", job)
        self.assertNotIn("context_from", job)
        self.assertEqual(job["deliver"], "dots")
        self.assertIn("[SILENT]", job["prompt"])
        self.assertIn("[CRON_FAILURE]", job["prompt"])

    def test_existing_job_keeps_operator_schedule_and_gets_managed_fields(self):
        mine = {"id": "abc", "name": "proactive-tick", "prompt": "old", "attach_to_session": False,
                "schedule": {"kind": "cron", "expr": "0 12 * * *"}, "enabled": False, "deliver": "local"}
        [job] = self.run_seed([mine])
        self.assertEqual(job["id"], "abc")
        self.assertEqual(job["schedule"]["expr"], "0 12 * * *")
        self.assertIs(job["enabled"], False)
        self.assertEqual(job["deliver"], "dots")
        self.assertIs(job["attach_to_session"], True)
        self.assertEqual(job["script"], "proactive-tick.py")
        self.assertNotEqual(job["prompt"], "old")


# Stand-ins the pre-check imports or runs from its own directory. Each reads
# its canned data from $FAKE_DIR so a test controls mail, tasks and login.
FAKE_GOOGLE = '''
import json, os
FAKE = os.environ["FAKE_DIR"]
def enabled():
    return os.path.exists(os.path.join(FAKE, "google-on"))
def _load(name):
    if os.path.exists(os.path.join(FAKE, "google-down")):
        raise RuntimeError("Google token expired or revoked. Run `google login` again interactively to reconnect.")
    path = os.path.join(FAKE, name)
    return json.load(open(path)) if os.path.exists(path) else []
def list_messages(after_ms=0, limit=20):
    return [m for m in _load("mail.json") if m["received_ms"] > after_ms][:limit]
def list_events(days=14):
    return _load("events.json")
'''
FAKE_GTASKS = '''
import os, sys
path = os.path.join(os.environ["FAKE_DIR"], "tasks.json")
if not os.path.exists(path):
    sys.exit("List not found: Friday")
print(open(path).read())
'''


class ProactiveTickScriptTest(unittest.TestCase):
    """The pre-check prints only what is new; empty output means the agent never runs."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        self.scripts = self.home / "scripts"
        self.scripts.mkdir()
        shutil.copy(TICK_SCRIPT, self.scripts / "proactive-tick.py")
        shutil.copy(TICK_SCRIPT.parent / "tracker.py", self.scripts / "tracker.py")
        (self.scripts / "gmail.py").write_text(FAKE_GOOGLE)
        (self.scripts / "gcal.py").write_text(FAKE_GOOGLE)
        (self.scripts / "gtasks.py").write_text(FAKE_GTASKS)
        data = self.home / "mnemosyne" / "data"
        data.mkdir(parents=True)
        # Fixture wiki page: proactive-tick loads Friday's list name from
        # entities/friday-agent.md at runtime (friday-os#93).
        agent = self.home / "home" / "wiki" / "entities"
        agent.mkdir(parents=True)
        (agent / "friday-agent.md").write_text(
            "- **Friday task list:** Friday owns a Google Tasks list named `Friday`\n"
            "- **Reminder task list:** Google Tasks list named `Planned`\n",
            encoding="utf-8")
        self.db = sqlite3.connect(data / "mnemosyne.db")
        self.db.execute("CREATE TABLE canonical_facts (id INTEGER PRIMARY KEY, owner_id TEXT, category TEXT,"
                        " name TEXT, body TEXT, valid_until TEXT)")

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def slot(self, category, name, body, valid_until=None):
        self.db.execute("INSERT INTO canonical_facts (owner_id, category, name, body, valid_until)"
                        " VALUES ('o', ?, ?, ?, ?)", (category, name, body, valid_until))
        self.db.commit()

    def module(self, marker=True, env="b", live=True):
        venv = self.home / "installs/a/environments" / env / "venv"
        site = venv / "lib/python3.14/site-packages/mnemosyne_hermes"
        site.mkdir(parents=True, exist_ok=True)
        (site / "__init__.py").write_text("x = 1\n" + ("# friday-patch: mnemosyne read-only in cron\n" if marker else ""))
        if live:
            facts = {"packages": {"venv": {"environment": str(venv)}}, "schema": 1}
            (self.home / "installs/a/facts.json").write_text(json.dumps(facts))

    def tick(self):
        env = {k: v for k, v in os.environ.items() if k != "MNEMOSYNE_DATA_DIR"}
        result = subprocess.run(["python3", str(self.scripts / "proactive-tick.py")], text=True,
                                capture_output=True,
                                env={**env, "HERMES_HOME": str(self.home), "FAKE_DIR": str(self.home)})
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def test_nothing_due_prints_nothing(self):
        self.module()
        self.assertEqual(self.tick(), "")
        self.slot("goal", "future", "status: active\ncheck_in: 2999-01-01")
        self.slot("goal", "paused", "status: paused\ncheck_in: daily")
        self.slot("goal", "old", "status: active\ncheck_in: daily", valid_until="2026-01-01")
        self.assertEqual(self.tick(), "")

    def test_due_goal_is_raised_once_a_day_with_preferences(self):
        self.module()
        self.slot("goal", "car-fund", "status: active\ncheck_in: 2026-01-01\nkeywords: car")
        self.slot("goal", "gym", "status: active\ncheck_in: weekly\nupdated: 2026-01-01")
        self.slot("goal", "fresh", "status: active\ncheck_in: weekly\nupdated: 2999-01-01")
        self.slot("notify", "preferences", "no dividend pings")
        out = self.tick()
        self.assertIn("goal `car-fund`", out)
        self.assertIn("goal `gym`", out)
        self.assertNotIn("fresh", out)
        self.assertIn("## notify preferences\nno dividend pings", out)
        self.assertEqual(self.tick(), "")

    def wiki_page(self, text):
        page = self.home / "home" / "wiki" / "concepts" / "notify-preferences.md"
        page.parent.mkdir(parents=True, exist_ok=True)
        page.write_text(text)

    def test_notify_preferences_come_from_the_wiki_page(self):
        self.module()
        self.slot("goal", "car-fund", "status: active\ncheck_in: 2026-01-01")
        self.slot("notify", "preferences", "old slot line")
        self.wiki_page("---\ntitle: Notify preferences\n---\n# Notify preferences\n\nIntro.\n\n"
                       "## Rules\n- no dividend pings\n- quiet before 9am\n\n## Related\n- [[x]]\n")
        out = self.tick()
        self.assertIn("## notify preferences\n- no dividend pings\n- quiet before 9am", out)
        self.assertNotIn("old slot line", out)
        self.assertNotIn("[[x]]", out)

    def test_a_page_without_rules_falls_back_to_the_slot(self):
        self.module()
        self.slot("goal", "car-fund", "status: active\ncheck_in: 2026-01-01")
        self.slot("notify", "preferences", "slot line")
        self.wiki_page("# Notify preferences\n\nNo rules section yet.\n")
        self.assertIn("## notify preferences\nslot line", self.tick())

    def test_missing_patch_alerts_once_a_day(self):
        self.module(marker=False)
        out = self.tick()
        self.assertIn("ALERT: the Mnemosyne cron read-only patch is not applied", out)
        self.assertEqual(self.tick(), "")

    def test_an_unpatched_leftover_environment_does_not_alert(self):
        self.module(marker=False, env="old", live=False)
        self.module(env="new")
        self.assertEqual(self.tick(), "")

    def fake(self, name, data):
        (self.home / name).write_text(json.dumps(data) if not isinstance(data, str) else data)

    def test_mail_is_off_until_google_login_grants_it_and_starts_from_now(self):
        self.module()
        self.fake("mail.json", [{"id": "old", "received_ms": 1, "from": "a", "subject": "old", "date": "",
                                 "snippet": ""}])
        self.assertEqual(self.tick(), "")  # no Gmail grant: source off
        self.fake("google-on", "x")
        self.assertEqual(self.tick(), "")  # first tick only sets the cursor
        later = int(__import__("time").time() * 1000) + 60_000
        self.fake("mail.json", [{"id": "m1", "received_ms": later, "from": "landlord@example.com",
                                 "subject": "Lease renewal", "date": "", "snippet": "please sign by Friday"}])
        self.fake("tasks.json", [{"id": "t1", "title": "Pay water bill", "status": "needsAction",
                                  "notes": "gmail:abc"}])
        out = self.tick()
        self.assertIn("mail id=m1 | from: landlord@example.com | subject: Lease renewal", out)
        self.assertIn("snippet: please sign by Friday", out)
        self.assertIn("## Friday tasks (open)\n- [id=t1] Pay water bill — gmail:abc", out)
        self.assertEqual(self.tick(), "")  # each message is reported once

    def test_expired_google_login_alerts_once_a_day(self):
        self.module()
        self.fake("google-on", "x")
        self.tick()
        self.fake("google-down", "x")
        out = self.tick()
        self.assertIn("ALERT: source mail failed: Google token expired or revoked. Run `google login`", out)
        self.assertIn("ALERT: source calendar failed", out)
        self.assertEqual(self.tick(), "")

    def test_calendar_reports_changes_once_and_agenda_once_a_day(self):
        import datetime
        self.module()
        self.fake("google-on", "x")
        at = lambda hours: (datetime.datetime.now(datetime.timezone.utc)
                            + datetime.timedelta(hours=hours)).isoformat()
        dentist = {"id": "e1", "status": "confirmed", "summary": "Dentist", "location": "Clinic",
                   "start": at(48), "end": at(49)}
        standup = {"id": "e2", "status": "confirmed", "summary": "Standup", "start": at(72), "end": at(73)}
        self.fake("events.json", [dentist, standup])
        self.assertEqual(self.tick(), "")  # first tick takes the baseline only
        lunch = {"id": "e3", "status": "confirmed", "summary": "Lunch with client", "start": at(5), "end": at(6)}
        scrolled_in = {"id": "e4", "status": "confirmed", "summary": "Far away", "start": at(24 * 15),
                       "end": at(24 * 15 + 1)}
        self.fake("events.json", [dict(dentist, start=at(50), end=at(51)), lunch, scrolled_in])
        out = self.tick()
        self.assertIn("new event - ", out)
        self.assertIn("Lunch with client", out)
        self.assertIn("changed event ", out)
        self.assertIn("cancelled event - ", out)
        self.assertIn("Standup", out)
        self.assertNotIn("Far away", out)
        self.assertIn("agenda, next 24 hours:", out)
        self.assertEqual(self.tick(), "")  # changes reported once, agenda once a day

    def test_mail_wake_carries_the_next_day_of_calendar(self):
        import datetime
        self.module()
        self.fake("google-on", "x")
        self.tick()
        soon = (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=3)).isoformat()
        self.fake("events.json", [{"id": "e1", "status": "confirmed", "summary": "Flight", "start": soon,
                                   "end": soon}])
        self.tick()  # new event plus agenda
        later = int(__import__("time").time() * 1000) + 60_000
        self.fake("mail.json", [{"id": "m1", "received_ms": later, "from": "airline@example.com",
                                 "subject": "Gate change", "date": "", "snippet": ""}])
        out = self.tick()
        self.assertIn("## calendar (next 24 hours)\n- ", out)
        self.assertIn("Flight", out)

    def test_due_friday_task_is_raised_once_a_day(self):
        self.module()
        self.fake("tasks.json", [
            {"id": "t1", "title": "Renew passport", "status": "needsAction", "due": "2026-01-01T00:00:00.000Z"},
            {"id": "t2", "title": "Later thing", "status": "needsAction", "due": "2999-01-01T00:00:00.000Z"},
            {"id": "t3", "title": "Done thing", "status": "completed", "due": "2026-01-01T00:00:00.000Z"}])
        out = self.tick()
        self.assertIn("due: - [id=t1] Renew passport (due 2026-01-01)", out)
        self.assertNotIn("due: - [id=t2]", out)
        self.assertNotIn("Done thing", out)
        self.assertEqual(self.tick(), "")

    def test_never_writes_the_memory_db(self):
        self.module()
        self.slot("goal", "car-fund", "status: active\ncheck_in: daily")
        before = self.db.execute("SELECT * FROM canonical_facts").fetchall()
        self.tick()
        self.assertEqual(self.db.execute("SELECT * FROM canonical_facts").fetchall(), before)


# --- Degrade savepoint patch (friday-os#345) ---
# mnemosyne-memory 3.15.1 degrade_episodic opens SAVEPOINT degrade_row, updates
# the row, then refreshes its embedding via _vec_insert, whose _vec_table_insert
# commits the whole transaction -- destroying the savepoint, so RELEASE raises
# "no such savepoint: degrade_row" on every degraded row. The stub below keeps
# that exact shape: _vec_table_insert really commits when commit=True.
BEAM_STUB = '''
def _vec_table_insert(conn, table, rowid, embedding, *, commit=True):
    conn.execute(f"INSERT INTO {table} (rowid, embedding) VALUES (?, ?)",
                 (rowid, str(embedding)))
    if commit:
        conn.commit()


def _vec_insert(conn, rowid, embedding):
    _vec_table_insert(conn, "vec_episodes", rowid, embedding)
'''


def load_beam_patch_module():
    spec = importlib.util.spec_from_file_location(
        "patch_mnemosyne_degrade_savepoint", BEAM_PATCH_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def load_beam_stub_module(path):
    spec = importlib.util.spec_from_file_location("mnemosyne.core.beam", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class DegradeSavepointPatchTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "beam.py"
        self.path.write_text(BEAM_STUB, encoding="utf-8")
        self.digest = hashlib.sha256(BEAM_STUB.encode("utf-8")).hexdigest()
        self.patch = load_beam_patch_module()
        self.db_path = str(Path(self.tmp.name) / "memory.db")
        conn = sqlite3.connect(self.db_path)
        conn.execute("CREATE TABLE episodic_memory (id TEXT, content TEXT, tier INTEGER)")
        conn.execute("CREATE TABLE vec_episodes (rowid INTEGER, embedding TEXT)")
        conn.executemany("INSERT INTO episodic_memory VALUES (?, ?, 1)",
                         [("a", "old a"), ("b", "old b")])
        conn.commit()
        conn.close()

    def tearDown(self):
        self.tmp.cleanup()

    def degrade_one(self, module, row_id, rowid):
        """The degrade_episodic per-row shape: savepoint, update, vec, release."""
        conn = sqlite3.connect(self.db_path)
        try:
            cursor = conn.cursor()
            cursor.execute("SAVEPOINT degrade_row")
            cursor.execute(
                "UPDATE episodic_memory SET content = ?, tier = 2 WHERE id = ?",
                (f"new {row_id}", row_id))
            module._vec_insert(conn, rowid, [0.1, 0.2])
            cursor.execute("RELEASE degrade_row")
        finally:
            conn.close()

    def test_unpatched_stub_reproduces_the_savepoint_error(self):
        module = load_beam_stub_module(self.path)
        with self.assertRaisesRegex(sqlite3.OperationalError, "no such savepoint: degrade_row"):
            self.degrade_one(module, "a", 1)

    def test_patched_release_succeeds_and_commits_row_and_vec_together(self):
        module = load_beam_stub_module(self.path)
        self.patch.apply(module, expected_sha256=self.digest)
        self.degrade_one(module, "b", 2)
        conn = sqlite3.connect(self.db_path)
        try:
            self.assertEqual(
                conn.execute("SELECT content, tier FROM episodic_memory WHERE id = 'b'").fetchone(),
                ("new b", 2))
            self.assertEqual(
                conn.execute("SELECT COUNT(*) FROM vec_episodes WHERE rowid = 2").fetchone()[0], 1)
        finally:
            conn.close()
        self.assertEqual(self.path.read_text(encoding="utf-8").count(self.patch.MARKER), 1)

    def test_refuses_a_module_that_is_not_the_pinned_one(self):
        module = load_beam_stub_module(self.path)
        before = module._vec_insert
        with self.assertRaises(ValueError):
            self.patch.apply(module)
        self.assertIs(module._vec_insert, before)
        self.assertEqual(self.path.read_text(encoding="utf-8"), BEAM_STUB)

    def test_is_idempotent_in_process_and_from_a_patched_file(self):
        module = load_beam_stub_module(self.path)
        self.patch.apply(module, expected_sha256=self.digest)
        once = module._vec_insert
        self.patch.apply(module, expected_sha256=self.digest)
        self.assertIs(module._vec_insert, once)
        self.assertEqual(self.path.read_text(encoding="utf-8").count(self.patch.MARKER), 1)
        reloaded = load_beam_stub_module(self.path)
        before = reloaded._vec_insert
        self.patch.apply(reloaded, expected_sha256=self.digest)
        self.assertIs(reloaded._vec_insert, before)

    def test_plugin_applies_beam_patch_even_when_cron_patch_fails(self):
        import sys
        with tempfile.TemporaryDirectory() as tmp:
            provider_path = Path(tmp) / "__init__.py"
            provider_path.write_text(STUB, encoding="utf-8")
            beam_module = load_beam_stub_module(self.path)
            spec = importlib.util.spec_from_file_location(
                "friday_mnemosyne_cron_readonly", PLUGIN_PATH)
            plugin = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(plugin)
            plugin.PATCH = PATCH_PATH
            plugin.BEAM_PATCH = BEAM_PATCH_PATH
            plugin.EXPECTED_SHA256 = "0" * 64  # cron patch refuses: wrong pin
            plugin.BEAM_EXPECTED_SHA256 = self.digest
            sys.modules["mnemosyne_hermes"] = load_stub_module(provider_path)
            sys.modules["mnemosyne.core.beam"] = beam_module
            try:
                with self.assertLogs(level="WARNING"):
                    plugin.register(object())
            finally:
                del sys.modules["mnemosyne_hermes"]
                del sys.modules["mnemosyne.core.beam"]
            # Beam patch still landed despite the cron patch refusing.
            self.degrade_one(beam_module, "b", 2)


class WiringTest(unittest.TestCase):
    def test_image_ships_the_patch_and_the_plugin_that_applies_it(self):
        self.assertIn("COPY patches/patch-mnemosyne-cron-readonly.py /opt/hermes-defaults/patches/", DOCKERFILE)
        self.assertIn("COPY plugins/mnemosyne-cron-readonly/ /opt/hermes/plugins/mnemosyne-cron-readonly/",
                      DOCKERFILE)
        self.assertIn('"/opt/hermes-defaults/patches/patch-mnemosyne-cron-readonly.py"',
                      PLUGIN_PATH.read_text(encoding="utf-8"))
        self.assertIn("COPY patches/patch-mnemosyne-degrade-savepoint.py /opt/hermes-defaults/patches/",
                      DOCKERFILE)
        self.assertIn('"/opt/hermes-defaults/patches/patch-mnemosyne-degrade-savepoint.py"',
                      PLUGIN_PATH.read_text(encoding="utf-8"))
        manifest = (PLUGIN_PATH.parent / "plugin.yaml").read_text(encoding="utf-8")
        self.assertIn("kind: backend", manifest)  # bundled backends auto-load in every gateway

    def test_seed_pins_the_mnemosyne_version_the_patch_targets(self):
        # Bumping the pin without re-checking the patch and its hash must fail here.
        version = load_patch_module().PINNED_VERSION
        self.assertIn(f'"mnemosyne-hermes": "mnemosyne-hermes=={version}"', SEED)
        memory_version = load_beam_patch_module().PINNED_VERSION
        self.assertIn(f'"mnemosyne-memory": "mnemosyne-memory[embeddings]=={memory_version}"', SEED)

    def test_goals_skill_ships(self):
        skill = (HERE.parent / "skills" / "goals" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("name: goals", skill)
        self.assertIn('category="goal"', skill)
        self.assertIn("concepts/notify-preferences.md", skill)


if __name__ == "__main__":
    unittest.main()
