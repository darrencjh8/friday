"""Hermes accepts wiki writes only from proven board requests."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERMES = Path(__file__).resolve().parents[1] / "hermes"
SEED = HERMES / "50-seed-defaults"


def board_listener_prompt() -> str:
    text = SEED.read_text(encoding="utf-8")
    start = text.index("python3 <<'PYEOF' || true\n", text.index("# Seed hermes-board-listener"))
    start += len("python3 <<'PYEOF' || true\n")
    block = text[start:text.index("\nPYEOF", start)]
    with tempfile.TemporaryDirectory() as tmp:
        jobs = Path(tmp) / "jobs.json"
        subprocess.run(
            [sys.executable, "-c", block.replace("/opt/data/cron/jobs.json", str(jobs))],
            check=True,
            capture_output=True,
        )
        return json.loads(jobs.read_text(encoding="utf-8"))["jobs"][0]["prompt"]


class WikiWriteRulesTest(unittest.TestCase):
    def test_board_listener_requires_board_source_and_fact_check_proof(self):
        prompt = board_listener_prompt()
        for fragment in (
            "only when the current `agent:hermes` board issue explicitly requests that write",
            "never from chat, DM, or any other channel, and never self-initiated",
            "either check the claim against a live source yourself before writing",
            "the issue provides the source, what was checked live, and when",
            "No proof means no write",
            "exactly what proof is missing",
            "the page, the exact lines written, and where it can be checked",
            "repo + commit SHA for the experience wiki",
            "host path + verbatim lines for the llm-wiki",
        ):
            self.assertIn(fragment, prompt)

    def test_experience_skill_does_not_allow_self_initiated_writes(self):
        skill = (HERMES / "skills/experience-wiki/SKILL.md").read_text(encoding="utf-8")
        self.assertIn("only when an `agent:hermes` board issue explicitly requests the write", skill)
        self.assertIn("never self-initiated", skill)
        self.assertIn("No proof means no write", skill)
        self.assertIn("repo + commit SHA", skill)
        self.assertNotIn("At the close of a piece of work, ask:", skill)

    def test_opencode_host_llm_wiki_guidance_requires_proof_and_verifiable_reply(self):
        skill = (HERMES / "skills/opencode-host/SKILL.md").read_text(encoding="utf-8")
        self.assertIn("## Wiki write tasks", skill)
        self.assertIn("only from an `agent:hermes` board issue", skill)
        self.assertIn("No proof means no write", skill)
        self.assertIn("host path + verbatim lines for the llm-wiki", skill)


if __name__ == "__main__":
    unittest.main()
