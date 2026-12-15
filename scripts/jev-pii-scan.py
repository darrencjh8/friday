#!/usr/bin/env python3
"""JEV semantic PII detection (#475): find what regex alone cannot judge.

Modes:
  history  git history weak-context candidates -> TruffleHog-shaped JSONL
           on stdout for scripts/pii-scan-alert.py (email step only).
  diff     unified diff on stdin, added lines only. Report mode (default)
           exits 0; block mode exits 1 on STRONG hits, on cap overflow,
           and (only with JEV_PII_ENFORCE=1) on confident-real WEAK hits.
           Person-name candidates invert in diff mode: they block unless
           JEV confidently confirms false_positive (#494).
  github   fetch one issue/PR/comment/review body via gh, scan title+body.
           Default: deduped warning comment (types/locations, no values).
           JEV_PII_ENFORCE=1: redact local spans in place after re-GET
           hash-compare. No GH_TOKEN -> no writes.

STRONG spans (check-no-pii matcher) are never sent to JEV and are never
gated by it. WEAK candidates go to JEV per candidate; in diff mode the
snippet placeholder-masks every WEAK/STRONG span and digit-masks plain
segments, so unpublished values never reach the vendor verbatim.
Stdout/stderr never carry candidate values. JEV fail-open throughout:
no key, error, uncertain, or low gate = not confident-real.

Env: JEV_API_KEY, JEV_PII_ENFORCE=1, JEV_PII_MAX_CHUNKS (default 200,
ponytail: cap prevents Sunday full-history call floods; overflow is
emitted/counted loudly, never silent), FULL_HISTORY (history mode).
"""
from __future__ import annotations

import codecs
import concurrent.futures
import hashlib
import importlib.util
import json
import os
import re
import subprocess
import sys
import unicodedata
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ENDPOINT = "https://api.typesafe.ai/v1/systemone"
MODEL = "jev-latest"
MIN_CONF = 0.65
MIN_MARGIN = 0.3
TIMEOUT = 30
MARKER = "<!-- jev-pii-scan -->"
BOT_LOGIN = "github-actions[bot]"
STRONG_NAME = "PII strong (check-no-pii)"
WEAK_NAME = "PII semantic (JEV)"
OVERFLOW_NAME = "PII unscanned overflow"
SNIPPET_MAX = 300
SNIPPET_PAD = 120

VERDICT_Q = {
    "verdict": {
        "type": "choice",
        "instructions": (
            "You judge one PII-scan candidate from a git repository. "
            "Answer real_pii when the candidate in context is a real "
            "person's financial identifier or quoted bank/alert excerpt "
            "(bank, account/card suffix, amount or reference together), "
            "contact data, government ID, named account, or home-network "
            "addressing. Answer false_positive when it is synthetic test "
            "fixture data, an example, a placeholder, a product name, a "
            "port, a count, or a timestamp. Answer uncertain when the "
            "evidence does not decide."
        ),
        "criteria": {
            "real_pii": "real person's data or quoted real financial excerpt",
            "false_positive": "synthetic fixture, example, placeholder, or product name",
            "uncertain": "not enough evidence",
        },
    }
}

# ---- strong matcher (reuse check-no-pii) ----------------------------------
_strong_hits = None
_synthetic = None
_allowlist_values = None


def _load(name, filename):
    spec = importlib.util.spec_from_file_location(name, os.path.join(ROOT, "scripts", filename))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_check_mod = None


def strong_matcher():
    global _strong_hits, _synthetic, _check_mod
    if _strong_hits is None:
        mod = _load("check_no_pii", "check-no-pii.py")
        _check_mod = mod
        allow = mod.load_allowlist()
        _synthetic = allow
        _strong_hits = mod.make_matcher(mod.pii_patterns.load_hashed(), None, allow)
    return _strong_hits


def synthetic_values():
    global _allowlist_values
    if _allowlist_values is None:
        vals = set()
        try:
            with open(os.path.join(ROOT, "scripts", "pii-scan-allowlist.json")) as fh:
                data = json.load(fh)
            vals = {e.get("value", "") for e in data.get("entries", [])}
        except Exception:
            pass
        _allowlist_values = vals
    strong_matcher()
    return _synthetic | _allowlist_values


# ---- weak candidate regexes ------------------------------------------------
ACCT_RE = re.compile(
    r"(?i)(?:ending(?:\s+in)?|suffix|a/c|account|card)\s*(?:number|no\.?|#)?\s*[:=#\"'`]?\s*\**\s*(?<![0-9])([0-9]{3,6})(?![0-9])")
