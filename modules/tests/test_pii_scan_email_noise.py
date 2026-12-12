"""The scheduled PII scan email lists likely-real findings, not noise.

Covers the scan-email clean-up: candidates JEV never checked (cap overflow)
move to an attachment behind a count line; card-shaped numbers that fail the
card checksum are left out and counted; GitHub co-author trailers are not
sent to JEV as names; names and numbers split across concatenated string
literals are still found; and the scanner's own test files can allowlist
fixture values for every commit. Every value here is synthetic.
"""
import contextlib
import importlib.util
import io
import json
import os
import smtplib
import subprocess
import tempfile
import unittest
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))


def _load(name, filename):
    spec = importlib.util.spec_from_file_location(name, os.path.join(ROOT, "scripts", filename))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


alert = _load("pii_scan_alert_noise", "pii-scan-alert.py")
scan = _load("jev_pii_scan_noise", "jev-pii-scan.py")

ENV = {"SMTP_USERNAME": "sender@example.com", "SMTP_PASSWORD": "hunter2-synthetic",
       "PII_SCAN_EMAIL_TO": "owner@example.com", "FULL_HISTORY": "true"}
SPLIT_NAME = "Zed " + "Quill"
LUHN_CARD = "4242" * 4
NOT_LUHN_CARD = "5399" + "0" * 11
SELF_FILE = "modules/tests/test_jev_pii_scan.py"


def record(detector, name, raw, commit="a" * 40, file="notes.txt", line=3):
    git = {"commit": commit, "line": line}
    if file:
        git["file"] = file
    return json.dumps({"DetectorName": detector, "ExtraData": {"name": name}, "Raw": raw,
                       "SourceMetadata": {"Data": {"Git": git}}})


def overflow(raw, line=1):
    return record("JevSemanticOverflow", "PII unscanned overflow", raw, line=line)


def confirmed(raw="zed.quill@example.com"):
    return record("CustomRegex", "PII email", raw)


class FakeSMTP:
    sent = []

    def __init__(self, *a, **kw):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def login(self, *a):
        pass

    def send_message(self, message):
        FakeSMTP.sent.append(message)


def run_alert(lines, allowlist=None):
    """Run pii-scan-alert main() over lines; return (code, output, sent)."""
    FakeSMTP.sent = []
    real_smtp = smtplib.SMTP_SSL
    smtplib.SMTP_SSL = FakeSMTP
    out = io.StringIO()
    saved = dict(os.environ)
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "f.jsonl")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("".join(line + "\n" for line in lines))
        os.environ.update(ENV)
        os.environ.pop("JEV_API_KEY", None)
        if allowlist is not None:
            allow_path = os.path.join(tmp, "allow.json")
            with open(allow_path, "w", encoding="utf-8") as fh:
                json.dump({"entries": allowlist}, fh)
            os.environ["PII_SCAN_ALLOWLIST"] = allow_path
        try:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                code = alert.main(["pii-scan-alert.py", path])
        finally:
            os.environ.clear()
            os.environ.update(saved)
            smtplib.SMTP_SSL = real_smtp
    return code, out.getvalue(), FakeSMTP.sent


def body(message):
    return message.get_body(("plain",)).get_content()


def attachments(message):
    return {part.get_filename(): part.get_content() for part in message.iter_attachments()}


