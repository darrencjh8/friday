"""Dots slash commands (hermes-dots #215, ported): the welcome frame lists Hermes' commands for the
apps' composers, and a file sent with /steer carries its path in the steer text (Hermes' mid-run
/steer keeps only the caption). Run from the repo root:
python -m unittest modules/tests/test_dots_slash_commands.py -v"""

import sys
import types
import unittest
from dataclasses import dataclass, field
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))
import test_issue_271_quoted_reply as harness  # noqa: E402


@dataclass(frozen=True)
class _Cmd:
    name: str
    description: str
    aliases: tuple = ()
    args_hint: str = ""
    cli_only: bool = False
    extra: dict = field(default_factory=dict)

    def describe(self):
        return self.description


def _fake_registry():
    registry = [
        _Cmd("steer", "Inject a message after the next tool call", ("s",), "<prompt>"),
        _Cmd("stop", "Stop the running turn"),
        _Cmd("skin", "Change the CLI skin", cli_only=True),
    ]
    lookup = {key: cmd for cmd in registry for key in (cmd.name, *cmd.aliases)}
    mod = types.ModuleType("hermes_cli.commands")
    mod.COMMAND_REGISTRY = registry
    mod._resolve_config_gates = lambda: set()
    mod._is_gateway_available = lambda cmd, gates=None: not cmd.cli_only
    mod._iter_plugin_command_entries = lambda: [("weather", "Today's weather", "[city]"), ("stop", "dup", "")]
    mod.resolve_command = lambda name: lookup.get(name.lower().lstrip("/"))
    pkg = types.ModuleType("hermes_cli")
    pkg.__path__ = []
    pkg.commands = mod
    return {"hermes_cli": pkg, "hermes_cli.commands": mod}


class TestSlashCommands(unittest.TestCase):
    def setUp(self):
        self.mod = harness._load_adapter()

    def test_lists_gateway_commands_and_plugin_commands(self):
        with mock.patch.dict(sys.modules, _fake_registry()):
            commands = self.mod._slash_commands()
        self.assertEqual(commands, [
            {"name": "steer", "aliases": ["s"], "hint": "<prompt>", "desc": "Inject a message after the next tool call"},
            {"name": "stop", "aliases": [], "hint": "", "desc": "Stop the running turn"},
            {"name": "weather", "aliases": [], "hint": "[city]", "desc": "Today's weather"},
        ])

    def test_no_registry_is_an_empty_list(self):
        with mock.patch.dict(sys.modules, {"hermes_cli": None, "hermes_cli.commands": None}):
            self.assertEqual(self.mod._slash_commands(), [])

    def test_steer_caption_carries_the_file(self):
        with mock.patch.dict(sys.modules, _fake_registry()):
            for caption in ("/steer look at this", "/s look at this", "/STEER look at this"):
                text = self.mod._steer_with_file(caption, "bill.pdf", "/cache/doc_1.pdf")
                self.assertTrue(text.startswith(caption + "\n"), caption)
                self.assertIn("'bill.pdf'", text)
                self.assertIn("/cache/doc_1.pdf", text)

    def test_other_captions_are_unchanged(self):
        with mock.patch.dict(sys.modules, _fake_registry()):
            for caption in ("look at this", "/stop", "/steering wheel", "", "/queue look"):
                self.assertEqual(self.mod._steer_with_file(caption, "a.pdf", "/c/a.pdf"), caption)

    def test_without_registry_steer_and_alias_still_match(self):
        with mock.patch.dict(sys.modules, {"hermes_cli": None, "hermes_cli.commands": None}):
            self.assertIn("/c/a.pdf", self.mod._steer_with_file("/s check", "a.pdf", "/c/a.pdf"))
            self.assertEqual(self.mod._steer_with_file("/stop", "a.pdf", "/c/a.pdf"), "/stop")


if __name__ == "__main__":
    unittest.main()