AMOUNT = r"((?:SGD|S\$|\$)\s*[0-9][0-9,]*(?:\.[0-9]{2})?)"
BALANCE_RES = [
    re.compile(r"(?i)\b(?:balance|available|ledger)[^\n]{0,60}?" + AMOUNT),
    re.compile(r"(?i)\b(?:ending|suffix|account|card)\b[^\n]{0,60}?" + AMOUNT),
    re.compile(AMOUNT + r"[^\n]{0,40}?\b(?:ending|suffix|balance)\b"),
]
PHONE_RE = re.compile(r"\+65[ -]?[3689]\d{3}[ -]?\d{4}\b")
NRIC_RE = re.compile(r"\b[STFGM][0-9]{7}[A-Z]\b")
CARD_RE = re.compile(r"\b(?:\d{4}[ -]){3}\d{4}\b|\b\d{13,19}\b")
TAILNET_RE = re.compile(r"(?i)\b[a-z0-9][a-z0-9-]*(?:\.[a-z0-9-]+)*\.ts\.net\b")
CAPS_RE = re.compile(r"\b([A-Z]{2,}(?: [A-Z]{2,}){1,3})\b")
TOKEN_RE = re.compile(r"(?:[^\W\d_]|[̀-ͯ])+(?:['’\-](?:[^\W\d_]|[̀-ͯ])+)*\.?")  # combining marks U+0300-U+036F branch
TECH_WORDS = set(
    "API CLI CI CD HTTP HTTPS JSON YAML TOML HTML CSS SGD MYR USD DBS OCBC POSB UOB HSBC "
    "URL UUID LAN VPN DNS SSH TLS SSL AWS GCP LLM OCR PDF CSV XML TODO FIXME README LICENSE "
    "SECRET TOKEN PROD DEV SERVER CLIENT DATABASE CACHE QUEUE WORKER PRIMARY SECONDARY "
    "DEFAULT CUSTOM SYSTEM GLOBAL PUBLIC PRIVATE INTERNAL EXTERNAL ACTIVE PENDING FAILED "
    "SUCCESS ERROR WARNING DEBUG INFO NULL TRUE FALSE SELECT INSERT UPDATE DELETE FROM "
    "WHERE ORDER LIMIT JOIN CASE WHEN THEN ELSE EOF SQL IP UTF MVP".split())
# Lowercase patronymic/particle name tokens that may bridge two nameish
# tokens (bin/bte/van/de la ...; a/l, s/o slash-initial pairs handled in
# weak_spans). Bridges never start or end a run.
PARTICLES = {
    "bin", "bte", "binti", "binte", "ben", "ibn", "van", "von", "der", "den",
    "ten", "ter", "de", "del", "della", "dela", "delos", "delas", "di", "da",
    "la", "le", "al", "el", "los", "las", "dos", "das", "do", "zu", "zum",
    "zur", "am", "im", "auf", "y", "e", "bint", "und", "delle", "ap", "of",
    "du", "des", "af", "av", "vom", "ab", "aan", "bij", "bar", "degli", "dei",
    "bat", "née", "nee", "ferch", "merch", "map"}


def _luhn(text):
    digits = [int(c) for c in text if c.isdigit()]
    if not 13 <= len(digits) <= 19:
        return False
    total = 0
    for i, d in enumerate(reversed(digits)):
        if i % 2:
            d = d * 2 - 9 if d * 2 > 9 else d * 2
        total += d
    return total % 10 == 0


