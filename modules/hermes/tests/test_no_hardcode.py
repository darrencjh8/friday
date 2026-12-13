"""No-hardcode gate (friday-os#93): wiki knowledge must not be copied into prompts.

The llm-wiki is the sole source for knowledge about the owner (facts,
preferences, mappings, entities, dates, thresholds, report and notification
rules; wiki concepts/no-hardcode.md). Seeded prompt blocks, the SOUL template
and skills may carry only a pointer to a wiki page, loaded dynamically.

This test fails when a prompt gains a factual literal: an ID (UUID), a money
amount, an ISO date, or a card-suffix style mapping. Structural strings stay
allowed: cron expressions, code constants, file paths, API field names and
prompt scaffolding carry none of those patterns in the scanned blocks.
ponytail: pattern lint, not a semantic judge — a paraphrased preference with
no amount/date/ID still passes; review catches what patterns cannot.
"""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]

UUID = re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b")
MONEY = re.compile(r"\b(?:SGD|MYR|USD|RM|S\$)\s?\d|\$\s?\d[\d,]*")
ISO_DATE = re.compile(r"\b20\d\d-\d\d-\d\d\b")
SUFFIX_MAP = re.compile(r"\b\d{4}\b\s*(?:→|->)\s*[A-Z]")
PATTERNS = {"uuid": UUID, "money amount": MONEY, "iso date": ISO_DATE, "suffix mapping": SUFFIX_MAP}


def prompt_blocks(path):
    """Yield (lineno, line) for lines inside PROMPT = \"\"\" ... \"\"\" blocks."""
    inside = False
    for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if 'PROMPT = """' in line:
            inside = True
            continue
        if inside and line.strip() == '"""':
            inside = False
            continue
        if inside:
            yield lineno, line


class NoHardcodeTest(unittest.TestCase):
    def assert_clean(self, hits_label, hits):
        self.assertEqual([], hits, f"{hits_label} carry wiki knowledge as literals:\n" + "\n".join(hits))

    def test_seed_prompts_have_no_knowledge_literals(self):
        hits = []
        for lineno, line in prompt_blocks(ROOT / "modules/hermes/50-seed-defaults"):
            for name, pattern in PATTERNS.items():
                if match := pattern.search(line):
                    hits.append(f"50-seed-defaults:{lineno} [{name}] {match.group(0)[:40]}")
        self.assert_clean("seeded prompts", hits)

    def test_seed_prompts_carry_no_moved_literals(self):
        # Literals moved to the wiki in friday-os#93 (lead table in
        # important-dates.md, SGD-MYR names in the sgd-myr-monthly skill,
        # repo baseline headings on the repo entity pages): prompts now
        # point at their wiki/skill source and never restate them.
        moved = ["Darren SGD", "Darren MYR", "Malaysia Backup", "Malaysia Debts",
                 "Latest fetch", "Latest completed fetch",
                 "Latest upstream snapshot", "claim/collect 60",
                 "the last 8 days"]
        hits = [f"50-seed-defaults:{lineno} [{lit}]"
                for lineno, line in prompt_blocks(ROOT / "modules/hermes/50-seed-defaults")
                for lit in moved if lit in line]
        self.assert_clean("seeded prompts", hits)

    def test_soul_template_points_at_wiki_as_sole_source(self):
        text = (ROOT / "modules/hermes/SOUL.md.template").read_text(encoding="utf-8")
        self.assertIn("sole source", text)
        self.assertIn("concepts/no-hardcode.md", text)
        hits = [f"SOUL.md.template [{name}] {m.group(0)[:40]}"
                for name, pattern in PATTERNS.items() if (m := pattern.search(text))]
        self.assert_clean("SOUL template", hits)

    def test_goals_skill_has_no_notify_rule_examples(self):
        text = (ROOT / "modules/hermes/skills/goals/SKILL.md").read_text(encoding="utf-8")
        self.assertIn("sole source for notify preferences", text)
        hits = [f"goals/SKILL.md [{name}] {m.group(0)[:40]}"
                for name, pattern in PATTERNS.items() if (m := pattern.search(text))]
        self.assert_clean("goals skill", hits)

    def test_notify_fallback_is_empty_section_only_and_wiki_primary(self):
        source = (ROOT / "modules/hermes/scripts/proactive-tick.py").read_text(encoding="utf-8")
        self.assertIn("never overrides the wiki", source)
        self.assertIn("concepts/notify-preferences.md (primary)", source)

    def test_knowledge_loaders_read_the_wiki_not_literals(self):
        snapshot = (ROOT / "modules/hermes/scripts/wiki-source-snapshot.py").read_text(encoding="utf-8")
        self.assertIsNone(UUID.search(snapshot))
        self.assertIn("wiki-maintenance.md", snapshot)
        monthly = (ROOT / "modules/hermes/scripts/notion-monthly-bills-reset.py").read_text(encoding="utf-8")
        self.assertIsNone(UUID.search(monthly))
        self.assertIn("recurring-payments.md", monthly)
        reminder = (ROOT / "modules/hermes/scripts/wiki-reminder-tasks.py").read_text(encoding="utf-8")
        self.assertNotIn('TASK_LIST = "Planned"', reminder)
        self.assertNotIn('"claim_collect": 60', reminder)
        self.assertNotIn("PAID_WINDOW_DAYS = 20", reminder)
        self.assertIn("important-dates.md", reminder)
        server = (ROOT / "modules/hermes/scripts/networth-server.py").read_text(encoding="utf-8")
        self.assertNotIn("max(50.0", server)
        self.assertNotIn("0.03 if fx", server)
        self.assertIn("parse_mirror_tolerance", server)
        # The tolerance comes from the mirrors page under its own path,
        # not from the bills page (friday-os#113).
        self.assertIn("NETWORTH_WIKI_MIRRORS", server)
        self.assertIn("wiki_mirrors", server)
        self.assertIn("friday-agent.md", reminder)
        tick = (ROOT / "modules/hermes/scripts/proactive-tick.py").read_text(encoding="utf-8")
        self.assertNotIn('TASK_LIST = "Friday"', tick)
        self.assertIn("friday-agent.md", tick)

    def test_skills_carry_pointers_not_copies(self):
        mirrors = (ROOT / "modules/hermes/skills/networth-mirrors/SKILL.md").read_text(encoding="utf-8")
        self.assertNotIn("max(S$50", mirrors)
        self.assertIn("entities/accounts/networth-mirrors.md", mirrors)
        expense = (ROOT / "modules/hermes/skills/expense-tracker/SKILL.md").read_text(encoding="utf-8")
        self.assertNotIn("UOB, CIMB", expense)
        self.assertIn("banks-cards.md", expense)
        gtasks = (ROOT / "modules/hermes/skills/gtasks-cli/SKILL.md").read_text(encoding="utf-8")
        self.assertNotIn("2026-10-30", gtasks)
        self.assertIn("entities/friday-agent.md", gtasks)

    def test_dumpwarchest_has_no_default_account(self):
        java = (ROOT / "modules/portfolio-tracker/pp-cli/src/main/java/name/abuchen/portfolio/cli/DumpWarchest.java").read_text(encoding="utf-8")
        self.assertIsNone(UUID.search(java))
        self.assertIn("args[2]", java)
        self.assertIn("System.exit(2)", java)


if __name__ == "__main__":
    unittest.main()
