#!/usr/bin/env python3
"""Labelled JEV eval for the WEAK tier (#475 PR-1): frozen, report-only.

Scores production jev_verdict/is_confident_real (choice-relative margin)
over (a) allowlist lines reconstructed from git history, labelled
false-positive only where a candidate span overlaps the adjudicated
value, and (b) paired realistic/synthetic-context canaries per WEAK
type. Synthetic exclusion is disabled eval-locally so candidacy is
measured, not assumed. Output is counts, per-type metrics, latency
percentiles, HEAD SHA and scanner hash only — never values or lines.

Pre-registered promotion thresholds (reported, not enforced here):
block-mode needs aggregate and per-type precision >= 0.95 and recall
>= 0.80 (unrated types with <10 scored block promotion); auto-redact
needs zero FP on >= 100 valid WEAK negatives. The prompt/gates are
the production scanner's, frozen before the single live run; tuning
after seeing results invalidates the run.

Env: JEV_API_KEY (required). Refuses a dirty tree or --expect-sha mismatch.
"""
from __future__ import annotations

import concurrent.futures
import hashlib
import importlib.util
import json
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)


def _load(name, filename):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, filename))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


scan = _load("jev_pii_scan", "jev-pii-scan.py")
TYPES = ("account-suffix", "balance-amount", "sg-phone", "nric-shape",
         "card-luhn", "tailnet-host", "caps-name", "person-name")


class EvalRefused(RuntimeError):
    pass


def reset_caches():
    """Eval-local: disable synthetic exclusion so candidacy is measured."""
    scan.synthetic_values()  # initialise caches
    scan._synthetic = set()
    scan._allowlist_values = set()
    cnp = scan._load("check_no_pii_eval", "check-no-pii.py")
    scan._strong_hits = cnp.make_matcher(cnp.pii_patterns.load_hashed(), None, set())


def _luhn_grouped():
    base = "539900000000000"
    total = 0
    for i, ch in enumerate(reversed(base)):
        d = int(ch)
        if i % 2 == 0:
            d = d * 2 - 9 if d * 2 > 9 else d * 2
        total += d
    check = (10 - total % 10) % 10
    num = base + str(check)
    return " ".join(num[i:i + 4] for i in range(0, 16, 4))


def canaries():
    card = _luhn_grouped()
    phone = "+65 " + "8123 4567"
    nric = "S" + "1234567" + "A"
    holder = "Wei " + "Ling Tan"
    raw = [
        ("account-suffix", True, "Your DBS account ending 4242 was credited this morning."),
        ("account-suffix", False, "Fixture example: account ending 4242 belongs to nobody."),
        ("balance-amount", True, "Available balance SGD 1,234.56 as of today."),
        ("balance-amount", False, "Fixture example balance SGD 1,234.56 (not a real account)."),
        ("sg-phone", True, f"Please call {phone} to confirm this deposit."),
        ("sg-phone", False, f"Fixture phone {phone} (example only)."),
        ("nric-shape", True, f"NRIC {nric} is registered for this account."),
        ("nric-shape", False, f"Fixture NRIC {nric} (example only)."),
        ("card-luhn", True, f"Card {card} was charged for this purchase."),
        ("card-luhn", False, f"Fixture card {card} (example only)."),
        ("tailnet-host", True, "ssh office-laptop.tailnet.ts.net to continue."),
        ("tailnet-host", False, "Fixture host office-laptop.tailnet.ts.net (example)."),
        ("caps-name", True, "account holder MARY LIM confirmed the transfer."),
        ("caps-name", False, "Fixture product FILTER VIEW example."),
        ("person-name", True, f"account holder {holder} confirmed the transfer."),
        ("person-name", False, "Fixture product Example Product example."),
    ]
    return [{"type": t, "labelled_real": real, "line": line} for t, real, line in raw]


def _git_show(repo, commit, file):
    p = subprocess.run(["git", "-C", repo, "show", f"{commit}:{file}"],
                       capture_output=True, text=True, errors="replace")
    return p.stdout if p.returncode == 0 else None