def weak_spans(line):
    out = []
    for m in ACCT_RE.finditer(line):
        out.append((m.start(1), m.end(1), "account-suffix"))
    for rx in BALANCE_RES:
        for m in rx.finditer(line):
            out.append((m.start(1), m.end(1), "balance-amount"))
    for m in PHONE_RE.finditer(line):
        out.append((m.start(), m.end(), "sg-phone"))
    for m in NRIC_RE.finditer(line):
        out.append((m.start(), m.end(), "nric-shape"))
    for m in CARD_RE.finditer(line):
        if _luhn(m.group()):
            out.append((m.start(), m.end(), "card-luhn"))
    for m in TAILNET_RE.finditer(line):
        out.append((m.start(), m.end(), "tailnet-host"))
    for m in CAPS_RE.finditer(line):
        if not any(w in TECH_WORDS for w in m.group(1).split()):
            out.append((m.start(1), m.end(1), "caps-name"))
    synth = synthetic_values()
    synth_toks = [[unicodedata.normalize("NFC", m.group()).rstrip(".").casefold()
                   for m in TOKEN_RE.finditer(v)] for v in synth]
    synth_toks = [t for t in synth_toks if t]
    # Person-name: runs of >=2 consecutive capital-initial tokens (any
    # whitespace, or a single comma, apart). Token scan (not a Title regex) so McDonald, O'Brien,
    # Smith-Jones and non-Latin-1 names stay one span; first/last token
    # need >=2 letters (middle initials allowed), all-caps runs belong to
    # caps-name. A maximal run may swallow an allowlisted value with an
    # adjacent Title word; emit only uncovered token sub-runs then.
    toks = [(m.start(), m.end(), unicodedata.normalize("NFC", m.group()))
            for m in TOKEN_RE.finditer(line)]

    def titleish(text):
        letters = text.rstrip(".")
        return letters[0].isupper() and not (len(letters) > 1 and letters.isupper())

    def nameish(text):
        # Titleish, or an all-caps token (mixed Title/caps names); pure
        # all-caps runs are diverted to caps-name below. Hyphenated
        # article surnames (al-Bakri, de-la-Cruz) count via first segment.
        letters = text.rstrip(".")
        if titleish(text) or (
                len(letters) >= 2 and letters.isupper()
                and letters not in TECH_WORDS):
            return True
        parts = re.split(r"[-'’]", letters)
        first = parts[0].casefold() if parts else ""
        return len(parts) > 1 and (first in PARTICLES or first in {"d", "l", "o"}) and all(
            p and (p[:1].isupper() or p[:1].islower()
                   or p.casefold() in PARTICLES)
            for p in parts[1:])

    def joinable(a, b):
        gap = line[a[1]:b[0]]
        return gap.strip() == "-" or (
            bool(gap) and gap.count(",") <= 1 and gap.count("/") <= 1 and all(
                ch.isspace() or ch in ',_/()[]{}"*`\'‘’“”' for ch in gap))

    def bridge_cand(k):
        txt = toks[k][2].rstrip(".").casefold()
        if txt in PARTICLES:
            return True
        if len(txt) != 1:
            return False
        for nb in (k - 1, k + 1):
            if not (0 <= nb < len(toks)):
                continue
            if len(toks[nb][2].rstrip(".")) != 1:
                continue
            gap = (line[toks[nb][1]:toks[k][0]] if nb < k
                   else line[toks[k][1]:toks[nb][0]])
            if gap.strip() == "/":
                return True
        return False

    # Bridge tokens (particles, slash-initial pairs) count only when the
    # nearest non-bridge tokens on both sides are nameish. Computed per
    # maximal candidate run so long particle chains stay linear.
    cand = [bridge_cand(k) for k in range(len(toks))]
    bridges = set()
    k = 0
    while k < len(toks):
        if not cand[k]:
            k += 1
            continue
        a = k
        while k < len(toks) and cand[k]:
            k += 1
        if (a > 0 and k < len(toks) and nameish(toks[a - 1][2])
                and nameish(toks[k][2])):
            bridges.update(range(a, k))

    i = 0
    while i < len(toks):
        if not nameish(toks[i][2]):
            i += 1
            continue
        j = i
        while j + 1 < len(toks):
            if (toks[j][2].endswith(".") and len(toks[j][2].rstrip(".")) >= 2
                    and toks[j][2].rstrip(".").casefold() not in {"st", "ste"}):
                break
            gap_ok = joinable(toks[j], toks[j + 1]) or (
                j in bridges and j + 1 in bridges
                and line[toks[j][1]:toks[j + 1][0]].strip() == "/") or (
                toks[j][2].endswith(".") and len(toks[j][2].rstrip(".")) == 1
                and toks[j + 1][0] == toks[j][1])
            if not gap_ok:
                break
            if not (nameish(toks[j + 1][2]) or j + 1 in bridges):
                break
            j += 1
        run = toks[i:j + 1]
        start_idx = i
        i = j + 1
        # Leading initials stay (initial+surname names, spaced or adjacent
        # dotted); only a run starting mid-acronym has its initial trimmed
        # by the guard below. Trailing initials trim unless after a comma.
        lead = 0
        while lead < len(run) and len(run[lead][2].rstrip(".")) < 2:
            lead += 1
        if (lead == 1 and start_idx > 0
              and len(toks[start_idx - 1][2].rstrip(".")) < 2
              and toks[start_idx - 1][1] == run[0][0]):
            # Second half of an adjacent acronym fragment (U.S. Bank):
            # the run started mid-acronym, so its initial is not a name.
            run = run[1:]
        while len(run) >= 2 and len(run[-1][2].rstrip(".")) < 2:
            # Surname-first trailing initials after a comma (Smith, J. R.)
            # are given names, not edge initials; keep them.
            if ("," in line[run[-2][1]:run[-1][0]]
                    and any(len(t[2].rstrip(".")) >= 2 for t in run[:-1])):
                break
            run = run[:-1]
        if len(run) < 2:
            continue
        if sum(1 for t in run if nameish(t[2])) < 2:
            continue
        if all(t[2].rstrip(".").isupper() for t in run) and sum(
                1 for t in run if len(t[2].rstrip(".")) >= 2) >= 2:
            continue
        words = [t[2].rstrip(".").casefold() for t in run]
        covered = [False] * len(words)
        for vt in synth_toks:
            for k in range(len(words) - len(vt) + 1):
                if words[k:k + len(vt)] == vt:
                    for x in range(k, k + len(vt)):
                        covered[x] = True
        run_start = None
        for k in range(len(words) + 1):
            if k < len(words) and not covered[k]:
                if run_start is None:
                    run_start = k
            elif run_start is not None:
                a, b = run_start, k
                while b - a >= 2 and (
                        run[a][2][0].islower()
                        and run[a][2].rstrip(".").casefold() in PARTICLES):
                    a += 1
                while (b - a >= 2 and a > 0 and len(words[a]) < 2
                       and len(words[a - 1]) < 2
                       and run[a - 1][1] == run[a][0]):
                    a += 1
                while b - a >= 2 and (
                        run[b - 1][2][0].islower()
                        and run[b - 1][2].rstrip(".").casefold() in PARTICLES):
                    b -= 1
                while (b - a >= 2 and len(words[b - 1]) < 2
                       and ("," not in line[run[b - 2][1]:run[b - 1][0]]
                            or not any(len(words[x]) >= 2
                                       for x in range(a, b - 1)))):
                    b -= 1
                if b - a >= 2:
                    out.append((run[a][0], run[b - 1][1], "person-name"))
                run_start = None
    seen, uniq = set(), []
    persons = [s for s in out if s[2] == "person-name"]
    for span in out:
        text = line[span[0]:span[1]]
        if text in synth or span in seen:
            continue
        # A mixed Title/caps person span supersedes its caps-name sub-span.
        if span[2] == "caps-name" and any(_overlaps(span, p) for p in persons):
            continue
        seen.add(span)
        uniq.append(span)
    return uniq


