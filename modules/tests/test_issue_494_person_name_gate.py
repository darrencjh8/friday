#!/usr/bin/env python3
"""Control for friday #494: the JEV PII diff gate must block a real
Title-case account/person name added in a diff, while letting confident
false positives and JEV errors through.

Spike basis (issue #494): live JEV judged the #482 real account name
false_positive at low confidence (0.2-0.49) in its original contexts, and
fixture names false_positive at 0.94. So diff mode blocks person-name
candidates unless JEV confidently confirms false_positive.

No flagged literal is written whole: the name is assembled from parts.
JEV is faked at urllib.request.urlopen (test_jev_pii_scan pattern).

Run: python3 modules/tests/test_issue_494_person_name_gate.py
"""
import importlib.util
import io
import json
import os
import shutil
import sys
import tempfile
import unicodedata
import unittest
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))

spec = importlib.util.spec_from_file_location(
    "jev_pii_scan_494", os.path.join(ROOT, "scripts", "jev-pii-scan.py"))
scan = importlib.util.module_from_spec(spec)
spec.loader.exec_module(scan)

REALISH = "Orla Vance"  # made-up person-shaped name
REALISH_LINE = f"new loan account ({REALISH}) silently inflated the balance jevfplow"
UNCERTAIN_LINE = f"new loan account ({REALISH}) silently inflated the balance"
FIXTURE_LINE = f"expect pending_accounts to equal [{REALISH}] jevfp"
ALLOWLISTED_NAME = "Wei " + "Ling Tan"
SCRIPT_DEPS = ("jev-pii-scan.py", "check-no-pii.py", "pii_patterns.py",
               "pii-patterns.hashed.json", "pii-synthetic-numbers.txt",
               "pii-scan-allowlist.json")


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakeJev:
    error = None

    def __call__(self, request, timeout=None):
        if FakeJev.error is not None:
            raise FakeJev.error
        state = json.loads(request.data).get("state", "")
        if "jevfplow" in state:
            choice, conf, probs = (
                "false_positive", 0.49,
                {"false_positive": 0.49, "real_pii": 0.15, "uncertain": 0.36})
        elif "jevreal" in state:
            choice, conf, probs = (
                "real_pii", 0.97,
                {"real_pii": 0.97, "false_positive": 0.02, "uncertain": 0.01})
        elif "jevfp" in state:
            choice, conf, probs = (
                "false_positive", 0.94,
                {"false_positive": 0.94, "real_pii": 0.03, "uncertain": 0.03})
        else:
            choice, conf, probs = (
                "uncertain", 0.5,
                {"real_pii": 0.34, "false_positive": 0.33, "uncertain": 0.33})
        body = {"answers": {"verdict": {
            "choice": choice, "confidence": conf, "probabilities": probs}}}
        return FakeResponse(json.dumps(body).encode())


def _diff(added_line):
    return ("diff --git a/a.txt b/a.txt\n--- a/a.txt\n+++ b/a.txt\n"
            "@@ -0,0 +1 @@\n+" + added_line + "\n")