class OverflowCollapseTest(unittest.TestCase):
    def test_overflow_moves_to_attachment_behind_a_count(self):
        code, output, sent = run_alert([confirmed(), overflow("Alpha Beta"), overflow("Gamma Delta", 9)])
        self.assertEqual(code, 0)
        self.assertEqual(len(sent), 1)
        text = body(sent[0])
        self.assertIn("zed.quill@example.com", text)
        self.assertNotIn("Alpha Beta", text)
        self.assertNotIn("Gamma Delta", text)
        self.assertIn("2 candidate(s)", text)
        files = attachments(sent[0])
        self.assertEqual(list(files), [alert.OVERFLOW_ATTACHMENT])
        listing = files[alert.OVERFLOW_ATTACHMENT]
        # Nothing collapsed is lost: every value and location is in the file.
        self.assertIn("Alpha Beta", listing)
        self.assertIn("Gamma Delta", listing)
        self.assertIn("notes.txt:9", listing)
        self.assertNotIn("Alpha Beta", output)

    def test_overflow_only_run_still_emails(self):
        _code, _out, sent = run_alert([overflow("Alpha Beta")])
        self.assertEqual(len(sent), 1)
        self.assertNotIn("Alpha Beta", sent[0]["Subject"])
        self.assertNotIn("found PII", sent[0]["Subject"])
        self.assertIn("1 candidate(s)", body(sent[0]))
        self.assertIn("Alpha Beta", attachments(sent[0])[alert.OVERFLOW_ATTACHMENT])

    def test_no_attachment_without_overflow(self):
        _code, _out, sent = run_alert([confirmed()])
        self.assertEqual(attachments(sent[0]), {})
        self.assertIn("found PII", sent[0]["Subject"])


class CardChecksumTest(unittest.TestCase):
    def test_card_failing_checksum_left_out_and_counted(self):
        _code, _out, sent = run_alert([record("CustomRegex", "PII card", NOT_LUHN_CARD), confirmed()])
        text = body(sent[0])
        self.assertNotIn(NOT_LUHN_CARD, text)
        self.assertIn("1 card-shaped number(s)", text)

    def test_card_passing_checksum_still_reported(self):
        spaced = " ".join(LUHN_CARD[i:i + 4] for i in range(0, 16, 4))
        for value in (LUHN_CARD, spaced):
            _code, _out, sent = run_alert([record("CustomRegex", "PII card", value)])
            self.assertIn(value, body(sent[0]), value)

    def test_only_card_findings_are_checksum_filtered(self):
        _code, _out, sent = run_alert([record("CustomRegex", "PII SG phone", NOT_LUHN_CARD)])
        self.assertIn(NOT_LUHN_CARD, body(sent[0]))


class SelfTestAllowlistTest(unittest.TestCase):
    def entry(self, file=SELF_FILE, commit="*"):
        return {"detector": "Presidio", "name": "PII name", "value": SPLIT_NAME, "commit": commit, "file": file}

    def test_any_commit_entry_covers_every_commit_of_a_scanner_test_file(self):
        lines = [record("Presidio", "PII name", SPLIT_NAME, commit=c * 40, file=SELF_FILE) for c in "ab"]
        _code, _out, sent = run_alert(lines + [confirmed()], allowlist=[self.entry()])
        self.assertNotIn(SPLIT_NAME, body(sent[0]))

    def test_any_commit_entry_is_file_and_value_exact(self):
        other_file = record("Presidio", "PII name", SPLIT_NAME, file="docs/notes.md")
        other_value = record("Presidio", "PII name", "Other Person", file=SELF_FILE)
        _code, _out, sent = run_alert([other_file, other_value], allowlist=[self.entry()])
        text = body(sent[0])
        self.assertIn(SPLIT_NAME, text)
        self.assertIn("Other Person", text)

    def test_any_commit_entry_outside_scanner_tests_turns_the_run_red(self):
        code, output, sent = run_alert([confirmed()], allowlist=[self.entry(file="docs/notes.md")])
        self.assertEqual(code, 1)
        self.assertEqual(sent, [])
        self.assertNotIn(SPLIT_NAME, output)

    def test_repo_allowlist_loads(self):
        allowed = alert.load_allowlist()
        self.assertTrue(allowed)