def _overlaps(a, b):
    return a[0] < b[1] and b[0] < a[1]


# A git identity trailer names a co-author or signer, the same identity the
# public author field shows; it is not a leak, so its names are not sent to
# JEV. Strong spans on it are still reported. Same pattern as pii-scan-names.py.
TRAILER_RE = re.compile(r"(?i)(?:co-authored-by|signed-off-by):\s")
# A string literal, single- or double-quoted, on one line. Adjacent literals
# joined by "+" or by whitespace alone (Python's implicit concatenation) are
# read as one string, so a value split in two ("Ada " + "Vole") is still seen.
LITERAL_RE = re.compile(r"""(["'])((?:\\.|(?!\1)[^\\\n])*)\1""")
CONCAT_GAP_RE = re.compile(r"\s*\+?\s*")


def join_concatenated_literals(line):
    """Return (joined_line, seams) with adjacent literals merged, else None.

    seams are the indexes in joined_line where a later literal's text starts;
    a span that crosses one exists only because the halves were joined.
    """
    if line.count('"') + line.count("'") < 4:
        return None
    parts, seams, pos = [], [], 0
    matches = list(LITERAL_RE.finditer(line))
    i = 0
    while i < len(matches):
        j = i
        while (j + 1 < len(matches)
               and CONCAT_GAP_RE.fullmatch(line[matches[j].end():matches[j + 1].start()])):
            j += 1
        if j > i:
            first = matches[i]
            parts.append(line[pos:first.start()])
            out_len = sum(len(p) for p in parts)
            quote = first.group(1)
            joined = quote
            for k in range(i, j + 1):
                if k > i:
                    seams.append(out_len + len(joined))
                joined += matches[k].group(2)
            parts.append(joined + quote)
            pos = matches[j].end()
        i = j + 1
    if not seams:
        return None
    parts.append(line[pos:])
    return "".join(parts), seams


def _crosses(span, seams):
    return any(span[0] < seam < span[1] for seam in seams)


def _squash(text):
    """Compare spans across the original and joined line: quotes, plus signs
    and whitespace runs collapse to one space."""
    return re.sub(r"""[\s"'+]+""", " ", text).strip()


def candidates_for_line(line):
    """Return (strong_spans, weak_spans); STRONG precedence drops overlaps."""
    strong = [(s, e, label) for s, e, label in strong_matcher()(line)]
    weak = [w for w in weak_spans(line) if not any(_overlaps(w, s) for s in strong)]
    return strong, weak


# ---- snippet assembly (index-based; union redaction intervals) -------------
def _mask_digits(text):
    return re.sub(r"[0-9]+", lambda m: f"<{len(m.group())}d>", text)


AT_TOKEN_RE = re.compile(r"\S+@\S+")
CAPS_RUN_RE = re.compile(r"(?<![A-Z])[A-Z]{2,}[A-Z0-9]*")


def _mask_plain(text):
    """Diff-mode plain-segment masking: digits, @-tokens, lone caps runs."""
    text = _mask_digits(text)
    text = AT_TOKEN_RE.sub(lambda m: f"<at:{len(m.group())}>", text)

    def caps(m):
        return m.group() if m.group() in TECH_WORDS else f"<caps:{len(m.group())}>"

    return CAPS_RUN_RE.sub(caps, text)


