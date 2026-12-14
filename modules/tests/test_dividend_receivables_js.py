import shutil
import subprocess
import unittest
from pathlib import Path


class DividendReceivablesJsTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "node not available")
    def test_behavior(self):
        test_file = Path(__file__).with_name("test_dividend_receivables.js")
        result = subprocess.run(["node", "--test", str(test_file)],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