class TrailerTest(unittest.TestCase):
    def _repo(self, tmp, message):
        for args in (["init", "-q"], ["config", "user.email", "t@example.com"], ["config", "user.name", "t"]):
            subprocess.run(["git", *args], cwd=tmp, check=True)
        with open(os.path.join(tmp, "a.txt"), "w") as fh:
            fh.write("clean\n")
        subprocess.run(["git", "add", "-A"], cwd=tmp, check=True)
        subprocess.run(["git", "commit", "-qm", message], cwd=tmp, check=True)

    def test_coauthor_trailer_is_not_a_name_candidate(self):
        with tempfile.TemporaryDirectory() as tmp:
            self._repo(tmp, "Subject\n\nCo-authored-by: Zed Quill <1+zq@users.noreply.github.com>\n"
                            "Signed-off-by: Ada Vole <ada@example.com>")
            _r, _o, counts = scan.history_records(key="", full=True, cwd=tmp)
        self.assertEqual(counts.get("weak_no_key", 0), 0, counts)

    def test_name_in_message_body_is_still_a_candidate(self):
        with tempfile.TemporaryDirectory() as tmp:
            self._repo(tmp, "Subject\n\nPaid Zed Quill back")
            _r, _o, counts = scan.history_records(key="", full=True, cwd=tmp)
        self.assertEqual(counts.get("weak_no_key", 0), 1, counts)

    def test_strong_value_on_trailer_line_still_reported(self):
        personal = "zed.quill@" + "gmail.com"
        items = [("c" * 40, None, 0, f"Co-authored-by: Zed Quill <{personal}>")]
        records, _o, _c = scan.scan_items(items, key="")
        self.assertTrue(any(r["tier"] == "strong" for r in records), records)


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def fake_jev_real(request, timeout=None):
    body_ = {"answers": {"verdict": {"choice": "real_pii", "confidence": 0.97,
                                     "probabilities": {"real_pii": 0.97, "false_positive": 0.02, "uncertain": 0.01}}}}
    return FakeResponse(json.dumps(body_).encode())


class SplitLiteralTest(unittest.TestCase):
    def setUp(self):
        real = urllib.request.urlopen
        urllib.request.urlopen = fake_jev_real
        self.addCleanup(setattr, urllib.request, "urlopen", real)

    def test_join_reports_seams(self):
        joined, seams = scan.join_concatenated_literals('x = "Zed " + "Quill"')
        self.assertEqual(joined, 'x = "Zed Quill"')
        self.assertEqual(seams, [joined.index("Quill")])
        self.assertIsNone(scan.join_concatenated_literals('x = "Zed", "Quill"'))
        self.assertIsNone(scan.join_concatenated_literals("no strings here"))

    def test_split_name_found_in_each_split_shape(self):
        for line in ('NAME = "Zed " + "Quill"', "NAME = 'Zed' + ' Quill'",
                     'NAME = "Ze" + "d Quill"', 'NAME = ("Zed " "Quill")',
                     "const n = 'Zed ' + 'Quill';"):
            records, _o, _c = scan.scan_items([("c" * 40, "t.py", 3, line)], key="k", join_literals=True)
            # One finding per name; the implicit-concat shape was already
            # caught on the raw line, quotes and all.
            spans = [scan._squash(r["span"]) for r in records if r["type"] == "person-name"]
            self.assertEqual(spans, [SPLIT_NAME], line)

    def test_split_long_number_is_a_strong_hit(self):
        line = 'REF = "99999999" + "99999999"'
        records, _o, _c = scan.scan_items([("c" * 40, "t.py", 3, line)], key="", join_literals=True)
        self.assertIn("9" * 16, [r["span"] for r in records if r["tier"] == "strong"])

    def test_joined_strong_in_test_file_not_reported_but_in_prod_file_is(self):
        line = 'personal = "zed.quill@" + "gmail.com"'
        whole = "zed.quill@" + "gmail.com"
        test_records, _o, _c = scan.scan_items(
            [("c" * 40, "modules/tests/test_fixture.py", 3, line)], key="", join_literals=True)
        self.assertNotIn(whole,
                         [r["span"] for r in test_records if r["tier"] == "strong"], test_records)
        prod_records, _o, _c = scan.scan_items(
            [("c" * 40, "src/t.py", 3, line)], key="", join_literals=True)
        self.assertIn(whole,
                      [r["span"] for r in prod_records if r["tier"] == "strong"], prod_records)

    def test_repeated_weak_line_judged_once_in_history(self):
        items = [("c" * 40, f"f{i}.py", i, 'NAME = "Zed Quill"') for i in range(3)]
        _r, _o, counts = scan.scan_items(items, key="", join_literals=True)
        self.assertEqual(counts.get("weak_no_key", 0), 1, counts)
        # Diff mode never dedups: every occurrence keeps its own context.
        _r, _o, counts = scan.scan_items(items, mode="diff", key="")
        self.assertEqual(counts.get("weak_no_key", 0), 3, counts)

    def test_same_weak_value_in_different_contexts_judged_separately(self):
        items = [("c" * 40, "a.py", 1, 'NAME = "Zed Quill"'),
                 ("c" * 40, "b.py", 1, "Paid Zed Quill back")]
        _r, _o, counts = scan.scan_items(items, key="", join_literals=True)
        self.assertEqual(counts.get("weak_no_key", 0), 2, counts)

    def test_unsplit_name_not_reported_twice(self):
        line = 'NAME = "Zed Quill" + suffix + "x"'
        records, _o, _c = scan.scan_items([("c" * 40, "t.py", 3, line)], key="k", join_literals=True)
        self.assertEqual([r["span"] for r in records if r["type"] == "person-name"], [SPLIT_NAME])

    def test_diff_gate_does_not_join(self):
        records, _o, _c = scan.scan_items([(None, "t.py", 3, 'NAME = "Zed " + "Quill"')], mode="diff", key="k")
        self.assertEqual([r for r in records if r["type"] == "person-name"], [])

    def test_history_output_carries_the_joined_value(self):
        with tempfile.TemporaryDirectory() as tmp:
            for args in (["init", "-q"], ["config", "user.email", "t@example.com"], ["config", "user.name", "t"]):
                subprocess.run(["git", *args], cwd=tmp, check=True)
            with open(os.path.join(tmp, "t.py"), "w") as fh:
                fh.write('NAME = "Zed " + "Quill"\n')
            subprocess.run(["git", "add", "-A"], cwd=tmp, check=True)
            subprocess.run(["git", "commit", "-qm", "init"], cwd=tmp, check=True)
            records, _o, _c = scan.history_records(key="k", full=True, cwd=tmp)
        self.assertIn(SPLIT_NAME, [r["Raw"] for r in records])