def build_snippet(line, own, strong, weak_all, mode="raw"):
    s, e, own_type = own
    if e - s > SNIPPET_MAX:
        w_s, w_e = s, s + SNIPPET_MAX
    else:
        w_s, w_e = max(0, s - SNIPPET_PAD), min(len(line), e + SNIPPET_PAD)
        excess = (w_e - w_s) - SNIPPET_MAX
        if excess > 0:  # trim context, candidate first
            cut = min(excess, s - w_s)
            w_s += cut
            excess -= cut
            w_e -= excess
    # redaction intervals: union of STRONG + all WEAK, clipped, merged
    raw_ivals = []
    for cs, ce, _label in strong:
        a, b = max(cs, w_s), min(ce, w_e)
        if a < b:
            raw_ivals.append([a, b, "«strong-redacted»", False])
    if mode == "diff":
        for cs, ce, typ in weak_all:
            a, b = max(cs, w_s), min(ce, w_e)
            if a >= b:
                continue
            is_own = (cs, ce) == (s, e)
            plen = (ce - cs) if is_own else (b - a)
            raw_ivals.append([a, b, f"<{typ}:{plen}>", is_own])
    raw_ivals.sort()
    merged = []
    for iv in raw_ivals:
        if merged and iv[0] < merged[-1][1]:
            m = merged[-1]
            m[1] = max(m[1], iv[1])
            if iv[2] == "«strong-redacted»":
                m[2] = "«strong-redacted»"
            elif iv[3] and m[2] != "«strong-redacted»":
                m[2] = iv[2]
        else:
            merged.append(list(iv))
    parts, cursor = [], w_s
    for a, b, repl, _own in merged:
        plain = line[cursor:a]
        parts.append(_mask_plain(plain) if mode == "diff" else plain)
        parts.append(repl)
        cursor = b
    tail = line[cursor:w_e]
    parts.append(_mask_plain(tail) if mode == "diff" else tail)
    return "".join(parts)


# ---- JEV client -------------------------------------------------------------
def jev_verdict(state, key):
    try:
        body = json.dumps({"model": MODEL, "state": state, "questions": VERDICT_Q}).encode()
        req = urllib.request.Request(ENDPOINT, data=body, headers={
            "Content-Type": "application/json", "Authorization": f"Bearer {key}"})
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            v = json.load(resp)["answers"]["verdict"]
        if not isinstance(v, dict):
            return None
        pmap = {k: float(x) for k, x in (v.get("probabilities") or {}).items()}
        conf = float(v.get("confidence") or 0)
    except Exception:
        return None
    choice = v.get("choice")
    if choice not in pmap:
        margin = -1.0
    else:
        margin = pmap[choice] - max((p for k, p in pmap.items() if k != choice), default=0.0)
    return {"choice": choice, "confidence": conf, "margin": margin}


def _confident(v, choice):
    return bool(v) and v["choice"] == choice and v["confidence"] >= MIN_CONF and v["margin"] >= MIN_MARGIN


def is_confident_real(v):
    return _confident(v, "real_pii")


def is_confident_false_positive(v):
    return _confident(v, "false_positive")


def max_weak_env():
    try:
        return int(os.environ.get("JEV_PII_MAX_CHUNKS", "200"))
    except ValueError:
        return 200


# ---- core scan ---------------------------------------------------------------
def _is_test_path(file) -> bool:
    if not file:
        return False
    parts = file.replace("\\", "/").split("/")
    return "tests" in parts[:-1] or parts[-1].startswith(("test_", "test-"))


