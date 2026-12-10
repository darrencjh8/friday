#!/usr/bin/env python3
"""Offline controls for scripts/jev-pii-eval.py (#475 PR-1).

Temp git repo + fake allowlist + FakeJev at urllib.request.urlopen.
No network, no live JEV, no flagged literal written whole (canary
values are built by concatenation / read from the committed files).

Run: python3 -m unittest discover -s modules/tests -p test_jev_pii_eval.py
"""
import importlib.util
import io
import json
import os
import subprocess
import tempfile
import unittest
import urllib.request
from contextlib import redirect_stdout

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))


def _load(name, filename):
    spec = importlib.util.spec_from_file_location(name, os.path.join(ROOT, "scripts", filename))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


ev = _load("jev_pii_eval", "jev-pii-eval.py")
scan = ev.scan


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakeJevEval:
    calls = []

    def __call__(self, request, timeout=None):
        payload = json.loads(request.data)
        FakeJevEval.calls.append(payload)
        state = payload.get("state", "")
        if "Fixture" in state or "fixture" in state:
            choice = "false_positive"
        elif "eval-canary" in state:
            choice = "real_pii"
        else:
            choice = "false_positive"
        probs = ({"real_pii": 0.97, "false_positive": 0.02, "uncertain": 0.01}
                 if choice == "real_pii" else
                 {"false_positive": 0.97, "real_pii": 0.02, "uncertain": 0.01})
        body = {"answers": {"verdict": {"choice": choice, "confidence": 0.97, "probabilities": probs}}}
        return FakeResponse(json.dumps(body).encode())


def _make_repo(tmp, files):
    subprocess.run(["git", "init", "-q"], cwd=tmp, check=True)
    subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=tmp, check=True)
    subprocess.run(["git", "config", "user.name", "t"], cwd=tmp, check=True)
    for name, content in files.items():
        with open(os.path.join(tmp, name), "w") as fh:
            fh.write(content)
    subprocess.run(["git", "add", "-A"], cwd=tmp, check=True)
    subprocess.run(["git", "commit", "-qm", "init"], cwd=tmp, check=True)
    return subprocess.run(["git", "rev-parse", "HEAD"], cwd=tmp, capture_output=True, text=True).stdout.strip()


def _allowlist(tmp, sha):
    entries = [
        {"detector": "CustomRegex", "name": "PII account suffix", "value": "4242",
         "commit": sha, "file": "lines.txt"},
        {"detector": "Presidio", "name": "PII name", "value": "Wei Ling Tan",
         "commit": sha, "file": "lines.txt"},
    ]
    fd, path = tempfile.mkstemp(suffix=".json")
    os.close(fd)
    with open(path, "w") as fh:
        json.dump({"entries": entries}, fh)
    return path