class NameCoverTest(unittest.TestCase):
    """A person name allowlisted for one file stays excused in a new file or
    commit; a lone uncovered token beside a covered one is not a name."""

    def collect(self, raw, allowed_values):
        allowed = {("Presidio", "PII name", v, "a" * 40, "seed.txt") for v in allowed_values}
        return alert.collect([record("Presidio", "PII name", raw, file="new/file.py")], None, allowed)

    def test_allowlisted_name_excused_in_new_file(self):
        ada = "Ada " + "Lovelace"
        self.assertEqual(self.collect(ada, [ada]), {})

    def test_lone_uncovered_token_beside_covered_one_is_excused(self):
        self.assertEqual(self.collect("Ada EUR", ["Ada " + "Lovelace"]), {})

    def test_uncovered_name_still_reported(self):
        found = self.collect(SPLIT_NAME, ["Ada " + "Lovelace"])
        self.assertIn(("PII name", SPLIT_NAME), found)

    def test_different_surname_still_reported(self):
        raw = "Ada " + "Smith"
        self.assertIn(("PII name", raw), self.collect(raw, ["Ada " + "Lovelace"]))

    def test_different_first_name_still_reported(self):
        raw = "John " + "Lovelace"
        self.assertIn(("PII name", raw), self.collect(raw, ["Ada " + "Lovelace"]))

    def test_cross_entry_mix_still_reported(self):
        raw = "Ada " + "Hopper"
        found = self.collect(raw, ["Ada " + "Lovelace", "Grace " + "Hopper"])
        self.assertIn(("PII name", raw), found)


if __name__ == "__main__":
    unittest.main()