def scan_items(items, mode="raw", key="", max_weak=None, join_literals=False):
    """items: (commit, file, lineno, line). Returns (records, overflow, counts).

    join_literals also scans each line with adjacent string literals joined
    (history mode only, so the pre-push and PR gates are unchanged).
    """
    if max_weak is None:
        max_weak = max_weak_env()
    records, weak_cands, counts = [], [], {}
    # Diff mode: files that must contain the literals by definition
    # (check-no-pii SELF_EXEMPT, incl. the allowlist registry quoting exact
    # false-positive values) declare values, they never introduce them, so
    # neither strong nor weak spans there block. The registry path is named
    # too: an older base check-no-pii may not list it yet.
    strong_matcher()
    exempt = {"scripts/pii-scan-allowlist.json",
              *getattr(_check_mod, "SELF_EXEMPT", ())}
    for commit, file, lineno, line, *_ in items:
        if mode == "diff" and file in exempt:
            continue
        # History commit-message lines have a commit and no file.
        trailer = commit is not None and file is None and bool(TRAILER_RE.match(line))
        texts = [(line, None)]
        # Test fixtures split literals on purpose so the fixture value never
        # sits whole in the tree (check-no-pii tip scan). Rejoining them in
        # test files only re-flags the fixture; prod-shaped files still join.
        joined = join_concatenated_literals(line) if join_literals and not _is_test_path(file) else None
        if joined is not None:
            texts.append(joined)
        seen = set()
        for text, seams in texts:
            strong, weak = candidates_for_line(text)
            if seams is not None:
                # Joined text: keep only what the join itself revealed and
                # the original line did not already yield.
                strong = [sp for sp in strong if _crosses(sp, seams) and _squash(text[sp[0]:sp[1]]) not in seen]
                weak = [sp for sp in weak if _crosses(sp, seams) and _squash(text[sp[0]:sp[1]]) not in seen]
            else:
                seen = {_squash(text[sp[0]:sp[1]]) for sp in strong + weak}
            for s, e, label in strong:
                records.append({"tier": "strong", "type": label, "span": text[s:e],
                                "commit": commit, "file": file, "line": lineno, "verdict": "strong"})
            if trailer:
                continue
            weak_all = weak_spans(text)
            for w in weak:
                # The allowlist file declares values; it never introduces them
                # (history mode excludes it by pathspec). Without this skip an
                # allowlist-only PR could not merge its own escape (#494).
                if w[2] == "person-name" and file == "scripts/pii-scan-allowlist.json":
                    continue
                weak_cands.append({"commit": commit, "file": file, "line": lineno, "text": text,
                                   "span": w, "strong": strong, "weak_all": weak_all})
    # History replay only (join_literals marks it): judge each distinct
    # (type, value) once, whatever the surrounding line. The same value in
    # a new context is judged on the first context seen; a real verdict is
    # propagated to every duplicate location below, so dedup cuts JEV calls
    # without dropping findings. Diff/github modes never dedup.
    dup_map = {}
    if join_literals:
        seen_values, unique_cands = {}, []
        for c in weak_cands:
            s0, e0, typ0 = c["span"]
            key0 = (typ0, c["text"][s0:e0])
            if key0 in seen_values:
                dup_map.setdefault(id(seen_values[key0]), []).append(c)
            else:
                seen_values[key0] = c
                unique_cands.append(c)
        weak_cands = unique_cands
    counts["strong"] = len(records)
    overflow = []
    if not key:
        counts["weak_no_key"] = len(weak_cands)
        return records, overflow, counts
    # Judge non-person-name candidates first: person-name is high-volume
    # (Title-case prose), and the shared cap must not starve the older,
    # sharper types. Overflow still counts (and blocks in diff mode).
    ordered = ([c for c in weak_cands if c["span"][2] != "person-name"]
               + [c for c in weak_cands if c["span"][2] == "person-name"])
    todo, extra = ordered[:max_weak], ordered[max_weak:]
    for c in extra:
        s, e, typ = c["span"]
        overflow.append({"tier": "overflow", "type": typ, "span": c["text"][s:e],
                         "commit": c["commit"], "file": c["file"], "line": c["line"],
                         "verdict": "overflow"})
    counts["jev_overflow"] = len(overflow)

    def judge(c):
        s, e, typ = c["span"]
        snippet = build_snippet(c["text"], c["span"], c["strong"], c["weak_all"], mode=mode)
        state = "\n".join([f"Detector: JevSemantic", f"Finding: {typ}",
                           f"Location: {c['file']}:{c['line']}", "Context:", snippet])
        return c, jev_verdict(state, key)

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
        for c, v in ex.map(judge, todo):
            # Inverted rule for person-name in diff mode (#494): blocks
            # unless JEV confidently confirms false_positive. A None
            # verdict (JEV error) fails open, like every other path.
            person_diff = c["span"][2] == "person-name" and mode == "diff"
            if person_diff and v is not None and is_confident_false_positive(v):
                counts["jev_false_positive"] = counts.get("jev_false_positive", 0) + 1
                continue
            if person_diff and v is None:
                counts["jev_not_real"] = counts.get("jev_not_real", 0) + 1
                continue
            if person_diff or is_confident_real(v):
                for loc in [c] + dup_map.get(id(c), []):
                    s, e, typ = loc["span"]
                    records.append({"tier": "weak", "type": typ, "span": loc["text"][s:e],
                                    "commit": loc["commit"], "file": loc["file"], "line": loc["line"],
                                    "verdict": "real_pii"})
                    counts["weak_real"] = counts.get("weak_real", 0) + 1
            elif v and v["choice"] == "false_positive":
                counts["jev_false_positive"] = counts.get("jev_false_positive", 0) + 1
            else:
                counts["jev_not_real"] = counts.get("jev_not_real", 0) + 1
    return records, overflow, counts


def _print_counts(tag, counts, file=None):
    parts = " ".join(f"{k}={v}" for k, v in sorted(counts.items()))
    print(f"jev-pii-scan {tag}: {parts}".rstrip(), file=file)


def _loc(r):
    return f"{r['file'] or '(commit message)'}:{r['line']}"


# ---- diff mode ----------------------------------------------------------------
DIFF_GIT_RE = re.compile(r'^diff --git (?:a/\S+|"a/(?:\\["\\]|[^"\\])*") (?:b/\S+|"b/(?:\\["\\]|[^"\\])*")$')


def _unquote_path(p):
    """Decode a git diff header path, quoted or not (core.quotepath)."""
    p = p.strip()
    if p.startswith('"'):
        inner = p[1:-1] if len(p) > 1 and p.endswith('"') else p[1:]
        try:
            p = codecs.escape_decode(inner.encode())[0].decode("utf-8", "replace")
        except Exception:
            pass
    return p[2:] if p.startswith("b/") else p


def _diff_items(text):
    items, path, lineno, in_hunk = [], None, 0, False
    for line in text.splitlines():
        if line.startswith("diff --git "):
            path, in_hunk = None, False
        elif line.startswith("+++ ") and not in_hunk:
            path = _unquote_path(line[4:])
        elif line.startswith("@@ "):
            m = re.search(r"\+(\d+)", line)
            lineno = int(m.group(1)) if m else 0
            in_hunk = True
        elif line.startswith("+") and path:
            items.append((None, path, lineno, line[1:]))
            lineno += 1
        elif in_hunk and not line.startswith(("-", "\\")):
            lineno += 1  # context line (incl. blank): exists in the new file
    return items