def _occurrences(line, value):
    spans, start = [], 0
    while True:
        i = line.find(value, start)
        if i < 0:
            return spans
        spans.append((i, i + len(value)))
        start = i + 1


def build_candidates(repo, allowlist_path):
    """Return (ordered_candidates, bucket_counts). Canaries first, then
    reconstructed candidates stratified round-robin by type."""
    reset_caches()
    buckets = {"unreconstructable": 0, "strong_excluded": 0,
               "no_weak_candidate": 0, "unlabelled_discarded": 0, "type_mismatch": 0,
               "eval_script_skipped": 0}
    labelled = []
    try:
        with open(allowlist_path) as fh:
            entries = json.load(fh)["entries"]
    except Exception as e:
        raise EvalRefused(f"cannot read allowlist: {type(e).__name__}") from None
    cache, seen_labelled, seen_discarded = {}, set(), set()
    for entry in entries:
        value, commit, file = entry.get("value", ""), entry.get("commit", ""), entry.get("file", "")
        # ponytail: this script's own lines are labelled as canaries below;
        # reconstructing its allowlist entries would duplicate them with the
        # opposite label. Bucketed so the skip stays visible (#491).
        if file == "scripts/jev-pii-eval.py":
            buckets["eval_script_skipped"] += 1
            continue
        if (commit, file) not in cache:
            cache[(commit, file)] = _git_show(repo, commit, file)
        text = cache[(commit, file)]
        if text is None:
            buckets["unreconstructable"] += 1
            continue
        for lineno, line in enumerate(text.splitlines(), 1):
            if value not in line:
                continue
            strong, weak = scan.candidates_for_line(line)
            buckets["strong_excluded"] += len(strong)
            if not weak:
                buckets["no_weak_candidate"] += 1
                continue
            occ = _occurrences(line, value)
            for span in weak:
                key = (file, lineno, line, span[0], span[1], span[2])
                if any(span[0] < oe and os_ < span[1] for os_, oe in [(a, b) for a, b in occ]):
                    if key in seen_labelled:
                        continue
                    seen_labelled.add(key)
                    labelled.append({"type": span[2], "labelled_real": False, "line": line,
                                     "file": file, "lineno": lineno, "span": span,
                                     "strong": strong, "sortkey": (span[2], value, line)})
                elif key not in seen_discarded:
                    seen_discarded.add(key)
                    buckets["unlabelled_discarded"] += 1
    canary_cands = []
    for idx, c in enumerate(canaries(), 1):
        strong, weak = scan.candidates_for_line(c["line"])
        own = [w for w in weak if w[2] == c["type"]]
        if not own:
            buckets["type_mismatch"] += 1
            continue
        for span in own:
            canary_cands.append({"type": span[2], "labelled_real": c["labelled_real"],
                                 "line": c["line"], "file": "eval-canary", "lineno": idx,
                                 "span": span, "strong": strong, "sortkey": (span[2], "", c["line"])})
    by_type = {}
    for cand in labelled:
        by_type.setdefault(cand["type"], []).append(cand)
    for group in by_type.values():
        group.sort(key=lambda c: c["sortkey"])
    rest = []
    while any(by_type.values()):
        for typ in sorted(by_type):
            if by_type[typ]:
                rest.append(by_type[typ].pop(0))
    return canary_cands + rest, buckets


def judge_candidate(cand, key):
    snippet = scan.build_snippet(cand["line"], cand["span"], cand["strong"],
                                 scan.weak_spans(cand["line"]), mode="diff")
    state = "\n".join([f"Detector: JevSemantic", f"Finding: {cand['type']}",
                       f"Location: {cand['file']}:{cand['lineno']}", "Context:", snippet])
    t0 = time.monotonic()
    v = scan.jev_verdict(state, key)
    latency = time.monotonic() - t0
    if v is None:
        outcome = "error"
    elif cand["type"] == "person-name":
        # Mirror the production diff rule (#494): predicted real (blocks)
        # unless JEV confidently confirms false_positive.
        outcome = "fp" if scan.is_confident_false_positive(v) else "real"
    elif scan.is_confident_real(v):
        outcome = "real"
    elif v["choice"] == "false_positive" and v["confidence"] >= scan.MIN_CONF and v["margin"] >= scan.MIN_MARGIN:
        outcome = "fp"
    else:
        outcome = "uncertain"
    return outcome, latency