class JevPiiEvalTest(unittest.TestCase):
    def setUp(self):
        FakeJevEval.calls = []
        self._real = urllib.request.urlopen
        urllib.request.urlopen = FakeJevEval()
        self.addCleanup(lambda: setattr(urllib.request, "urlopen", self._real))

    def _repo(self, tmp):
        sha = _make_repo(tmp, {"lines.txt":
                               "fixture account ending 4242 via laptop.tailnet.ts.net\n"
                               "Payment for Wei Ling Tan\n"})
        return sha, _allowlist(tmp, sha)

    def test_reconstruction_overlap_and_discard(self):
        with tempfile.TemporaryDirectory() as tmp:
            _sha, allow = self._repo(tmp)
            candidates, buckets = ev.build_candidates(tmp, allow)
        labelled = [c for c in candidates if not c["labelled_real"] and c["file"] == "lines.txt"]
        self.assertEqual([c["span"][2] for c in labelled], ["account-suffix", "person-name"])
        self.assertEqual(buckets["unlabelled_discarded"], 1)
        # The name line now yields a person-name candidate (#494), so no
        # reconstructable line lacks a weak candidate.
        self.assertEqual(buckets["no_weak_candidate"], 0)

    def test_cache_reset_and_canary_types(self):
        entries = json.load(open(os.path.join(ROOT, "scripts", "pii-scan-allowlist.json")))["entries"]
        phone = next(e["value"] for e in entries if e.get("name") == "PII SG phone")
        fresh = _load("jev_pii_scan_fresh", "jev-pii-scan.py")
        _s, weak_pre = fresh.candidates_for_line(f"call {phone}")
        self.assertNotIn("sg-phone", {w[2] for w in weak_pre})
        ev.reset_caches()
        self.assertEqual(scan._synthetic, set())
        self.assertEqual(scan._allowlist_values, set())
        _s, weak_post = scan.candidates_for_line(f"call {phone}")
        self.assertIn("sg-phone", {w[2] for w in weak_post})
        for c in ev.canaries():
            _s, weak = scan.candidates_for_line(c["line"])
            self.assertIn(c["type"], {w[2] for w in weak}, c["line"][:40])

    def test_byte_exact_canary_state(self):
        ev.reset_caches()
        c = ev.canaries()[0]
        strong, weak = scan.candidates_for_line(c["line"])
        own = [w for w in weak if w[2] == c["type"]][0]
        ev.judge_candidate({"type": own[2], "line": c["line"], "file": "eval-canary",
                            "lineno": 1, "span": own, "strong": strong}, "k")
        state = FakeJevEval.calls[-1]["state"]
        self.assertEqual(state,
                         "Detector: JevSemantic\n"
                         "Finding: account-suffix\n"
                         "Location: eval-canary:1\n"
                         "Context:\n"
                         "Your DBS account ending <account-suffix:4> was credited this morning.")

    def test_cap_canaries_first_and_overflow_fn(self):
        with tempfile.TemporaryDirectory() as tmp:
            _sha, allow = self._repo(tmp)
            rep = ev.run_eval("k", max_calls=3, allowlist_path=allow, repo=tmp)
        self.assertEqual(rep["calls"], 3)
        self.assertGreater(rep["overflow_real"], 0)
        self.assertEqual(rep["metrics"]["aggregate"]["precision"], 1.0)

    def test_dirty_tree_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            _sha, allow = self._repo(tmp)
            with open(os.path.join(tmp, "lines.txt"), "a") as fh:
                fh.write("dirty\n")
            with self.assertRaises(ev.EvalRefused):
                ev.run_eval("k", allowlist_path=allow, repo=tmp)

    def test_metrics_zero_denominator_blocks(self):
        rows = {"tp": 0, "fp": 0, "tn": 5, "fn": 3, "uncertain_real": 3,
                "uncertain_fp": 2, "scored": 10}
        m = ev.compute_metrics({"account-suffix": rows})
        self.assertEqual(m["per_type"]["account-suffix"]["precision"], 0.0)
        self.assertFalse(m["block_promotion_ok"])

    def test_report_contains_no_values(self):
        with tempfile.TemporaryDirectory() as tmp:
            _sha, allow = self._repo(tmp)
            rep = ev.run_eval("k", max_calls=6, allowlist_path=allow, repo=tmp)
        out = ev.format_report(rep)
        self.assertNotIn("1,234.56", out)
        self.assertNotIn("8123", out)
        self.assertIn("block_promotion_ok=", out)

    def test_uncertain_fp_not_double_counted(self):
        def fake(request, timeout=None):
            body = {"answers": {"verdict": {"choice": "uncertain", "confidence": 0.5,
                    "probabilities": {"real_pii": 0.34, "false_positive": 0.33, "uncertain": 0.33}}}}
            return FakeResponse(json.dumps(body).encode())

        with tempfile.TemporaryDirectory() as tmp:
            _sha, allow = self._repo(tmp)
            candidates, _b = ev.build_candidates(tmp, allow)
            # Person-name false candidates score "real" under the inverted
            # judge rule (#494), so they are not valid negatives.
            expected = sum(1 for c in candidates
                           if not c["labelled_real"] and c["type"] != "person-name")
            urllib.request.urlopen = fake
            try:
                rep = ev.run_eval("k", allowlist_path=allow, repo=tmp)
            finally:
                urllib.request.urlopen = FakeJevEval()
        self.assertEqual(rep["metrics"]["aggregate"]["valid_negatives"], expected)

    def test_missing_type_blocks_promotion(self):
        perfect = {"tp": 10, "fp": 0, "tn": 10, "fn": 0, "uncertain_real": 0,
                   "uncertain_fp": 0, "scored": 20}
        per_type = {t: dict(perfect) for t in ev.TYPES if t != "card-luhn"}
        m = ev.compute_metrics(per_type)
        self.assertIn("card-luhn", m["unrated_types"])
        self.assertFalse(m["block_promotion_ok"])

    def test_no_duplicate_scoring_keys(self):
        with tempfile.TemporaryDirectory() as tmp:
            sha = _make_repo(tmp, {"lines.txt": "fixture account ending 4242 via laptop.tailnet.ts.net\n"})
            fd, allow = tempfile.mkstemp(suffix=".json")
            os.write(fd, json.dumps({"entries": [
                {"detector": "CustomRegex", "name": "PII account suffix", "value": "4242",
                 "commit": sha, "file": "lines.txt"},
                {"detector": "CustomRegex", "name": "PII account suffix", "value": "424",
                 "commit": sha, "file": "lines.txt"},
            ]}).encode())
            os.close(fd)
            candidates, _b = ev.build_candidates(tmp, allow)
        labelled = [c for c in candidates if not c["labelled_real"] and c["file"] == "lines.txt"]
        self.assertEqual([c["type"] for c in labelled], ["account-suffix"])

    def test_main_strict_args_and_allowlist_failure(self):
        saved = os.environ.get("JEV_API_KEY")
        os.environ["JEV_API_KEY"] = "k"
        try:
            self.assertEqual(ev.main(["--bogus", "x"]), 2)
            self.assertEqual(ev.main(["--expect-sha"]), 2)
            self.assertEqual(ev.main(["--expect-sha="]), 2)
        finally:
            if saved is None:
                os.environ.pop("JEV_API_KEY", None)
            else:
                os.environ["JEV_API_KEY"] = saved
        with tempfile.TemporaryDirectory() as tmp:
            _make_repo(tmp, {"lines.txt": "clean\n"})
            with self.assertRaises(ev.EvalRefused):
                ev.run_eval("k", allowlist_path=os.path.join(tmp, "missing.json"), repo=tmp)

    def test_overlap_after_discard_still_labels(self):
        with tempfile.TemporaryDirectory() as tmp:
            sha = _make_repo(tmp, {"lines.txt": "fixture account ending 4242 via laptop.tailnet.ts.net\n"})
            fd, allow = tempfile.mkstemp(suffix=".json")
            os.write(fd, json.dumps({"entries": [
                {"detector": "CustomRegex", "name": "PII tailnet", "value": "laptop.tailnet.ts.net",
                 "commit": sha, "file": "lines.txt"},
                {"detector": "CustomRegex", "name": "PII account suffix", "value": "4242",
                 "commit": sha, "file": "lines.txt"},
            ]}).encode())
            os.close(fd)
            candidates, _b = ev.build_candidates(tmp, allow)
        labelled = [c for c in candidates if not c["labelled_real"] and c["file"] == "lines.txt"]
        self.assertEqual(sorted(c["type"] for c in labelled), ["account-suffix", "tailnet-host"])

    def test_max_calls_validated(self):
        saved = os.environ.get("JEV_API_KEY")
        os.environ["JEV_API_KEY"] = "k"
        try:
            self.assertEqual(ev.main(["--max-calls", "abc"]), 2)
            self.assertEqual(ev.main(["--max-calls=-5"]), 2)
            self.assertEqual(ev.main(["--max-calls=301"]), 2)
        finally:
            if saved is None:
                os.environ.pop("JEV_API_KEY", None)
            else:
                os.environ["JEV_API_KEY"] = saved
        with tempfile.TemporaryDirectory() as tmp:
            _make_repo(tmp, {"lines.txt": "clean\n"})
            with self.assertRaises(ev.EvalRefused):
                ev.run_eval("k", max_calls=301, repo=tmp)

    def test_main_missing_key_returns_2(self):
        saved = os.environ.pop("JEV_API_KEY", None)
        out = io.StringIO()
        try:
            with redirect_stdout(out):
                code = ev.main([])
        finally:
            if saved is not None:
                os.environ["JEV_API_KEY"] = saved
        self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main()