def scan_diff(diff_text, mode="report", enforce=True, key="", max_weak=None):
    records, overflow, counts = scan_items(_diff_items(diff_text), mode="diff", key=key, max_weak=max_weak)
    strong_any = any(r["tier"] == "strong" for r in records)
    weak_real = any(r["tier"] == "weak" for r in records)
    for r in records:
        print(f"  {r['tier']} {_loc(r)} {r['type'] if r['tier'] == 'weak' else 'strong'}")
    _print_counts("diff", counts)
    if mode != "block":
        return 0, records, counts
    blocked = strong_any or bool(overflow) or (enforce and weak_real)
    return (1 if blocked else 0), records, counts


# ---- history mode -------------------------------------------------------------
def _alert_record(detector, name, raw, commit, file, lineno):
    git = {"commit": commit, "line": lineno}
    if file:
        git["file"] = file
    return {"DetectorName": detector, "ExtraData": {"name": name}, "Raw": raw,
            "SourceMetadata": {"Data": {"Git": git}}}


def history_records(key="", full=False, cwd=None):
    cmd = ["git", "-c", "core.quotepath=off", "log", "--all", "-p", "-U0",
           "--format=%x00%H%n%B"]
    if not full:
        cmd.append("--since=2.days")
    strong_matcher()  # populates _check_mod for the SELF_EXEMPT pathspecs
    exempt = sorted(getattr(_check_mod, "SELF_EXEMPT", ()))
    cmd += ["--", ".", ":!*package-lock.json",
            ":!scripts/pii-scan-allowlist.json",
            *[f":!{p}" for p in exempt]]
    out = subprocess.run(cmd, cwd=cwd or ROOT, capture_output=True, text=True,
                         errors="replace", check=True).stdout
    items, commit, path, lineno, in_diff, in_hunk = [], None, None, 0, False, False
    for line in out.split("\n"):
        if line.startswith("\x00"):
            commit, path, in_diff, in_hunk = line[1:].strip(), None, False, False
        elif DIFF_GIT_RE.match(line):
            in_diff = True
            path, in_hunk = None, False
        elif not in_diff:
            if line.strip() and commit:
                items.append((commit, None, 0, line))
        elif line.startswith("+++ ") and not in_hunk:
            path = _unquote_path(line[4:])
        elif line.startswith("@@ "):
            in_hunk = True
            m = re.search(r"\+(\d+)", line)
            lineno = int(m.group(1)) if m else 0
        elif line.startswith("+") and path:
            items.append((commit, path, lineno, line[1:]))
            lineno += 1
        elif line.startswith(" ") or line == "":
            lineno += 1  # context line (history uses -U0; harmless there)
    records, overflow, counts = scan_items(items, mode="raw", key=key, join_literals=True)
    alert_recs = []
    for r in records:
        if r["tier"] == "strong":
            alert_recs.append(_alert_record("CheckNoPii", STRONG_NAME, r["span"], r["commit"], r["file"], r["line"]))
        else:
            alert_recs.append(_alert_record("JevSemantic", WEAK_NAME, r["span"], r["commit"], r["file"], r["line"]))
    overflow_recs = [_alert_record("JevSemanticOverflow", OVERFLOW_NAME, r["span"], r["commit"], r["file"], r["line"])
                     for r in overflow]
    return alert_recs, overflow_recs, counts


# ---- github mode ----------------------------------------------------------------
def _gh(args, payload=None):
    cmd = ["gh", "api"] + args
    inp = json.dumps(payload) if payload is not None else None
    if payload is not None:
        cmd += ["--input", "-"]
    p = subprocess.run(cmd, input=inp, capture_output=True, text=True, timeout=120)
    if p.returncode != 0:
        raise RuntimeError(f"gh api failed: {p.stderr[:200]}")
    return p.stdout


def _gh_paths(kind, oid, pr):
    repo = os.environ.get("GITHUB_REPOSITORY", "darrencjh8/friday")
    b = f"repos/{repo}"
    if kind in ("issue", "pr"):
        p = f"{b}/issues/{oid}"
        return p, p, f"{b}/issues/{oid}/comments", True
    if kind == "issue-comment":
        p = f"{b}/issues/comments/{oid}"
        return p, p, None, False  # comment target from issue_url
    if kind == "pr-review":
        return f"{b}/pulls/{pr}/reviews/{oid}", None, f"{b}/issues/{pr}/comments", False
    if kind == "pr-review-comment":
        p = f"{b}/pulls/comments/{oid}"
        return p, p, f"{b}/issues/{pr}/comments", False
    raise ValueError(f"unknown kind {kind}")


def redact_fields(title, body, spans_by_field):
    for span in spans_by_field.get("title", []):
        title = title.replace(span, "«redacted»")
    for span in spans_by_field.get("body", []):
        body = body.replace(span, "«redacted»")
    return title, body