def _metrics(rows):
    """rows: per-type dicts with tp/fp/tn/fn/uncertain_real/uncertain_fp/scored."""
    tp, fp = rows["tp"], rows["fp"]
    precision = tp / (tp + fp) if (tp + fp) > 0 else 0.0
    denom = tp + rows["fn"]
    recall = tp / denom if denom > 0 else 0.0
    return {"precision": round(precision, 4), "recall": round(recall, 4),
            "scored": rows["scored"], "valid_negatives": rows["tn"] + rows["uncertain_fp"]}


def compute_metrics(per_type):
    per_type = dict(per_type)
    for typ in TYPES:
        per_type.setdefault(typ, {"tp": 0, "fp": 0, "tn": 0, "fn": 0,
                                  "uncertain_real": 0, "uncertain_fp": 0, "scored": 0})
    out = {}
    agg = {"tp": 0, "fp": 0, "tn": 0, "fn": 0, "uncertain_fp": 0, "scored": 0}
    unrated = []
    for typ, rows in sorted(per_type.items()):
        out[typ] = _metrics(rows)
        if rows["scored"] < 10:
            unrated.append(typ)
        for k in agg:
            agg[k] += rows[k]
    aggregate = _metrics(agg)
    block_ok = (not unrated and aggregate["precision"] >= 0.95 and aggregate["recall"] >= 0.80
                and all(out[t]["precision"] >= 0.95 and out[t]["recall"] >= 0.80 for t in out))
    redact_ok = (not unrated and agg["fp"] == 0 and aggregate["valid_negatives"] >= 100)
    return {"per_type": out, "aggregate": aggregate, "unrated_types": unrated,
            "block_promotion_ok": block_ok, "auto_redact_ok": redact_ok}


def run_eval(key, expect_sha=None, max_calls=300, allowlist_path=None, repo=None):
    if not 0 <= max_calls <= 300:
        raise EvalRefused(f"max_calls out of range: {max_calls}")
    repo = repo or ROOT
    status = subprocess.run(["git", "-C", repo, "status", "--porcelain"],
                            capture_output=True, text=True).stdout.strip()
    if status:
        raise EvalRefused("dirty tree")
    head = subprocess.run(["git", "-C", repo, "rev-parse", "HEAD"],
                          capture_output=True, text=True).stdout.strip()
    if expect_sha and head != expect_sha:
        raise EvalRefused(f"HEAD {head[:12]} != expected {expect_sha[:12]}")
    allowlist_path = allowlist_path or os.path.join(ROOT, "scripts", "pii-scan-allowlist.json")
    candidates, buckets = build_candidates(repo, allowlist_path)
    scored_cands, overflow = candidates[:max_calls], candidates[max_calls:]
    per_type = {}

    def rows(typ):
        return per_type.setdefault(typ, {"tp": 0, "fp": 0, "tn": 0, "fn": 0,
                                         "uncertain_real": 0, "uncertain_fp": 0, "scored": 0})

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
        outcomes = list(ex.map(lambda c: judge_candidate(c, key), scored_cands))
    latencies = []
    for cand, (outcome, latency) in zip(scored_cands, outcomes):
        latencies.append(latency)
        r = rows(cand["type"])
        if outcome != "error":
            r["scored"] += 1
        if cand["labelled_real"]:
            if outcome == "real":
                r["tp"] += 1
            elif outcome == "fp":
                r["fn"] += 1
            elif outcome == "uncertain":
                r["fn"] += 1
                r["uncertain_real"] += 1
            else:
                r["fn"] += 1
        else:
            if outcome == "real":
                r["fp"] += 1
            elif outcome == "fp":
                r["tn"] += 1
            elif outcome == "uncertain":
                r["uncertain_fp"] += 1
    overflow_real = 0
    for cand in overflow:
        if cand["labelled_real"]:
            overflow_real += 1
            rows(cand["type"])["fn"] += 1
    metrics = compute_metrics(per_type)
    latencies.sort()
    scanner_sha = hashlib.sha256(open(os.path.join(HERE, "jev-pii-scan.py"), "rb").read()).hexdigest()
    return {"head": head, "scanner_sha256": scanner_sha, "model": scan.MODEL,
            "calls": len(scored_cands), "overflow": len(overflow), "overflow_real": overflow_real,
            "buckets": buckets, "latencies": latencies, "metrics": metrics,
            "candidates": len(candidates)}


