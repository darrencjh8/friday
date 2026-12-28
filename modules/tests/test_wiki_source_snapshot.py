"""The wiki maintenance pre-run script writes hashed raw snapshots the wiki lint accepts,
skips a source whose data has not changed, and keeps card-like digit runs out of the wiki."""

from __future__ import annotations

import datetime
import hashlib
import importlib.util
import os
import re
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "hermes" / "scripts" / "wiki-source-snapshot.py"
# The wiki lint's own rules (scripts/lint.py in the wiki).
FM_RE = re.compile(r"^---\n(.*?)\n---\n", re.S)
CARD_RE = re.compile(r"\b(?:\d[ -]?){13,19}\b")


def load():
    spec = importlib.util.spec_from_file_location("wiki_source_snapshot", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class WikiSourceSnapshotTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.mod = load()
        self.mod.WIKI = tmp.name
        self.mod.RAW = os.path.join(tmp.name, "raw", "articles")
        os.makedirs(self.mod.RAW)
        concepts = Path(tmp.name) / "concepts"
        concepts.mkdir()
        (concepts / "wiki-maintenance.md").write_text(
            "the Notion **Accounts** data source (`aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa`) "
            "and the Notion **Insurance Plans** data source (`bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb`)\n")
        self.now = datetime.datetime(2026, 10, 12, 4, 0, tzinfo=self.mod.SGT)
        self.data = {"balance": 12345, "ratio": 1 / 3 * 4, "notes": f"card {'4' + '1' * 15} paid"}

    def fetch(self):
        return self.data, {"source_url": "test", "rows": 1}

    def test_snapshot_passes_the_wiki_lint_hash_and_card_rules(self) -> None:
        result = self.mod.record("actual-sgd", self.fetch, self.now)

        self.assertEqual(result["status"], "changed")
        text = Path(self.mod.WIKI, result["file"]).read_text()
        match = FM_RE.match(text)
        self.assertIsNotNone(match)
        for key in ("source_url", "ingested", "sha256", "captured_at"):
            self.assertIn(f"{key}:", match.group(1))
        body = text[match.end():]
        declared = re.search(r"sha256:\s*([0-9a-f]{64})", match.group(1)).group(1)
        self.assertEqual(hashlib.sha256(body.lstrip().encode()).hexdigest(), declared)
        self.assertEqual(CARD_RE.findall(body), [])

    def test_snapshot_is_markdown_because_it_carries_frontmatter(self) -> None:
        result = self.mod.record("actual-sgd", self.fetch, self.now)

        self.assertTrue(result["file"].endswith("actual-sgd-2026-10-12.md"), result["file"])

    def test_a_legacy_json_snapshot_still_counts_as_unchanged(self) -> None:
        first = self.mod.record("actual-sgd", self.fetch, self.now)
        legacy = Path(self.mod.WIKI, first["file"]).with_suffix(".json")
        Path(self.mod.WIKI, first["file"]).rename(legacy)

        second = self.mod.record("actual-sgd", self.fetch, self.now + datetime.timedelta(days=7))

        self.assertEqual(second["status"], "unchanged")
        self.assertEqual(second["file"], os.path.relpath(legacy, self.mod.WIKI))

    def test_unchanged_data_writes_no_new_file(self) -> None:
        first = self.mod.record("actual-sgd", self.fetch, self.now)
        later = self.now + datetime.timedelta(days=7)

        second = self.mod.record("actual-sgd", self.fetch, later)

        self.assertEqual(second["status"], "unchanged")
        self.assertEqual(second["file"], first["file"])
        self.assertEqual(len(os.listdir(self.mod.RAW)), 1)

    def test_changed_data_same_day_gets_its_own_file(self) -> None:
        first = self.mod.record("actual-sgd", self.fetch, self.now)
        self.data = {**self.data, "balance": 1}

        second = self.mod.record("actual-sgd", self.fetch, self.now + datetime.timedelta(minutes=5))

        self.assertEqual(second["status"], "changed")
        self.assertNotEqual(second["file"], first["file"])
        self.assertEqual(second["previous"], first["file"])

    def test_a_failing_source_is_reported_not_raised(self) -> None:
        def broken():
            raise ConnectionError("actual-api down")

        result = self.mod.record("actual-sgd", broken, self.now)

        self.assertEqual(result["status"], "error")
        self.assertIn("actual-api down", result["detail"])
        self.assertEqual(os.listdir(self.mod.RAW), [])

    def test_notion_projection_drops_private_columns(self) -> None:
        props = {
            "Name": {"type": "title", "title": [{"plain_text": "Card A"}]},
            "Number": {"type": "rich_text", "rich_text": [{"plain_text": "4111"}]},
            "Note": {"type": "rich_text", "rich_text": [{"plain_text": "secret"}]},
            "Gtask ID": {"type": "rich_text", "rich_text": []},
            "Linked": {"type": "relation", "relation": [{"id": "x"}]},
            "Status": {"type": "status", "status": {"name": "Active"}},
        }
        kept = {name for name, p in props.items()
                if p["type"] not in self.mod.NOTION_DROP_TYPES and not self.mod.NOTION_DROP.search(name)}

        self.assertEqual(kept, {"Name", "Status"})
        self.assertEqual(self.mod.notion_value(props["Name"]), "Card A")

    def test_only_captures_just_the_named_source(self) -> None:
        calls = []
        self.mod.notion = lambda ds: (calls.append(ds) or ([{"id": "r1", "Action date": {"start": "2026-11-20", "end": None}}],
                                                         {"source_url": "notion", "rows": 1}))
        self.mod.actual = lambda budget: self.fail("actual must not run")
        self.mod.portfolio = lambda: self.fail("portfolio must not run")
        self.mod.codex_router = lambda: self.fail("codex-router must not run")
        from unittest import mock
        with mock.patch("builtins.print") as printed:
            self.assertEqual(self.mod.main(["--only", "notion-accounts"]), 0)
        self.assertEqual(calls, ["aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"])
        out = "\n".join(str(c.args[0]) for c in printed.call_args_list)
        self.assertIn('"source": "notion-accounts"', out)
        self.assertNotIn("actual-sgd", out)

    def test_budget_names_come_from_the_actual_budget_env(self) -> None:
        # The names are the same ACTUAL_*_BUDGET_FILE values the expense tracker uses.
        from unittest import mock
        seen = []
        self.mod.actual = lambda budget: (seen.append(budget) or ({}, {"source_url": "test"}))
        env = {"ACTUAL_PRIMARY_BUDGET_FILE": "Test SGD", "ACTUAL_SECONDARY_BUDGET_FILE": "Test MYR"}
        with mock.patch.dict(os.environ, env), mock.patch("builtins.print"):
            self.assertEqual(self.mod.main(["--only", "actual-sgd", "--only", "actual-myr"]), 0)
        self.assertEqual(seen, ["Test SGD", "Test MYR"])

    def test_source_with_an_unset_budget_env_is_reported_not_guessed(self) -> None:
        from unittest import mock
        self.mod.actual = lambda budget: self.fail("must not query a guessed budget")
        with mock.patch.dict(os.environ, {}, clear=True), mock.patch("builtins.print") as printed:
            self.mod.main(["--only", "actual-sgd"])
        out = "\n".join(str(c.args[0]) for c in printed.call_args_list)
        self.assertIn("ACTUAL_PRIMARY_BUDGET_FILE", out)

    def test_only_rejects_an_unknown_source(self) -> None:
        with self.assertRaises(SystemExit):
            self.mod.main(["--only", "nope"])

    def test_daily_wrapper_runs_only_notion_accounts(self) -> None:
        wrapper = SCRIPT.with_name("notion-accounts-snapshot.py").read_text(encoding="utf-8")
        self.assertIn("wiki-source-snapshot.py", wrapper)
        self.assertIn('"--only", "notion-accounts"', wrapper)

    def test_weekly_captures_stay_out_of_the_wiki(self) -> None:
        import contextlib, io, json
        from unittest import mock
        path = SCRIPT.with_name("wiki-finance-sources.py")
        spec = importlib.util.spec_from_file_location("wiki_finance_sources", path)
        weekly = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(weekly)
        snap, home, rows = weekly.snapshot, tempfile.TemporaryDirectory(), []
        self.addCleanup(home.cleanup)
        self.addCleanup(os.umask, os.umask(0o022))
        snap.WIKI, snap.HOME = self.mod.WIKI, home.name
        snap.actual = snap.notion = lambda _: (list(rows), {"has_more": False})
        snap.portfolio = lambda: ({}, {})
        snap.codex_router = lambda: (_ for _ in ()).throw(ConnectionError("down"))
        env = {"ACTUAL_PRIMARY_BUDGET_FILE": "Test SGD", "ACTUAL_SECONDARY_BUDGET_FILE": "Test MYR"}
        for run in range(4):
            rows.append(run)
            out = io.StringIO()
            with mock.patch.dict(os.environ, env), contextlib.redirect_stdout(out):
                self.assertEqual(weekly.main(), 0)
        found = {r["source"]: r for r in map(json.loads, out.getvalue().splitlines()[2:-1])}
        self.assertEqual(os.listdir(self.mod.RAW), [])
        self.assertTrue(found["actual-sgd"]["file"].startswith(home.name))
        self.assertEqual(os.stat(found["actual-sgd"]["file"]).st_mode & 0o077, 0)
        self.assertEqual((found["portfolio-tracker"]["status"], found["codex-router-status"]["status"]), ("unchanged", "error"))
        self.assertTrue(os.path.exists(found["portfolio-tracker"]["file"]))
        self.assertEqual(len([f for f in os.listdir(snap.RAW) if f.startswith("actual-sgd")]), 2)
        self.assertTrue(os.path.exists(found["actual-sgd"]["changes"]))
        self.assertEqual(os.stat(found["actual-sgd"]["changes"]).st_mode & 0o077, 0)
        self.assertEqual(json.loads(out.getvalue().splitlines()[-1])["status"], "ok")

    def test_weekly_run_compares_each_changed_source_itself(self) -> None:
        # The job used to stop before comparing the captures (friday-os#582).
        from unittest import mock
        path = SCRIPT.with_name("wiki-finance-sources.py")
        spec = importlib.util.spec_from_file_location("wiki_finance_sources", path)
        weekly = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(weekly)
        with mock.patch.object(weekly.snapshot, "RAW", self.mod.RAW), mock.patch.object(weekly.snapshot, "WIKI", "/none"):
            first = weekly.record("actual-sgd", self.fetch, self.now)
            same = weekly.record("actual-sgd", self.fetch, self.now)
            self.data = {**self.data, "balance": 1}
            second = weekly.record("actual-sgd", self.fetch, self.now + datetime.timedelta(days=7))

        self.assertNotIn("changes", first)
        self.assertNotIn("changes", same)
        lines = Path(second["changes"]).read_text().splitlines()
        self.assertIn('- "balance": 12345,', lines)
        self.assertIn('+ "balance": 1,', lines)
        self.assertFalse([line for line in lines if line[:1] in "+-" and "ratio" in line])

    def test_weekly_run_splits_the_full_read_over_four_weeks(self) -> None:
        # Reading every page in one run made it stop early (friday-os#582).
        path = SCRIPT.with_name("wiki-finance-sources.py")
        spec = importlib.util.spec_from_file_location("wiki_finance_sources", path)
        weekly = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(weekly)
        weekly.snapshot.WIKI = weekly.snapshot.HOME = self.mod.WIKI
        day = lambda n: datetime.date(2027, 1, n)
        pages, topics = Path(self.mod.WIKI, "entities", "sub"), Path(self.mod.WIKI, "memories", "topics")
        pages.mkdir(parents=True)
        topics.mkdir(parents=True)
        for n in range(9):
            (pages / f"p{n}.md").write_text(f"---\ncreated: 2026-01-0{9 - n}\n---\n")
            (topics / f"t{n}.md").write_text("x")

        weeks = [weekly.full_read(day(n)) for n in (4, 11, 18, 25)]
        self.assertEqual([w for w, _ in weeks], [1, 2, 3, 4])
        read = [p for _, (wiki, _) in weeks for p in wiki]
        self.assertEqual(len(read), 10)  # nine pages plus concepts/wiki-maintenance.md
        self.assertEqual(len(set(read)), 10)
        self.assertEqual(len({t for _, (_, memory) in weeks for t in memory}), 9)
        self.assertEqual(weekly.full_read(day(29)), (5, [[], []]))
        self.assertEqual([weekly.full_read(day(n))[0] for n in (1, 7, 8, 28)], [1, 1, 2, 4])

        (Path(self.mod.WIKI, "concepts", "wiki-maintenance.md")).unlink()
        before = weekly.full_read(day(11))[1][0]
        (pages / "a-new.md").write_text("---\ncreated: 2027-01-05\n---\n")
        self.assertEqual([p for p in weekly.full_read(day(11))[1][0] if "a-new" not in p], before)

    def test_weekly_run_reports_an_unreadable_wiki(self) -> None:
        path = SCRIPT.with_name("wiki-finance-sources.py")
        spec = importlib.util.spec_from_file_location("wiki_finance_sources", path)
        weekly = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(weekly)
        weekly.snapshot.WIKI = "/none"
        with self.assertRaisesRegex(RuntimeError, "no wiki pages"):
            weekly.full_read(datetime.date(2027, 1, 4))

    def test_actual_meta_marks_the_transaction_window_complete(self) -> None:
        # actual-api /transactions returns every row in the window (no paging, no cap),
        # so the meta must not read as possibly truncated (an "incomplete" digest).
        self.mod.mcp_call = lambda *a, **k: {"accounts": [], "payees": []}
        self.mod.http_json = lambda *a, **k: ([], {})

        _, meta = self.mod.actual("Test SGD")

        self.assertIs(meta["has_more"], False)
        self.assertIn("complete", meta["completeness"])
        self.assertNotIn("unpaged", str(meta))


if __name__ == "__main__":
    unittest.main()