def scan_text_fields(title, body, key=""):
    items = []
    for field, text in (("title", title), ("body", body or "")):
        for i, line in enumerate((text or "").splitlines(), 1):
            items.append((None, field, i, line))
    records, overflow, counts = scan_items(items, mode="raw", key=key)
    return records, overflow, counts


def run_github(kind, oid, pr=None, key="", enforce=False, token=False):
    get_path, patch_path, comment_path, has_title = _gh_paths(kind, oid, pr)
    obj = json.loads(_gh([get_path]) or "{}")
    title, body = obj.get("title", "") or "", obj.get("body") or ""
    records, overflow, counts = scan_text_fields(title, body, key=key)
    findings = [r for r in records if r["tier"] in ("strong", "weak")]
    _print_counts("github", counts)
    if not token:
        return {"action": "report-only" if findings else "none", "counts": counts}
    if comment_path is None:
        issue_no = (obj.get("issue_url") or "").rsplit("/", 1)[-1]
        repo = os.environ.get("GITHUB_REPOSITORY", "darrencjh8/friday")
        comment_path = f"repos/{repo}/issues/{issue_no}/comments"
    if enforce and patch_path and findings:
        spans = {"title": [], "body": []}
        for r in findings:
            spans[r["file"]].append(r["span"])
        new_title, new_body = redact_fields(title, body, spans)
        if (new_title, new_body) != (title, body):
            obj2 = json.loads(_gh([get_path]) or "{}")
            if (obj2.get("title", "") or "") == title and (obj2.get("body") or "") == body:
                payload = {"title": new_title, "body": new_body} if has_title else {"body": new_body}
                _gh(["-X", "PATCH", patch_path], payload)
                return {"action": "patch", "counts": counts}
    existing, page = [], 1
    while page <= 20:  # ponytail: 2000-comment ceiling; raise if threads grow
        batch = json.loads(_gh([f"{comment_path}?per_page=100&page={page}"]) or "[]")
        existing.extend(batch)
        if len(batch) < 100:
            break
        page += 1
    bot_markers = [c for c in existing if isinstance(c, dict)
                   and ((c.get("user") or {}).get("login") == BOT_LOGIN)
                   and MARKER in (c.get("body") or "")]
    if not findings and not overflow:
        repo = os.environ.get("GITHUB_REPOSITORY", "darrencjh8/friday")
        for c in bot_markers:
            try:
                _gh(["-X", "DELETE", f"repos/{repo}/issues/comments/{c.get('id')}"])
            except Exception:
                pass
        return {"action": "none", "counts": counts}
    sig = sorted((r["tier"], r["type"] if r["tier"] == "weak" else "strong", r["file"]) for r in findings)
    fp = hashlib.sha256(json.dumps(sig).encode()).hexdigest()[:12]
    if any(f"fp={fp}" in (c.get("body") or "") for c in bot_markers):
        return {"action": "none", "counts": counts}
    lines = [f"{MARKER} fp={fp}", "Possible PII detected by jev-pii-scan; please redact:"]
    for r in findings:
        lines.append(f"- {r['type'] if r['tier'] == 'weak' else 'strong'} in {r['file']} line {r['line']}")
    if overflow:
        lines.append(f"- {len(overflow)} candidate(s) unscanned (cap reached)")
    _gh(["-X", "POST", comment_path], {"body": "\n".join(lines)})
    return {"action": "comment", "counts": counts}


# ---- main -----------------------------------------------------------------------
def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv:
        print("usage: jev-pii-scan.py history|diff|github ...", file=sys.stderr)
        return 2
    cmd, rest = argv[0], argv[1:]
    key = os.environ.get("JEV_API_KEY", "")
    enforce = os.environ.get("JEV_PII_ENFORCE") == "1"
    if cmd == "diff":
        mode = "report"
        if "--mode" in rest:
            i = rest.index("--mode")
            if i + 1 >= len(rest) or rest[i + 1] not in ("report", "block"):
                print("usage: jev-pii-scan.py diff [--mode report|block]", file=sys.stderr)
                return 2
            mode = rest[i + 1]
        code, _r, _c = scan_diff(sys.stdin.read(), mode=mode, enforce=enforce, key=key)
        return code
    if cmd == "history":
        full = os.environ.get("FULL_HISTORY") == "true"
        records, overflow, counts = history_records(key=key, full=full)
        for rec in records + overflow:
            print(json.dumps(rec))
        _print_counts("history", counts, file=sys.stderr)  # stdout is pure JSONL for pii-scan-alert
        return 0
    if cmd == "github":
        opts = dict(zip(rest[0::2], rest[1::2])) if rest and rest[0].startswith("--") else {}
        kind = opts.get("--kind", "")
        oid = opts.get("--id", "")
        pr = opts.get("--pr") or None
        token = bool(os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN"))
        run_github(kind=kind, oid=oid, pr=pr, key=key, enforce=enforce, token=token)
        return 0
    print(f"unknown subcommand {cmd}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
