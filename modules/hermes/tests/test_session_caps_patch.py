"""Auto-prune must also enforce a session-count cap and a state.db size cap (#650).

Applies patches/patch-session-caps.py to a verbatim copy of the pinned stable image's
session_retention.py, checks the source wiring, and runs the injected cap helpers against
in-memory stand-ins for the store's maintenance verbs and the store admin.
"""

import importlib.util
import logging
import unittest
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Optional

HERE = Path(__file__).resolve().parent
PATCH_PATH = HERE.parent / "patches" / "patch-session-caps.py"
FIXTURE = HERE / "fixtures" / "upstream_session_retention_stable.py"
CONFIG = HERE.parent / "config.yaml"


@dataclass(frozen=True)
class PruneCriteria:
    last_active_before: Optional[float] = None
    include_pinned: bool = False


def load_patch_module():
    spec = importlib.util.spec_from_file_location("patch_session_caps", PATCH_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def helpers(after_removed=None):
    ns = {"logger": logging.getLogger("test_session_caps"), "PruneCriteria": PruneCriteria,
          "after_sessions_removed": after_removed or (lambda *a, **k: None)}
    exec(load_patch_module().HELPERS, ns)
    return ns


class FakeStore:
    """Ended sessions with ascending last_active; each one occupies `page_per_session` pages."""

    PAGE = 4096

    def __init__(self, ended, open_rows=0, pinned=(), page_per_session=10, guarded=()):
        self.rows = {f"s{i}": {"last_active": float(i), "pinned": f"s{i}" in pinned}
                     for i in range(ended)}
        self.open_rows = open_rows
        self.page_per_session = page_per_session
        self.guarded = set(guarded)
        self.freelist = 0
        self.deleted = []
        self.maintenance = self

    # SessionMaintenance verbs
    def count_prune_matches(self, older_than_days=None, source=None, *, criteria=PruneCriteria()):
        assert older_than_days is None and criteria.include_pinned
        return len(self.rows)

    def count_open_prune_matches(self, older_than_days=None, source=None, *, criteria=PruneCriteria()):
        assert older_than_days is None and criteria.include_pinned
        return self.open_rows

    def list_prune_candidates(self, older_than_days=None, source=None, *, criteria=PruneCriteria()):
        assert older_than_days is None and not criteria.include_pinned
        return tuple(SimpleNamespace(session_id=k, last_active=v["last_active"], started_at=0.0)
                     for k, v in sorted(self.rows.items(), key=lambda kv: kv[1]["last_active"])
                     if not v["pinned"])

    def prune_sessions(self, older_than_days=90, source=None, *, criteria=PruneCriteria(),
                       exclude_active_write_guards=False, media_root):
        assert older_than_days is None and exclude_active_write_guards and media_root == "/media"
        gone = [k for k, v in self.rows.items() if v["last_active"] < criteria.last_active_before
                and not v["pinned"] and k not in self.guarded]
        for k in gone:
            del self.rows[k]
            self.freelist += self.page_per_session
        self.deleted.extend(gone)
        return SimpleNamespace(count=len(gone), deleted_ids=tuple(gone))

    # StoreAdmin verbs
    def _pages(self):
        return (len(self.rows) + self.open_rows) * self.page_per_session + self.freelist

    def logical_size_bytes(self):
        return self._pages() * self.PAGE

    def freelist_ratio(self):
        return self.freelist / self._pages() if self._pages() else 0.0


def enforce(store, limits, admin=True, after_removed=None):
    return helpers(after_removed)["_openclaw_enforce_caps"](
        store, store if admin else None, "/home", None, "/media", limits=limits)


class SessionCapsTest(unittest.TestCase):
    def test_count_cap_deletes_oldest_ended_down_to_cap(self):
        db = FakeStore(ended=10, open_rows=2)
        removed = enforce(db, (8, 0.0))
        self.assertEqual(removed, 4)
        self.assertEqual(db.deleted, ["s0", "s1", "s2", "s3"])

    def test_count_cap_never_touches_pinned_or_open(self):
        db = FakeStore(ended=3, open_rows=5, pinned={"s0", "s1"})
        removed = enforce(db, (1, 0.0))
        self.assertEqual(db.deleted, ["s2"])
        self.assertEqual(removed, 1)

    def test_size_cap_deletes_oldest_until_used_bytes_fit(self):
        db = FakeStore(ended=20, page_per_session=256)  # 1 MiB per session
        removed = enforce(db, (0, 5.0))
        self.assertEqual(len(db.rows), 5)
        self.assertEqual(removed, 15)
        self.assertEqual(db.deleted[0], "s0")

    def test_both_caps_take_the_tighter_one(self):
        db = FakeStore(ended=20, page_per_session=256)
        enforce(db, (15, 3.0))
        self.assertEqual(len(db.rows), 3)

    def test_guarded_oldest_rows_do_not_stall_the_caps(self):
        db = FakeStore(ended=10, guarded={"s0", "s1"})
        enforce(db, (5, 0.0))
        self.assertEqual(len(db.rows), 5)
        self.assertIn("s0", db.rows)

    def test_zero_limits_are_disabled(self):
        db = FakeStore(ended=10)
        self.assertEqual(enforce(db, (0, 0.0)), 0)
        self.assertEqual(db.deleted, [])

    def test_size_cap_skipped_without_admin(self):
        db = FakeStore(ended=20, page_per_session=256)
        self.assertEqual(enforce(db, (0, 5.0), admin=False), 0)

    def test_pruned_ids_get_post_commit_cleanup(self):
        calls = []
        db = FakeStore(ended=4)
        enforce(db, (2, 0.0), after_removed=lambda store, home, ids, **kw: calls.append((home, ids, kw)))
        self.assertEqual(calls, [("/home", ("s0", "s1"), {"reason": "prune", "sessions_dir": None})])

    def test_patch_wires_caps_into_auto_prune_before_vacuum(self):
        text = FIXTURE.read_text()
        patched = load_patch_module().patch_source(text)
        compile(patched, "session_retention_patched", "exec")
        body = patched.split("def run_auto_prune_and_vacuum", 1)[1]
        self.assertLess(body.index("_openclaw_enforce_caps(store, admin, store_home, sessions_dir, media_root)"),
                        body.index("if admin is not None and vacuum and pruned + reaped_count > 0 and vacuum_due"))
        self.assertIn("def _openclaw_enforce_caps", patched)

    def test_patch_is_idempotent_and_fails_loudly_on_drift(self):
        mod = load_patch_module()
        once = mod.patch_source(FIXTURE.read_text())
        self.assertEqual(mod.patch_source(once), once)
        with self.assertRaises(mod.PatchError):
            mod.patch_source("def run_auto_prune_and_vacuum():\n    pass\n")

    def test_baked_config_sets_30_day_retention_and_caps(self):
        import yaml
        sessions = yaml.safe_load(CONFIG.read_text())["sessions"]
        self.assertEqual(sessions["retention_days"], 30)
        self.assertGreater(sessions["max_sessions"], 0)
        self.assertGreater(sessions["max_db_mb"], 0)


if __name__ == "__main__":
    unittest.main()
