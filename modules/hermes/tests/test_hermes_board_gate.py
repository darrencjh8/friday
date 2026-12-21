"""Contracts for scripts/hermes-board-gate.py (hermes-board-listener pre-run gate)."""

import importlib.util
import io
import json
import types
import unittest
from contextlib import redirect_stdout
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/hermes-board-gate.py"
spec = importlib.util.spec_from_file_location("hermes_board_gate", SCRIPT)
gate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gate)

HERMES = "friday-hermes-agent"


def comment(author, body):
    return {"author": {"login": author}, "body": body}


def gh(issues, comments=None, fail_on=None):
    """Fake run: list returns issues; view returns comments per issue number."""
    comments = comments or {}
    calls = []

    def run(argv, **_kwargs):
        calls.append(argv)
        if fail_on and fail_on in argv:
            return types.SimpleNamespace(returncode=1, stdout="", stderr="boom")
        if argv[1:3] == ["issue", "list"]:
            return types.SimpleNamespace(returncode=0, stdout=json.dumps(issues), stderr="")
        if argv[1:3] == ["issue", "view"]:
            number = int(argv[3])
            return types.SimpleNamespace(
                returncode=0, stdout=json.dumps({"comments": comments.get(number, [])}), stderr="")
        raise AssertionError(f"unexpected gh call: {argv}")
    run.calls = calls
    return run


class HermesBoardGateTest(unittest.TestCase):
    def tick(self, run):
        out = io.StringIO()
        with redirect_stdout(out):
            gate.main(run=run)
        return out.getvalue()

    def test_nothing_open_is_silent(self):
        self.assertEqual(self.tick(gh([])), "")

    def test_unanswered_issue_prints_its_line(self):
        run = gh([{"number": 61, "title": "Gate the listener run"}])
        self.assertEqual(self.tick(run), "friday-os#61: Gate the listener run\n")
        argv = run.calls[0]
        self.assertEqual(argv[argv.index("--repo") + 1], "darrencjh8/friday-os")
        self.assertEqual(argv[argv.index("--label") + 1], "agent:hermes")
        self.assertEqual(argv[argv.index("--state") + 1], "open")
        self.assertEqual(argv[argv.index("--limit") + 1], "20")

    def test_answered_issue_is_silent(self):
        run = gh([{"number": 61, "title": "Gate the listener run"}],
                 {61: [comment("darrencjh8", "please check"), comment(HERMES, "Hermes reply: done")]})
        self.assertEqual(self.tick(run), "")

    def test_hermes_reply_then_new_comment_prints(self):
        run = gh([{"number": 61, "title": "Gate the listener run"}],
                 {61: [comment(HERMES, "Hermes reply: done"), comment("darrencjh8", "and one more thing")]})
        self.assertEqual(self.tick(run), "friday-os#61: Gate the listener run\n")

    def test_hermes_comment_without_reply_prefix_prints(self):
        run = gh([{"number": 61, "title": "Gate the listener run"}],
                 {61: [comment(HERMES, "Looking into it")]})
        self.assertEqual(self.tick(run), "friday-os#61: Gate the listener run\n")

    def test_only_the_oldest_unanswered_issue_prints(self):
        run = gh([{"number": 63, "title": "newest"}, {"number": 62, "title": "older"},
                  {"number": 61, "title": "answered"}],
                 {61: [comment(HERMES, "Hermes reply: done")]})
        self.assertEqual(self.tick(run), "friday-os#62: older\n")

    def test_incomplete_attempts_are_retried_up_to_the_limit(self):
        issue = [{"number": 61, "title": "Wiki write"}]
        incomplete = comment(HERMES, "Hermes incomplete: lint not run")
        self.assertEqual(self.tick(gh(issue, {61: [incomplete] * 2})), "friday-os#61: Wiki write\n")
        self.assertEqual(self.tick(gh(issue, {61: [incomplete] * 3})), "")
        self.assertEqual(self.tick(gh(issue, {61: [incomplete] * 3 + [comment("darrencjh8", "try again")]})),
                         "friday-os#61: Wiki write\n")

    def test_title_is_sanitized_to_one_line(self):
        run = gh([{"number": 61, "title": "a/b\nsecond line"}])
        line = self.tick(run)
        self.assertEqual(line.count("\n"), 1)
        self.assertNotIn("/", line)
        self.assertTrue(line.startswith("friday-os#61: a b second line"))

    def test_non_integer_number_is_skipped(self):
        run = gh([{"number": "61", "title": "not a number"}])
        self.assertEqual(self.tick(run), "")

    def test_gh_list_failure_raises(self):
        with self.assertRaises(RuntimeError):
            self.tick(gh([], fail_on="list"))

    def test_gh_view_failure_raises_and_prints_nothing(self):
        run = gh([{"number": 61, "title": "Gate the listener run"},
                  {"number": 62, "title": "Another one"}], fail_on="view")
        out = io.StringIO()
        with redirect_stdout(out):
            with self.assertRaises(RuntimeError):
                gate.main(run=run)
        self.assertEqual(out.getvalue(), "")


if __name__ == "__main__":
    unittest.main()
