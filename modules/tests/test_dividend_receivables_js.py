import shutil
import subprocess
import unittest
from pathlib import Path


class DividendReceivablesJsTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "node not available")
    def test_behavior(self):
        files = [str(Path(__file__).with_name(name)) for name in
                 ("test_dividend_receivables.js", "test_networth_cards.js")]
        result = subprocess.run(["node", "--test", *files],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