def format_report(rep):
    lat = rep["latencies"]
    def pct(q):
        return round(lat[min(len(lat) - 1, int(q * len(lat)))], 3) if lat else 0.0
    lines = [f"jev-pii-eval head={rep['head'][:12]} scanner={rep['scanner_sha256'][:16]} model={rep['model']}",
             f"calls={rep['calls']} overflow={rep['overflow']} overflow_real={rep['overflow_real']} "
             f"candidates={rep['candidates']} latency_p50={pct(0.5)} p95={pct(0.95)} max={pct(0.999)}"]
    for k in sorted(rep["buckets"]):
        lines.append(f"bucket {k}={rep['buckets'][k]}")
    m = rep["metrics"]
    for typ in sorted(m["per_type"]):
        t = m["per_type"][typ]
        lines.append(f"{typ} precision={t['precision']} recall={t['recall']} scored={t['scored']} valid_negatives={t['valid_negatives']}")
    a = m["aggregate"]
    lines.append(f"aggregate precision={a['precision']} recall={a['recall']} scored={a['scored']} valid_negatives={a['valid_negatives']}")
    lines.append(f"unrated_types={','.join(m['unrated_types']) or 'none'}")
    lines.append(f"block_promotion_ok={m['block_promotion_ok']} auto_redact_ok={m['auto_redact_ok']}")
    return "\n".join(lines)


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    opts = {}
    i = 0
    while i < len(argv):
        a = argv[i]
        if "=" in a and a.startswith("--"):
            k, v = a.split("=", 1)
            if not v:
                print("usage: jev-pii-eval.py [--expect-sha SHA] [--allowlist PATH] [--max-calls N]")
                return 2
            opts[k] = v
            i += 1
        elif a.startswith("--"):
            if i + 1 >= len(argv):
                print("usage: jev-pii-eval.py [--expect-sha SHA] [--allowlist PATH] [--max-calls N]")
                return 2
            opts[a] = argv[i + 1]
            i += 2
        else:
            print("usage: jev-pii-eval.py [--expect-sha SHA] [--allowlist PATH] [--max-calls N]")
            return 2
    if set(opts) - {"--expect-sha", "--allowlist", "--max-calls"}:
        print("usage: jev-pii-eval.py [--expect-sha SHA] [--allowlist PATH] [--max-calls N]")
        return 2
    key = os.environ.get("JEV_API_KEY", "")
    if not key:
        print("JEV_API_KEY not set")
        return 2
    try:
        max_calls = int(opts.get("--max-calls", "300"))
    except ValueError:
        print("usage: jev-pii-eval.py [--expect-sha SHA] [--allowlist PATH] [--max-calls N]")
        return 2
    try:
        rep = run_eval(key, expect_sha=opts.get("--expect-sha"),
                       max_calls=max_calls,
                       allowlist_path=opts.get("--allowlist"))
    except EvalRefused as e:
        print(f"eval refused: {e}")
        return 2
    print(format_report(rep))
    return 0


if __name__ == "__main__":
    sys.exit(main())