class TestIssue494(unittest.TestCase):
    def setUp(self):
        FakeJev.error = None
        self._real = urllib.request.urlopen
        urllib.request.urlopen = FakeJev()
        self.addCleanup(lambda: setattr(urllib.request, "urlopen", self._real))

    def _tools_pr_failure(self):
        def load_from(root, name):
            spec = importlib.util.spec_from_file_location(
                name, os.path.join(root, "scripts", "jev-pii-scan.py"))
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            return mod

        failures = []
        with tempfile.TemporaryDirectory() as tmp:
            roots = {}
            for label in ("base", "head"):
                dest = os.path.join(tmp, label, "scripts")
                os.makedirs(dest)
                for dep in SCRIPT_DEPS:
                    shutil.copy(os.path.join(ROOT, "scripts", dep), dest)
                roots[label] = os.path.join(tmp, label)
            head_allow = os.path.join(roots["head"], "scripts",
                                      "pii-scan-allowlist.json")
            data = json.load(open(head_allow, encoding="utf-8"))
            data["entries"].append({
                "detector": "Presidio", "name": "PII name", "value": REALISH,
                "commit": "a" * 40, "file": "x.md"})
            json.dump(data, open(head_allow, "w", encoding="utf-8"))
            line = f"new loan account ({REALISH}) silently inflated"
            _s, base_weak = load_from(roots["base"], "scan494base").candidates_for_line(line)
            if "person-name" not in {w[2] for w in base_weak}:
                failures.append("base-script (.tools) copy yields no person-name candidate")
            _s, head_weak = load_from(roots["head"], "scan494head").candidates_for_line(line)
            if any(w[2] == "person-name" for w in head_weak):
                failures.append("head-script (.pr) copy still yields candidate despite entry")
        return failures[0] if failures else None

    def _round2_failures(self):
        failures = []
        accents = "Jos" + "é Garc" + "ía"
        initial = "John " + "A. Smith"
        bare_initial = "John " + "A Smith"
        for name in (accents, initial, bare_initial):
            _s, weak = scan.candidates_for_line(f"account holder {name} confirmed")
            if "person-name" not in {w[2] for w in weak}:
                failures.append(f"no person-name candidate for {name!r}")
        # Cap composition (#494 M1): non-person candidates judge first.
        items = [
            (None, "a.md", 1, f"new loan account ({REALISH}) inflated jevreal", None),
            (None, "b.md", 1, f"payment from account ending 4242 jevreal", None),
            (None, "c.md", 1, f"another ({REALISH}) inflated jevreal", None),
        ]
        records, overflow, _c = scan.scan_items(items, mode="raw", key="k", max_weak=2)
        judged_types = {r["type"] for r in records}
        if "account-suffix" not in judged_types:
            failures.append("cap starved account-suffix behind person-name candidates")
        # Adjacent Title word must not defeat an allowlisted value (#494 L1).
        adj_line = f"Account {ALLOWLISTED_NAME} paid"
        _s, weak = scan.candidates_for_line(adj_line)
        spans = [adj_line[s:e] for s, e, t in weak if t == "person-name"]
        if any(ALLOWLISTED_NAME in sp for sp in spans):
            failures.append("maximal span swallows allowlisted value with adjacent word")
        return failures

    def _round3_failures(self):
        failures = []
        john_smith = "John " + "Smith"
        cases = [
            (f"payee A. {john_smith} paid", [f"A. {john_smith}"]),
            (f"payee {john_smith} B paid", [john_smith]),
            (f"payee {ALLOWLISTED_NAME.rsplit(' ', 1)[0]} A Smith paid",
             [f"A {john_smith.split(' ')[1]}"]),
            (f"payee {ALLOWLISTED_NAME}. The account was credited", []),
        ]
        for line, expected in cases:
            _s, weak = scan.candidates_for_line(line)
            texts = [line[s:e] for s, e, t in weak if t == "person-name"]
            if texts != expected:
                failures.append(f"round3 spans for {line[:40]!r}: {texts} != {expected}")
        line = f"payee {REALISH}. Next step today"
        _s, weak = scan.candidates_for_line(line)
        texts = [line[s:e] for s, e, t in weak if t == "person-name"]
        if any("Next" in t for t in texts) or not any(t.rstrip(".") == REALISH for t in texts):
            failures.append(f"sentence-period run spans wrong: {texts}")
        return failures

    def _round4_failures(self):
        failures = []
        first, last = REALISH.split(" ")
        for sep in ("  ", "\t", " "):
            line = f"payee {first}{sep}{last} paid"
            _s, weak = scan.candidates_for_line(line)
            spans = [line[s:e] for s, e, t in weak if t == "person-name"]
            if not any(sp.split() == [first, last] for sp in spans):
                failures.append(f"no person-name span across {sep!r} separator: {spans}")
        line = f"payee {ALLOWLISTED_NAME.replace(' ', ' ')} paid"
        _s, weak = scan.candidates_for_line(line)
        spans = [line[s:e] for s, e, t in weak if t == "person-name"]
        if any(sp.split() == ALLOWLISTED_NAME.split() for sp in spans):
            failures.append(f"allowlisted name across NBSP still candidate: {spans}")
        return failures

    def _round5_failures(self):
        failures = []
        first, last = REALISH.split(" ")

        def spans_of(line, typ="person-name"):
            _s, weak = scan.candidates_for_line(line)
            return [line[s:e] for s, e, t in weak if t == typ]

        for line, want in (
            (f"Holder: {last}, {first} paid", [last, first]),
            (f"Holder: {first}, {last} paid", [first, last]),
            (f"payee {first} {last.upper()} paid", [first, last.upper()]),
            (f"payee {first.upper()} {last} paid", [first.upper(), last]),
        ):
            spans = spans_of(line)
            if not any(sp.replace(",", " ").split() == want for sp in spans):
                failures.append(f"round5 no span {want} in {spans} for {line[:30]!r}")
        pure = f"payee {REALISH.upper()} paid"
        if spans_of(pure) or not spans_of(pure, "caps-name"):
            failures.append("pure-caps name must stay caps-name only")
        if spans_of(f"payee {first} USD paid"):
            failures.append("tech-word caps token joined person-name run")
        aline = ALLOWLISTED_NAME.rsplit(" ", 1)
        line = f"payee {aline[0]} {aline[1].upper()} paid"
        if spans_of(line):
            failures.append("allowlisted name with caps surname still candidate")
        return failures

    def _round6_failures(self):
        failures = []
        first, last = REALISH.split(" ")
        cases = [
            "account holder Ahmad " + "bin Ali confirmed",
            "Siti " + "bte Abdullah paid",
            "Ludwig " + "van Beethoven paid",
            "Juan " + "de la Cruz paid",
            f"holder {first} a/l {last} paid",
            f"holder {first} s/o {last} paid",
        ]
        for line in cases:
            _s, weak = scan.candidates_for_line(line)
            if "person-name" not in {w[2] for w in weak}:
                failures.append(f"round6 no person-name for {line[:36]!r}")
        _s, weak = scan.candidates_for_line("bin Ali paid")
        if any(w[2] == "person-name" for w in weak):
            failures.append("leading particle alone joined a person-name run")
        real_synth = scan.synthetic_values
        try:
            scan.synthetic_values = lambda: {f"{last}, {first}"}
            line = f"Holder: {last}, {first.upper()} paid"
            _s, weak = scan.candidates_for_line(line)
            if any(w[2] == "person-name" for w in weak):
                failures.append("comma-stored allowlist value caps variant still candidate")
        finally:
            scan.synthetic_values = real_synth
        return failures

    def _round7_failures(self):
        failures = []
        cases = [
            "Juan " + "de los Reyes paid",
            "Maria " + "dos Santos paid",
            "Siti " + "binte Abdullah paid",
            "Mohammed " + "ben Ali paid",
            "Ana " + "dela Cruz paid",
            f"payee {REALISH.replace(' ', '_')} paid",
            f"payee_{REALISH.replace(' ', '_')} paid",
        ]
        for line in cases:
            _s, weak = scan.candidates_for_line(line)
            if "person-name" not in {w[2] for w in weak}:
                failures.append(f"round7 no person-name for {line[:36]!r}")
        return failures

    def _round8_failures(self):
        failures = []
        cases = [
            "Joao " + "e Silva paid",
            "Juan " + "y Garcia paid",
            "Mohammed " + "al-Bakri paid",
            "Fatima " + "al-Zahra paid",
            "Juan " + "de-la-Cruz paid",
        ]
        for line in cases:
            _s, weak = scan.candidates_for_line(line)
            if "person-name" not in {w[2] for w in weak}:
                failures.append(f"round8 no person-name for {line[:36]!r}")
        line = "payee Maria " + "Clara y Santos paid"
        _s, weak = scan.candidates_for_line(line)
        spans = [w for w in weak if w[2] == "person-name"]
        texts = [line[s:e] for s, e, _t in spans]
        if "Maria Clara y Santos" not in texts:
            failures.append(f"round8 partial span for y-name: {texts}")
        elif spans:
            snippet = scan.build_snippet(line, spans[0], _s, weak, mode="diff")
            if "Santos" in snippet:
                failures.append("round8 snippet leaks surname after y")
        accented = "Jos" + "é Garc" + "ía"
        nfcline = unicodedata.normalize("NFD", f"payee {accented} paid")
        _s, weak = scan.candidates_for_line(nfcline)
        texts = [unicodedata.normalize("NFC", nfcline[s:e])
                 for s, e, t in weak if t == "person-name"]
        if accented not in texts:
            failures.append(f"round8 no NFD span: {texts}")
        return failures

    def _round9_failures(self):
        failures = []
        cases = [
            "Fatima " + "bint Muhammad paid",
            "Hans " + "von und zu Guttenberg paid",
            "Maria " + "delle Grazie paid",
            "Rhys " + "ap Thomas paid",
            "Marie " + "d'Artagnan paid",
            "Jean " + "l'Hospital paid",
        ]
        for line in cases:
            _s, weak = scan.candidates_for_line(line)
            if "person-name" not in {w[2] for w in weak}:
                failures.append(f"round9 no person-name for {line[:36]!r}")
        line = "payee Marie " + "d'Artagnan paid"
        _s, weak = scan.candidates_for_line(line)
        spans = [w for w in weak if w[2] == "person-name"]
        if spans:
            snippet = scan.build_snippet(line, spans[0], _s, weak, mode="diff")
            if "Artagnan" in snippet:
                failures.append("round9 snippet leaks d' surname fragment")
        real_ws = scan.weak_spans
        calls = []

        def counting_ws(text):
            calls.append(text)
            return real_ws(text)

        perf_line = f"{REALISH} paid John Smith paid Jane Doe paid"
        try:
            scan.weak_spans = counting_ws
            scan.scan_items([(None, "a.md", 1, perf_line, None)],
                            mode="raw", key="")
        finally:
            scan.weak_spans = real_ws
        if len(calls) > 2:
            failures.append(f"round9 weak_spans called {len(calls)}x for one line")
        return failures

    def _round10_failures(self):
        failures = []
        cases = [
            "Jean " + "du Pont paid",
            "Joan " + "of Arc paid",
            "Nils " + "af Ugglas paid",
            "Lars " + "av Ugglas paid",
            "Hans " + "vom Berg paid",
            "Rhys " + "ab Thomas paid",
            "Piet " + "aan den Berg paid",
            "Jan " + "bij de Boer paid",
            "Yossi " + "bar Cohen paid",
            "Leonardo " + "degli Albizzi paid",
            f"holder {REALISH.replace(' ', '/')} confirmed",
        ]
        for line in cases:
            _s, weak = scan.candidates_for_line(line)
            if "person-name" not in {w[2] for w in weak}:
                failures.append(f"round10 no person-name for {line[:36]!r}")
        john_smith = "John " + "Smith"
        line = f"payee {REALISH}/{john_smith.split(' ')[1]} paid"
        _s, weak = scan.candidates_for_line(line)
        spans = [w for w in weak if w[2] == "person-name"]
        texts = [line[s:e] for s, e, _t in spans]
        want = f"{REALISH}/{john_smith.split(' ')[1]}"
        if want not in texts:
            failures.append(f"round10 slash span partial: {texts}")
        elif spans:
            snippet = scan.build_snippet(line, spans[0], _s, weak, mode="diff")
            if john_smith.split(" ")[1] in snippet:
                failures.append("round10 snippet leaks slash surname")
        return failures

    def _round11_failures(self):
        failures = []
        jim = "Jim "
        smith = "Smith"
        cases = [
            "payee Sarah " + "bat Abraham paid",
            "payee Miriam " + "bat Yaakov paid",
            f"payee James ({jim.strip()}) {smith} paid",
            f"payee James '{jim.strip()}' {smith} paid",
            f'payee James "{jim.strip()}" {smith} paid',
            f"payee James [{jim.strip()}] {smith} paid",
            f"payee {REALISH} née {smith} paid",
            f"payee {REALISH} nee {smith} paid",
        ]
        for line in cases:
            _s, weak = scan.candidates_for_line(line)
            if "person-name" not in {w[2] for w in weak}:
                failures.append(f"round11 no person-name for {line[:36]!r}")
        _s, weak = scan.candidates_for_line("bat Abraham paid")
        if any(w[2] == "person-name" for w in weak):
            failures.append("leading bat alone joined a person-name run")
        line = f"payee {REALISH} née {smith} paid"
        _s, weak = scan.candidates_for_line(line)
        spans = [w for w in weak if w[2] == "person-name"]
        texts = [line[s:e] for s, e, _t in spans]
        if f"{REALISH} née {smith}" not in texts:
            failures.append(f"round11 née span truncated: {texts}")
        elif spans:
            snippet = scan.build_snippet(line, spans[0], _s, weak, mode="diff")
            if smith in snippet:
                failures.append("round11 snippet leaks maiden surname")
        line = f"payee James ({jim.strip()}) {smith} paid"
        _s, weak = scan.candidates_for_line(line)
        spans = [w for w in weak if w[2] == "person-name"]
        if spans:
            snippet = scan.build_snippet(line, spans[0], _s, weak, mode="diff")
            if smith in snippet:
                failures.append("round11 snippet leaks surname after bracket")
        return failures

    def _round12_failures(self):
        failures = []
        surname = ALLOWLISTED_NAME.rsplit(" ", 1)[1]
        cases = [
            "payee S. " + "Rajesh paid",
            "payee M " + "Kumar paid",
            f"payment to W. {surname} confirmed",
            "payee Ó " + "Briain paid",
            "payee James `Bob` Carter paid",
            "payee James *Bob* Carter paid",
            "payee James **Bob** Carter paid",
        ]
        for line in cases:
            _s, weak = scan.candidates_for_line(line)
            if "person-name" not in {w[2] for w in weak}:
                failures.append(f"round12 no person-name for {line[:36]!r}")
        code, _r, _c = scan.scan_diff(
            _diff("payee S. " + "Rajesh paid"), mode="block", enforce=True, key="k")
        if code != 1:
            failures.append(f"round12 initial+surname diff not blocked (exit {code})")
        return failures

    def _round13_failures(self):
        failures = []
        cases = [
            "payee S. " + "Rajesh".upper() + " paid",
            "payee M. " + "Palaniappan".upper() + " paid",
            "payee S. K. " + "Rajesh paid",
            "payee J. K. " + "Rowling paid",
        ]
        for line in cases:
            _s, weak = scan.candidates_for_line(line)
            if "person-name" not in {w[2] for w in weak}:
                failures.append(f"round13 no person-name for {line[:36]!r}")
        code, _r, _c = scan.scan_diff(
            _diff("payee S. K. " + "Rajesh paid"), mode="block", enforce=True, key="k")
        if code != 1:
            failures.append(f"round13 double-initial diff not blocked (exit {code})")
        code, _r, _c = scan.scan_diff(
            _diff("payee S. " + "Rajesh".upper() + " paid"),
            mode="block", enforce=True, key="k")
        if code != 1:
            failures.append(f"round13 caps-surname diff not blocked (exit {code})")
        return failures

    def _round14_failures(self):
        failures = []
        first, last = REALISH.split(" ")
        cases = [
            f"holder {first} a / l {last} confirmed",
            f"holder {first} s / o {last} confirmed",
            "Mohammed " + "al-bakri paid",
            "Juan " + "de-la-cruz paid",
            "Fatima " + "al-zahra paid",
            "Mary " + "o'Brien paid",
        ]
        for line in cases:
            _s, weak = scan.candidates_for_line(line)
            if "person-name" not in {w[2] for w in weak}:
                failures.append(f"round14 no person-name for {line[:36]!r}")
        line = f"payee {ALLOWLISTED_NAME} S. Rajesh paid"
        _s, weak = scan.candidates_for_line(line)
        texts = [line[s:e] for s, e, t in weak if t == "person-name"]
        if "S. Rajesh" not in texts:
            failures.append(f"round14 sub-run initial+surname dropped: {texts}")
        return failures

    def _round15_failures(self):
        failures = []
        cases = [
            "payee J.K. " + "Rowling paid",
            "payee A.J. " + "Smith paid",
            "payee A." + "Smith paid",
            "payee J. R. " + "Smith paid",
            "payee Sian " + "ferch Dafydd paid",
            "payee Sian " + "merch Dafydd paid",
            "payee Dafydd " + "map Gwilym paid",
            "U." + "S. Bank account opened today",
        ]
        for line in cases:
            _s, weak = scan.candidates_for_line(line)
            if "person-name" not in {w[2] for w in weak}:
                failures.append(f"round15 no person-name for {line[:36]!r}")
        _s, weak = scan.candidates_for_line("payee Smith, J. R. paid")
        if "person-name" not in {w[2] for w in weak}:
            failures.append("round15 surname-first trailing initials missed")
        code, _r, _c = scan.scan_diff(
            _diff("payee J.K. " + "Rowling paid"), mode="block", enforce=True, key="k")
        if code != 1:
            failures.append(f"round15 adjacent-initials diff not blocked (exit {code})")
        for line, full, frag in (
            ("payee Mary St. " + "John paid", "Mary St. John", "John"),
            ("payee John St. " + "Clair paid", "John St. Clair", "Clair"),
            (f"payee {REALISH} - Jones paid", f"{REALISH} - Jones", "Jones"),
        ):
            _s, weak = scan.candidates_for_line(line)
            spans = [w for w in weak if w[2] == "person-name"]
            texts = [line[s:e] for s, e, _t in spans]
            if full not in texts:
                failures.append(f"round15 span truncated for {line[:30]!r}: {texts}")
            elif spans:
                snippet = scan.build_snippet(line, spans[0], _s, weak, mode="diff")
                if frag in snippet:
                    failures.append(f"round15 snippet leaks {frag}")
        return failures

    def _name_form_failures(self):
        failures = []
        probes = [
            "Mc" + "Donald Smith",
            "Mary O'" + "Brien",
            "Anna-" + "Maria Smith",
            "Łuk" + "asz Żółwik",
            "Νί" + "κος Παπάς",
        ]
        for name in probes:
            line = f"payee {name} paid"
            _s, weak = scan.candidates_for_line(line)
            texts = [line[s:e] for s, e, t in weak if t == "person-name"]
            if name not in texts:
                failures.append(f"no full person-name span for {name!r}: {texts}")
        line = "payee Mary O'" + "Brien paid"
        _s, weak = scan.candidates_for_line(line)
        spans = [w for w in weak if w[2] == "person-name"]
        if spans:
            snippet = scan.build_snippet(line, spans[0], _s, weak, mode="diff")
            if "Brien" in snippet:
                failures.append("diff snippet leaks partial surname fragment")
        for junk in ("Plan A B rollout",):
            _s, weak = scan.candidates_for_line(junk)
            if any(t == "person-name" for _s2, _e2, t in weak):
                failures.append(f"junk person-name candidate for {junk!r}")
        return failures

    def _judge_failures(self, ev):
        failures = []

        def outcome_for(line, typ):
            _s, weaks = scan.candidates_for_line(line)
            spans = [w for w in weaks if w[2] == typ]
            if not spans:
                return f"no {typ} span for judge case"
            cand = {"type": typ, "line": line, "file": "t.md", "lineno": 1,
                    "span": spans[0], "strong": _s}
            return ev.judge_candidate(cand, "k")[0]

        cases = [
            (REALISH_LINE, "person-name", "real"),
            (FIXTURE_LINE, "person-name", "fp"),
            (UNCERTAIN_LINE, "person-name", "real"),
            (f"payee {'CANARY' + ' PERSON'} jevfplow", "caps-name", "uncertain"),
        ]
        for line, typ, expected in cases:
            got = outcome_for(line, typ)
            if got != expected:
                failures.append(f"judge {typ} on {line[:30]!r}: {got} != {expected}")
        FakeJev.error = RuntimeError("boom")
        try:
            got = outcome_for(REALISH_LINE, "person-name")
        finally:
            FakeJev.error = None
        if got != "error":
            failures.append(f"judge person-name on error: {got} != error")
        return failures

    def test_person_name_gate(self):
        failures = []
        _s, weak = scan.candidates_for_line(REALISH_LINE)
        if "person-name" not in {w[2] for w in weak}:
            failures.append("no person-name candidate for Title-case name line")
        code, _r, _c = scan.scan_diff(
            _diff(REALISH_LINE), mode="block", enforce=True, key="k")
        if code != 1:
            failures.append(f"FP-low-conf person-name diff not blocked (exit {code})")
        code, _r, _c = scan.scan_diff(
            _diff(FIXTURE_LINE), mode="block", enforce=True, key="k")
        if code != 0:
            failures.append(f"confident-FP person-name diff blocked (exit {code})")
        FakeJev.error = RuntimeError("boom")
        code, _r, _c = scan.scan_diff(
            _diff(REALISH_LINE), mode="block", enforce=True, key="k")
        if code != 0:
            failures.append(f"JEV-error person-name diff blocked (exit {code})")
        FakeJev.error = None
        _s, weak = scan.candidates_for_line(f"Payment for {ALLOWLISTED_NAME}")
        if any(w[2] == "person-name" for w in weak):
            failures.append("allowlisted fixture name still a person-name candidate")
        code, _r, _c = scan.scan_diff(
            _diff(UNCERTAIN_LINE), mode="block", enforce=True, key="k")
        if code != 1:
            failures.append(f"uncertain-verdict person-name diff not blocked (exit {code})")
        allow_diff = ("diff --git a/scripts/pii-scan-allowlist.json "
                      "b/scripts/pii-scan-allowlist.json\n"
                      "--- a/scripts/pii-scan-allowlist.json\n"
                      "+++ b/scripts/pii-scan-allowlist.json\n"
                      "@@ -0,0 +1 @@\n+\"value\": \"" + REALISH + "\" jevfplow\n")
        code, _r, _c = scan.scan_diff(
            allow_diff, mode="block", enforce=True, key="k")
        if code != 0:
            failures.append(f"allowlist-file person-name blocked (exit {code})")
        guard_failure = self._tools_pr_failure()
        if guard_failure:
            failures.append(guard_failure)
        ev_spec = importlib.util.spec_from_file_location(
            "jev_pii_eval_494", os.path.join(ROOT, "scripts", "jev-pii-eval.py"))
        ev = importlib.util.module_from_spec(ev_spec)
        ev_spec.loader.exec_module(ev)
        failures.extend(self._judge_failures(ev))
        failures.extend(self._round2_failures())
        failures.extend(self._name_form_failures())
        failures.extend(self._round3_failures())
        failures.extend(self._round4_failures())
        failures.extend(self._round5_failures())
        failures.extend(self._round6_failures())
        failures.extend(self._round7_failures())
        failures.extend(self._round8_failures())
        failures.extend(self._round9_failures())
        failures.extend(self._round10_failures())
        failures.extend(self._round11_failures())
        failures.extend(self._round12_failures())
        failures.extend(self._round13_failures())
        failures.extend(self._round14_failures())
        failures.extend(self._round15_failures())
        if failures:
            print("FAIL: test_issue_494_person_name_gate.TestIssue494."
                  "test_person_name_gate " + "; ".join(failures))
            sys.exit(1)
        print("test_issue_494_person_name_gate.TestIssue494."
              "test_person_name_gate: PASS")


if __name__ == "__main__":
    case = TestIssue494("test_person_name_gate")
    case.setUp()
    try:
        case.test_person_name_gate()
    finally:
        case.doCleanups()
