"""Least-privilege workflow tools for the log issue triage cron."""

from __future__ import annotations

import datetime as dt
import hashlib
import io
import json
import math
import os
import re
import sqlite3
import subprocess
import tarfile
import tempfile
import threading
import uuid
from pathlib import Path

# The main repo can move; TRIAGE_MAIN_REPO retargets every in-repo component.
_MAIN_REPO = os.environ.get("TRIAGE_MAIN_REPO") or "darrencjh8/friday"
_COMPONENT_REPOS = {
    "hermes": _MAIN_REPO,
    "expense-tracker": _MAIN_REPO,
    "portfolio-tracker": _MAIN_REPO,
    "codex-router": "darrencjh8/codex-router",
    "actual-api": _MAIN_REPO,
}
_COMPONENTS = tuple(_COMPONENT_REPOS)
# Hermes only raises issues. They go to the private board repo for Muse to pick
# up (friday-persona#4); code is still fetched from _COMPONENT_REPOS.
_ISSUE_REPO = os.environ.get("TRIAGE_ISSUE_REPO") or "darrencjh8/friday-os"
_ISSUE_LABELS = ["--label", "agent:muse", "--label", "status:ready"]
_SNAPSHOT_ROOT = Path("/opt/data/log-issue-triage/snapshots")
_STATE_ROOT = Path("/opt/data/log-issue-triage/state")
_COLLECTION_DIR = "collections"
_PROOF_DIR = "proofs"
_CRON_ROOT = Path("/opt/data/cron")
_CRON_FINDINGS: dict[str, dict] = {}
_CRON_STALE_TICKER_SECONDS = 300
_CRON_RUNNING_STALE_SECONDS = 7200
_CRON_ONE_TIME_WINDOW = dt.timedelta(hours=48)  # the check runs daily
# Runtime terminal job statuses that mean "ran fine": `ok` (delivered or local)
# and `delivery_queued` (agent success handed to the seed's managed delivery).
_CRON_SUCCESS_STATUSES = ("ok", "delivery_queued")
_COLLECTOR = "/opt/data/scripts/log-issue-triage-snapshot.sh"
_SHA_RE = re.compile(r"^[0-9a-f]{40}$")
_IMAGE_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
_TEST_COMMAND_RE = re.compile(
    r"^python(?:3)? -m unittest -v [A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)+(?::[A-Za-z_][A-Za-z0-9_.]*)?$"
)
_FAILURE_SUMMARY_RE = re.compile(r"(?m)^FAILED \((?:failures|errors)=[1-9][0-9]*(?:, (?:failures|errors)=[1-9][0-9]*)?\)$")
_TEST_FAILURE_RE = re.compile(r"(?m)^(?:FAIL|ERROR): [A-Za-z_][A-Za-z0-9_]* \([A-Za-z_][A-Za-z0-9_.]*\)$")
_TEST_RUN_RE = re.compile(r"(?m)^Ran [1-9][0-9]* tests? in [0-9.]+s$")
_SECRET_RE = re.compile(
    r"(?i)(?:authorization\s*:\s*(?:basic|bearer)\s+\S+|"
    r"(?:cloud[_-]?secret[_-]?access[_-]?key|password|passwd|pin|otp|secret(?:[_-]?access[_-]?key)?|client[_-]?secret|private[_-]?key|token|api[_-]?key|authorization|cookie|session)\s*[:=]\s*[^\s,;}]+|"
    r"[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}|"
    r"(?i:\b(?:account|acct|account[_ -]?id|acct[_ -]?id|customer|customer[_ -]?id|member|member[_ -]?id|reference|ref)\s*(?:number|no\.?|id)?(?![A-Za-z])\s*(?:is\s*)?(?=(?:[:=#-]\s*)?[A-Z0-9_-]*\d|[:=#]\s*[A-Z0-9])(?:[:=#-]\s*)?[A-Z0-9][A-Z0-9_-]{0,31}\b)|"
    r"(?<![A-Za-z0-9])(?!\d{4}[\s./-]\d{1,2}[\s./-]\d{1,2}(?:T|\b))(?:\+\d{1,3}[\s./-]?)?(?:\(\d{2,4}\)[\s./-]?)?(?:\d{3,4}(?:[\s./-]\d{2,4}){1,3}|\d{7,12})(?![A-Za-z0-9])|(?<![A-Za-z0-9])\d{10,15}(?![A-Za-z0-9])|\b(?:\d[ -]?){13,19}\b|"
    r"gh[pousr]_[A-Za-z0-9_]{20,}|xox[baprs]-[A-Za-z0-9-]{10,}|"
    r"\b\d{6,12}:[A-Za-z0-9_-]{30,}|https://hooks\.slack\.com/services/[A-Za-z0-9/_-]+|"
    r"\bntn_[A-Za-z0-9]+|"
    r"AIza[A-Za-z0-9_-]{20,}|sk-[A-Za-z0-9_-]{20,}|"
    r"eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}|"
    r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |PGP |ENCRYPTED )?PRIVATE KEY-----.*?"
    r"-----END (?:RSA |EC |DSA |OPENSSH |PGP |ENCRYPTED )?PRIVATE KEY-----)",
    re.DOTALL,
)
_SNAPSHOTS: dict[str, dict] = {}
_PROOFS: dict[str, dict] = {}
_SANDBOX_LOCK = threading.Lock()
_PUBLISH_LOCK = threading.Lock()
_MAX_PROOFS = 64
_MAX_SNAPSHOTS = 64
_MAX_STATE_RECORDS = 64


def _test_public_summary(output):
    """Keep issue evidence to structural unittest lines, never assertion text."""
    lines = []
    for pattern in (_TEST_FAILURE_RE, _TEST_RUN_RE, _FAILURE_SUMMARY_RE):
        match = pattern.search(output)
        if match:
            lines.append(match.group(0))
    return "\n".join(lines)


def _run(args, *, timeout=120, input_text=None, input_bytes=None, cwd=None, stdout_limit=12000):
    """Run one fixed executable without a shell; never return credential-bearing errors."""
    if input_text is not None and input_bytes is not None:
        raise ValueError("only one input type may be provided")
    # A stale GH_TOKEN/GITHUB_TOKEN in the gateway env overrides the App login
    # github-auth.sh maintains and cannot see repos the App can (friday-persona#44);
    # a drifted GH_CONFIG_DIR would point gh at an empty config instead. Pin both,
    # as the dots release proxy does.
    env = None
    if args[:1] == ["gh"]:
        env = {k: v for k, v in os.environ.items() if k not in ("GH_TOKEN", "GITHUB_TOKEN")}
        env["GH_CONFIG_DIR"] = "/opt/data/home/.config/gh"
    try:
        result = subprocess.run(
            args,
            cwd=cwd,
            env=env,
            input=input_bytes if input_bytes is not None else input_text,
            text=input_bytes is None,
            capture_output=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"ok": False, "error": f"{args[0]} failed or timed out: {type(exc).__name__}"}
    stdout = result.stdout.decode("utf-8", errors="replace") if isinstance(result.stdout, bytes) else result.stdout
    stderr = result.stderr.decode("utf-8", errors="replace") if isinstance(result.stderr, bytes) else result.stderr
    return {
        "ok": result.returncode == 0,
        "returncode": result.returncode,
        "stdout": _SECRET_RE.sub("[REDACTED]", stdout[-stdout_limit:]),
        "stderr": _SECRET_RE.sub("[REDACTED]", stderr[-2000:]),
    }


def _component(args):
    component = str(args.get("component", ""))
    if component not in _COMPONENTS:
        raise ValueError("unsupported component")
    return component


def _now():
    return dt.datetime.now(dt.timezone.utc)


def _parse_time(value):
    if not value:
        return None
    try:
        parsed = dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.replace(tzinfo=dt.timezone.utc) if parsed.tzinfo is None else parsed.astimezone(dt.timezone.utc)


def _cron_finding(job_id, job_name, kind, detail, observed_at, **extra):
    safe_detail = _SECRET_RE.sub("[REDACTED]", str(detail))[-1000:]
    identity_detail = "ticker heartbeat is stale" if kind == "ticker_stale" else safe_detail
    key = "|".join((job_id, kind, identity_detail))
    finding_id = hashlib.sha256(key.encode("utf-8")).hexdigest()[:32]
    finding = {
        "finding_id": finding_id,
        "job_id": job_id,
        "job_name": job_name,
        "kind": kind,
        "detail": safe_detail,
        "observed_at": observed_at.isoformat(),
        **extra,
    }
    _CRON_FINDINGS[finding_id] = finding
    return finding


# Bounded board projections: markers/hashes only, never full comment bodies,
# so _run's stdout cap cannot wedge dedupe on a long-lived issue. Every
# projected field is bounded below (markers 320 chars, hashes 64 x 13 chars,
# legacy detail 600 chars; title/url are GitHub-bounded), so one issue
# projects to under ~10.5k chars even fully JSON-escaped and the whole
# 1000-issue search stays under this cap (review PR #674: many exact-title
# issues together exceeded the default 12k cap and broke dedupe).
_CRON_DEDUPE_STDOUT_LIMIT = 12_000_000


def _cron_issue_jq(title):
    # Exact-title select in jq (friday-os#543): same-search decoys never
    # reach the stdout cap, so the search can read past 10 results.
    # json.dumps output is a valid jq string literal.
    return (
        f'[.[] | select(.title == {json.dumps(title)}) | {{number, title, url, markers: ([([.body] + [.comments[].body])[]'
        r' | scan("(?m)^Scheduler health (?:episode|recovery|signature):.*$")]),'
        r' detail: (.body | [scan("(?s)- Detail: (.*)\n\nScheduler health finding ID:")]'
        r' | first // [""] | .[0][0:600])}'
        r' | {number, title, url,'
        r' episode_count: ([.markers[] | select(startswith("Scheduler health episode:"))] | length),'
        r' last_marker: ((.markers[-1] // "")[0:320]),'
        r' last_episode: (([.markers[] | select(startswith("Scheduler health episode:"))] | last // "")[0:320]),'
        r' hashes: ([.markers[] | select(startswith("Scheduler health signature:"))'
        r' | (try (ltrimstr("Scheduler health signature: ") | fromjson[]) catch empty)'
        r' | select(type == "string") | .[0:13]] | unique | .[0:64]),'
        r' detail: (if ([.markers[] | select(startswith("Scheduler health signature:"))] | length) > 0'
        r' then "" else .detail end)}]'
    )
_CRON_RECOVERY_JQ = (
    r'[.[] | {number, title, last_marker: (([([.body] + [.comments[].body])[]'
    r' | scan("(?m)^Scheduler health (?:episode|recovery):.*$")] | last // "")[0:320])}]'
)


# Clearly volatile by label only: per-request/run identifiers, timestamps,
# tokens and signatures. Everything else (query values, tenant/shard/
# customer ids, unlabelled hex) is material detail and stays verbatim, so
# the signature errs toward filing a new issue, never hiding a change.
_VOLATILE_LABEL = (
    r"(?:x[-_])?(?:request|trace|correlation|session|execution|span|parent)s?"
    r"(?:[-_]?(?:id|key))?|(?:run|job)s?[-_]?(?:id|key)"
    r"|ts|timestamp|token|access[-_]?token|signature|sig|nonce"
)
_ID_LABEL = (r"(?:x[-_])?(?:request|trace|correlation|session|execution|span|parent|run|job)s?"
             r"[-_]?(?:id|key)")
_VOLATILE_QUERY_KEY_RE = re.compile(
    rf"^(?:{_ID_LABEL}|ts|timestamp|token|access[-_]?token|signature|sig|nonce"
    r"|expires?|expiry|cb|cache[-_]?buster|rand(?:om)?|_|uuid|guid)$", re.IGNORECASE)


def _normalize_url(match):
    base, query, fragment = match.group(1), match.group(2), match.group(3) or ""
    if query:
        params = []
        for param in query.split("&"):
            key, sep, _value = param.partition("=")
            params.append(f"{key.lower()}=<volatile>" if sep and _VOLATILE_QUERY_KEY_RE.match(key) else param)
        # Stable sort by key only: reordering distinct keys dedupes, but
        # relative order of a repeated material key is preserved (an
        # endpoint choosing the first value targets a different tenant).
        query = "?" + "&".join(sorted(params, key=lambda param: param.partition("=")[0]))
    return base + (query or "") + fragment


def _normalize_detail_line(line):
    # Case is material detail (endpoint path, case-sensitive identifier):
    # never lowercase the line (friday-os#518). Only volatile labels and
    # units match case-insensitively and normalize to lowercase below, so
    # label case alone still dedupes while material case files new.
    text = str(line).strip()
    # URL path, query keys/values and fragment are material detail; only
    # a clearly volatile query value (ts, request_id, token, ...) goes,
    # and ordering of distinct parameters does not matter (repeated-key
    # order does). A filesystem path is
    # material the same way. Stash each normalized URL and each path
    # behind a placeholder so the free-text volatile substitutions below
    # (attempt counts, dates, units, labels) never run inside them:
    # /API/Attempt123 must not collapse to /API/attempt#, and
    # /archive/2026-12-24/report.csv keeps its date (PR #666).
    protected = []
    sentinel = 0xE000
    while chr(sentinel) in text or chr(sentinel + 1) in text:
        sentinel += 2

    def _stash(value):
        protected.append(value)
        return f"{chr(sentinel)}{len(protected) - 1}{chr(sentinel + 1)}"

    text = re.sub(r"(https?://[^\s?#)\]]+)(?:\?([^\s#)\]]*))?(#[^\s)\]]*)?",
                  lambda match: _stash(_normalize_url(match)), text, flags=re.IGNORECASE)
    # Any slash/backslash token is path-like, and a bare filename token
    # (report-2026-12-24.csv) is a one-segment path: preserve both whole
    # rather than guessing which characters a path may contain.
    text = re.sub(r"[^\s]*[/\\][^\s]*|[\w.\-~+%@]*\.[A-Za-z][\w]*",
                  lambda match: _stash(match.group(0)), text)
    text = re.sub(r"\d{4}-\d{2}-\d{2}[tT ]\d{2}:\d{2}(:\d{2})?(\.\d+)?([zZ]|[+-]\d{2}:?\d{2})?", "<ts>", text)
    text = re.sub(r"\b\d{4}-\d{2}-\d{2}\b", "<date>", text)
    text = re.sub(r"\b\d{2}:\d{2}(:\d{2})?\b", "<time>", text)
    # A volatile-labelled identifier normalizes; an unlabelled or
    # tenant/shard/customer identifier stays verbatim. Explicit
    # assignment (request_id=..., token: ...) takes any value token; a
    # loose label (trace <hex>) takes only a hex/uuid-shaped value, and
    # an id/key label a digit-bearing one, so words after a label
    # ("session unavailable" vs "session terminated") stay material.
    # The label must be complete and delimited from its value: an
    # identifier merely starting with a label (JobIdentity123) is
    # material detail and stays verbatim (PR #666).
    text = re.sub(rf"\b({_ID_LABEL}|ts|timestamp|token|access[-_]?token|signature|sig|nonce)"
                  rf"([\s\"']*[:=][\s\"']*)[\w-]{{4,}}",
                  lambda m: f"{m.group(1).lower()}{m.group(2)}<id>", text, flags=re.IGNORECASE)
    text = re.sub(rf"\b({_VOLATILE_LABEL})([\s:=#\"'/_-]+)(?:[0-9a-fA-F]{{8}}-[0-9a-fA-F-]{{27,}}|(?=[0-9a-fA-F]*[a-fA-F])[0-9a-fA-F]{{16,}})\b",
                  lambda m: f"{m.group(1).lower()}{m.group(2)}<id>", text, flags=re.IGNORECASE)
    text = re.sub(rf"\b({_ID_LABEL})([\s:=#\"'/_-]+)(?=[\w-]*\d)[\w-]{{4,}}",
                  lambda m: f"{m.group(1).lower()}{m.group(2)}<id>", text, flags=re.IGNORECASE)
    # Volatile counts only; codes/identifiers (status: 401, shard 2) and
    # decimal/version numbers (API version 1.2) stay verbatim. A real
    # delimiter (space, colon or equals) is required between the count
    # word and the number: Attempt123 / Attempt-123 is a case-sensitive
    # identifier, not a count, and stays verbatim (PR #666). The number
    # must also be the complete token: attempt 123ABC is an alphanumeric
    # identifier, so a word/dot/hyphen right after the digits blocks the
    # match (and backtracking into a partial number, since the next
    # character is then still a digit or the dot).
    text = re.sub(r"\b(heartbeat is|age|delta|attempts?|retry|retries|counts?|totals?)([=:\s]+)-?\d+(?:\.\d+)?(?![\w.-])",
                  lambda m: f"{m.group(1).lower()}{m.group(2)}#", text, flags=re.IGNORECASE)
    text = re.sub(r"(?<!\w)(?:\d+(?:\.\d+)?|#)\s*(seconds?|minutes?|hours?|days?|ms|retries|attempts|times|bytes|mb|gb|%)\b",
                  lambda m: f"# {m.group(1).lower()}", text, flags=re.IGNORECASE)
    text = re.sub(r"\s+", " ", text).strip(" \t-*")
    for index, value in enumerate(protected):
        text = text.replace(f"{chr(sentinel)}{index}{chr(sentinel + 1)}", value)
    return text


def _detail_signature(detail):
    """Every normalized detail line (friday-os#507).

    Material detail can sit on any line, not just an error line or the
    one after it ("database shard 7" two lines down), so no line is
    dropped; volatile parts are stripped per line instead.
    """
    lines = [line for line in (_normalize_detail_line(raw) for raw in str(detail).splitlines()) if line]
    signature = sorted(set(lines))
    if len(signature) > 32:
        overflow = hashlib.sha256(json.dumps(signature).encode("utf-8")).hexdigest()[:12]
        signature = signature[:32] + [f"overflow:{overflow}"]
    return signature


def _signature_hashes(lines):
    # Letter prefix: an all-digit hash trips the secret filter's digit-run
    # branch and _run's stdout redaction.
    return ["s" + hashlib.sha256(line.encode("utf-8")).hexdigest()[:12] for line in lines]


def _comment_recoveries(candidates):
    """Comment one recovery per failure episode on open [cron] issues."""
    if not _PUBLISH_LOCK.acquire(blocking=False):
        return [], "busy"
    try:
        search = _run([
            "gh", "issue", "list", "--repo", _ISSUE_REPO, "--state", "open", "--limit", "50",
            "--search", '"[cron]" in:title', "--json", "number,title,body,comments",
            "--jq", _CRON_RECOVERY_JQ,
        ], timeout=45)
        if not search["ok"]:
            return [], "failed"
        try:
            issues = json.loads(search["stdout"])
        except ValueError:
            return [], "failed"
        recoveries, failed = [], False
        for issue in issues:
            title = str(issue.get("title", ""))
            if not title.startswith("[cron] ") or ": " not in title:
                continue
            job_name = title[len("[cron] "):].rsplit(": ", 1)[0]
            finished = candidates.get(job_name)
            last_marker = str(issue.get("last_marker", ""))
            if finished is None or last_marker.startswith("Scheduler health recovery:"):
                continue
            episode_stamp = last_marker.rsplit(" ", 1)[-1] if last_marker.startswith("Scheduler health episode:") else ""
            episode_date = episode_stamp[:10]
            episode_time = _parse_time(episode_stamp)
            if episode_time and finished <= episode_time:
                continue
            if not episode_time and episode_date and finished.date().isoformat() < episode_date:
                continue
            body = (
                f"Recovered: {job_name} succeeded, finished {finished.isoformat()}.\n\n"
                f"Scheduler health recovery: {job_name} {episode_date or finished.date().isoformat()}\n"
            )
            if _SECRET_RE.search(body.replace(job_name, "job")):
                failed = True
                continue
            with tempfile.NamedTemporaryFile("w", encoding="utf-8", prefix="triage-recovery-", delete=True) as body_file:
                body_file.write(body)
                body_file.flush()
                result = _run(["gh", "issue", "comment", str(issue["number"]), "--repo", _ISSUE_REPO,
                               "--body-file", body_file.name], timeout=60)
            if result["ok"]:
                recoveries.append({"number": issue["number"], "job_name": job_name})
            else:
                failed = True
        return recoveries, ("failed" if failed else None)
    finally:
        _PUBLISH_LOCK.release()


def _cron_health(args):
    del args
    now = _now()
    jobs_path = _CRON_ROOT / "jobs.json"
    try:
        payload = json.loads(jobs_path.read_text(encoding="utf-8"))
        jobs = payload["jobs"]
        if not isinstance(jobs, list):
            raise ValueError("jobs is not a list")
    except (OSError, ValueError, KeyError, TypeError):
        return {"status": "health_check_failed", "detail": "cron jobs file is missing or invalid"}

    findings = []
    successes = {}
    heartbeat_path = _CRON_ROOT / "ticker_heartbeat"
    try:
        # Hermes writes "<epoch> <pid>"; older stamps are a bare epoch.
        heartbeat_value = float(heartbeat_path.read_text(encoding="utf-8").split()[0])
        if not math.isfinite(heartbeat_value):
            raise ValueError("heartbeat is not finite")
        heartbeat_age = max(0.0, now.timestamp() - heartbeat_value)
    except (OSError, TypeError, ValueError, IndexError):
        heartbeat_age = None
    if heartbeat_age is None:
        findings.append(_cron_finding("scheduler", "cron-scheduler", "ticker_unavailable", "ticker heartbeat is missing or invalid", now))
    elif heartbeat_age > _CRON_STALE_TICKER_SECONDS:
        findings.append(_cron_finding("scheduler", "cron-scheduler", "ticker_stale", f"ticker heartbeat is {int(heartbeat_age)} seconds old", now))
    else:
        successes["cron-scheduler"] = now

    latest = {}
    oldest_claimed = None
    try:
        db_path = _CRON_ROOT / "executions.db"
        with sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=5) as db:
            rows = db.execute(
                "SELECT job_id,status,claimed_at,finished_at,error,delivery_outcome,scheduled_instant "
                "FROM executions ORDER BY rowid DESC"
            )
            for row in rows:
                latest.setdefault(row[0], row)
                claimed = _parse_time(row[2])
                if claimed and (oldest_claimed is None or claimed < oldest_claimed):
                    oldest_claimed = claimed
    except (OSError, sqlite3.Error):
        return {"status": "health_check_failed", "detail": "cron execution history is missing or unreadable"}

    for job in jobs:
        if not isinstance(job, dict):
            continue
        job_id = str(job.get("id", ""))
        job_name = str(job.get("name", job_id))
        row = latest.get(job_id)
        finished_once = False
        if not job.get("enabled", True):
            # Hermes disables a one-time job once it has run, so its failure is only
            # visible here. Only recent runs count: a one-time job never runs again,
            # so it can never recover.
            schedule = job.get("schedule")
            claimed = _parse_time(row[2]) if row else None
            finished_once = (
                isinstance(schedule, dict) and schedule.get("kind") == "once"
                and job.get("state") == "completed"
                and claimed is not None and now - claimed <= _CRON_ONE_TIME_WINDOW
            )
            if not finished_once:
                continue
        if row is None:
            next_run = _parse_time(job.get("next_run_at"))
            if next_run and next_run < now - dt.timedelta(seconds=_CRON_STALE_TICKER_SECONDS):
                findings.append(_cron_finding(job_id, job_name, "invocation_missing", "scheduled invocation has no execution record", now, schedule=job.get("schedule")))
            elif job.get("last_status") not in (None, *_CRON_SUCCESS_STATUSES):
                # The ledger keeps only the newest 1000 terminal rows across all jobs,
                # so a sparse job's row is pruned within days of its run. A last run
                # older than the oldest retained claim explains the absence; report
                # the metadata status like the row-present path below instead of
                # claiming a record that should exist is missing. jobs.json still
                # carries last_error after pruning, so surface it as the
                # execution_failed detail (same kind/detail as the row-present
                # path) rather than the generic metadata status; metadata_failed
                # stays for a job with no recorded error text (friday-os#674).
                last_run = _parse_time(job.get("last_run_at"))
                if last_run and oldest_claimed and last_run < oldest_claimed:
                    last_error = job.get("last_error")
                    if last_error:
                        findings.append(_cron_finding(job_id, job_name, "execution_failed", last_error, now, schedule=job.get("schedule")))
                    else:
                        findings.append(_cron_finding(job_id, job_name, "metadata_failed", f"job metadata reports status {job['last_status']}", now, schedule=job.get("schedule")))
                else:
                    findings.append(_cron_finding(job_id, job_name, "execution_failed", "job metadata reports a non-success status without a matching execution record", now, schedule=job.get("schedule")))
            continue
        status, claimed_at, finished_at, error, delivery, scheduled = row[1:]
        claimed = _parse_time(claimed_at)
        if status in ("claimed", "running") and not error:
            running_age = (now - claimed).total_seconds() if claimed else None
            if running_age is None or running_age > _CRON_RUNNING_STALE_SECONDS:
                findings.append(_cron_finding(job_id, job_name, "execution_stale", "execution remains active beyond the stale threshold", now, schedule=job.get("schedule"), execution_status=status))
        elif status != "completed" or error:
            findings.append(_cron_finding(job_id, job_name, "execution_failed", error or f"execution ended with status {status}", now, schedule=job.get("schedule"), execution_status=status))
        elif delivery in ("failed", "unverified"):
            findings.append(_cron_finding(job_id, job_name, "delivery_failed", f"delivery outcome was {delivery}", now, schedule=job.get("schedule"), execution_status=status))
        if finished_once:
            continue
        if status == "completed" and not error and delivery not in ("failed", "unverified"):
            finished = _parse_time(finished_at)
            if finished:
                successes[job_name] = finished
        scheduled_at = _parse_time(scheduled)
        claimed = _parse_time(claimed_at)
        next_run = _parse_time(job.get("next_run_at"))
        if next_run and next_run < now - dt.timedelta(seconds=_CRON_STALE_TICKER_SECONDS):
            findings.append(_cron_finding(job_id, job_name, "invocation_overdue", "next scheduled invocation is overdue", now, schedule=job.get("schedule")))
        # An active execution's last_status belongs to the previous run.
        if job.get("last_status") not in (None, *_CRON_SUCCESS_STATUSES) and not error and status not in ("claimed", "running"):
            findings.append(_cron_finding(job_id, job_name, "metadata_failed", f"job metadata reports status {job['last_status']}", now, schedule=job.get("schedule")))
        if scheduled_at and claimed and claimed - scheduled_at > dt.timedelta(seconds=_CRON_STALE_TICKER_SECONDS):
            findings.append(_cron_finding(job_id, job_name, "invocation_late", "execution started more than five minutes after its scheduled instant", now, schedule=job.get("schedule"), execution_status=status))

    # A job with any finding this run has not recovered, whatever its last
    # execution row says. Recovery comments are best-effort and never mask
    # findings (friday-os#507).
    failing = {finding["job_name"] for finding in findings}
    candidates = {name: finished for name, finished in successes.items() if name not in failing}
    recoveries, recovery_error = _comment_recoveries(candidates) if candidates else ([], None)
    return {
        "status": "degraded" if findings else "healthy",
        "checked_at": now.isoformat(),
        "job_count": sum(1 for job in jobs if isinstance(job, dict) and job.get("enabled", True)),
        "finding_count": len(findings),
        "findings": findings,
        "recoveries": recoveries,
        **({"recovery_check": recovery_error} if recovery_error else {}),
        **({"finding_id": findings[0]["finding_id"]} if len(findings) == 1 else {}),
    }


def _source_archive(checkout: Path, fixture: str | None) -> bytes | None:
    """Build a bounded, path-safe Git worktree archive plus an optional fixture."""
    def entries():
        for root, dirs, files in os.walk(checkout):
            dirs[:] = sorted(name for name in dirs if name != ".git")
            for name in sorted(dirs + files):
                yield Path(root) / name

    buf = io.BytesIO()
    total_bytes = 0
    count = 0
    for path in entries():
        count += 1
        if count > 20000:
            return None
        if path.is_file() and not path.is_symlink():
            total_bytes += path.stat().st_size
            if total_bytes > 20 * 1024 * 1024:
                return None
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.PAX_FORMAT) as archive:
        for path in entries():
            archive.add(path, arcname=path.relative_to(checkout).as_posix(), recursive=False)
        if fixture is not None:
            fixture_bytes = fixture.encode("utf-8")
            info = tarfile.TarInfo("fixture.txt")
            info.size = len(fixture_bytes)
            info.mode = 0o444
            archive.addfile(info, io.BytesIO(fixture_bytes))
    payload = buf.getvalue()
    return payload if len(payload) <= 32 * 1024 * 1024 else None


def _state_path(kind, record_id):
    if not re.fullmatch(r"[0-9a-f]{32}", record_id):
        return None
    return _STATE_ROOT / kind / f"{record_id}.json"


def _persist_record(kind, record_id, record):
    path = _state_path(kind, record_id)
    if path is None:
        raise ValueError("invalid state record id")
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, prefix=".pending-", delete=False) as handle:
        os.chmod(handle.name, 0o600)
        json.dump(record, handle, ensure_ascii=True, separators=(",", ":"))
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
        pending = handle.name
    os.replace(pending, path)
    records = sorted(
        path.parent.glob("*.json"),
        key=lambda candidate: (candidate.stat().st_mtime_ns, candidate.name),
    )
    for stale in records[:-_MAX_STATE_RECORDS]:
        try:
            stale.unlink()
        except OSError:
            pass


def _load_record(kind, record_id):
    path = _state_path(kind, str(record_id))
    if path is None:
        return None
    try:
        with path.open(encoding="utf-8") as handle:
            record = json.load(handle)
    except (OSError, ValueError):
        return None
    return record if isinstance(record, dict) else None


def _collect(args):
    component = _component(args)
    result = _run(["bash", _COLLECTOR, component], timeout=90)
    if not result["ok"]:
        return {"status": "collection_failed", "detail": result.get("stderr", "")}
    path = _SNAPSHOT_ROOT / f"{component}.json"
    try:
        snapshot = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"status": "collection_failed", "detail": "snapshot missing or invalid"}
    if snapshot.get("component") != component:
        return {"status": "collection_failed", "detail": "snapshot component mismatch"}
    collection_id = uuid.uuid4().hex
    if snapshot.get("collection_errors"):
        return {"status": "partial", "snapshot": snapshot}
    _SNAPSHOTS[collection_id] = snapshot
    _persist_record(_COLLECTION_DIR, collection_id, snapshot)
    if len(_SNAPSHOTS) > _MAX_SNAPSHOTS:
        _SNAPSHOTS.pop(next(iter(_SNAPSHOTS)))
    return {"status": "ok", "collection_id": collection_id, "snapshot": snapshot}


def _reproduce(args):
    component = _component(args)
    collection_id = str(args.get("collection_id", ""))
    snapshot = _SNAPSHOTS.get(collection_id) or _load_record(_COLLECTION_DIR, collection_id)
    if not snapshot or snapshot.get("component") != component:
        return {"status": "blocked", "detail": "use the matching clean collection_id for this component"}
    revision = str(args.get("revision", ""))
    command = str(args.get("command", ""))
    fixture = str(args.get("fixture", ""))
    if not _TEST_COMMAND_RE.fullmatch(command):
        return {"status": "blocked", "detail": "command must run one named Python unittest target; shell commands are not accepted"}
    if not _SHA_RE.fullmatch(revision):
        return {"status": "blocked", "detail": "revision must be a full 40-character commit SHA"}
    if not command or len(command) > 4000 or "\x00" in command:
        return {"status": "blocked", "detail": "command must be 1-4000 characters"}
    if _SECRET_RE.search(command) or _SECRET_RE.search(fixture):
        return {"status": "blocked", "detail": "command or fixture contains content matched by the sensitive-data filter"}
    if len(fixture) > 32000 or "\x00" in fixture:
        return {"status": "blocked", "detail": "fixture exceeds the 32 KiB limit"}
    images = snapshot.get("container_images") or []
    matching_image = next((
        entry for entry in images
        if entry.get("revision") == revision
        and _IMAGE_RE.fullmatch(str(entry.get("image_id", "")))
    ), None)
    if matching_image is None:
        return {"status": "blocked", "detail": "no captured image ID has the requested source revision"}
    image_id = matching_image["image_id"]

    record_id = uuid.uuid4().hex
    with tempfile.TemporaryDirectory(prefix="triage-source-") as tmp:
        checkout = Path(tmp) / "source"
        fetch = _run(["gh", "repo", "clone", _COMPONENT_REPOS[component], str(checkout), "--", "--depth=1", "--filter=blob:none"], timeout=120)
        if not fetch["ok"]:
            return {"status": "blocked", "detail": "could not clone the approved source repository"}
        fetch = _run(["git", "-C", str(checkout), "fetch", "--quiet", "--depth", "1", "origin", revision], timeout=120)
        if not fetch["ok"]:
            return {"status": "blocked", "detail": "could not fetch the pinned source revision"}
        fetch = _run(["git", "-C", str(checkout), "checkout", "--quiet", "--detach", "FETCH_HEAD"], timeout=30)
        if not fetch["ok"]:
            return {"status": "blocked", "detail": "could not check out the pinned source revision"}
        baseline_archive = _source_archive(checkout, None)
        incident_archive = _source_archive(checkout, fixture)
        if baseline_archive is None or incident_archive is None:
            return {"status": "blocked", "detail": "source archive exceeds file-count or size limits"}
        sandbox_script = (
            "ulimit -f 32768 || exit 125; "
            "tar -xf - -C /triage >/tmp/triage-output 2>&1 || { head -c 65536 /tmp/triage-output; exit 125; }; "
            "/bin/sh -c \"$1\" >>/tmp/triage-output 2>&1; "
            "status=$?; head -c 65536 /tmp/triage-output; exit \"$status\""
        )

        def run_sandbox(archive_bytes, suffix):
            sandbox_name = f"triage-{record_id}-{suffix}"
            docker_args = [
                "docker", "run", "--rm", "--name", sandbox_name, "-i", "--network=none", "--read-only",
                "--cap-drop=ALL", "--security-opt=no-new-privileges",
                "--pids-limit=64", "--memory=512m", "--cpus=1.0", "--user=65534:65534",
                "--tmpfs", "/triage:rw,nosuid,nodev,size=64m,mode=1777",
                "--tmpfs", "/tmp:rw,nosuid,nodev,size=64m,mode=1777",
                "--workdir", "/triage", "--entrypoint", "/bin/sh", image_id,
                "-c", sandbox_script, "triage-sandbox", command,
            ]
            result = _run(docker_args, timeout=180, input_bytes=archive_bytes)
            if result.get("returncode") is None:
                _run(["docker", "rm", "--force", sandbox_name], timeout=15)
            return result, docker_args

        if not _SANDBOX_LOCK.acquire(blocking=False):
            return {"status": "blocked", "detail": "another reproduction is already running"}
        try:
            baseline, _ = run_sandbox(baseline_archive, "baseline")
            incident, _ = run_sandbox(incident_archive, "incident")
        finally:
            _SANDBOX_LOCK.release()

        baseline_output = baseline.get("stdout", "")
        incident_output = incident.get("stdout", "")
        baseline_passed = (
            baseline.get("returncode") == 0
            and not baseline.get("stderr")
            and re.search(r"(?m)^Ran [1-9][0-9]* tests? in [0-9.]+s$", baseline_output)
            and re.search(r"(?m)^OK$", baseline_output)
        )
        incident_failed = (
            incident.get("returncode") == 1
            and not incident.get("stderr")
            and _FAILURE_SUMMARY_RE.search(incident_output)
            and re.search(r"(?m)^(?:FAIL|ERROR): [A-Za-z_][A-Za-z0-9_]* \([A-Za-z_][A-Za-z0-9_.]*\)$", incident_output)
            and re.search(r"(?m)^Ran [1-9][0-9]* tests? in [0-9.]+s$", incident_output)
        )
        proof = {
            "reproduction_id": record_id,
            "component": component,
            "collection_id": collection_id,
            "repository": _COMPONENT_REPOS[component],
            "revision": revision,
            "image_id": image_id,
            "command": command,
            "baseline_returncode": baseline.get("returncode"),
            "baseline_stdout": baseline_output,
            "baseline_stderr": baseline.get("stderr", ""),
            "returncode": incident.get("returncode"),
            "stdout": incident_output,
            "public_stdout": _test_public_summary(incident_output),
            "stderr": incident.get("stderr", ""),
            "fixture_sensitive": bool(baseline_passed and incident_failed),
            "completed": bool(baseline_passed and incident_failed),
        }
        try:
            _persist_record(_PROOF_DIR, record_id, proof)
        except (OSError, ValueError):
            return {"status": "evidence_persistence_failed", "detail": "reproduction evidence could not be durably stored"}
        _PROOFS[record_id] = proof
        if len(_PROOFS) > _MAX_PROOFS:
            _PROOFS.pop(next(iter(_PROOFS)))
        return {"status": "executed" if proof["completed"] else "execution_failed", **proof}


def _search_issues(args):
    component = _component(args)
    query = str(args.get("query", "")).strip()
    if not query or len(query) > 200:
        return {"status": "invalid_query"}
    repo = _ISSUE_REPO
    result = _run([
        "gh", "issue", "list", "--repo", repo, "--state", "all", "--limit", "100",
        "--search", query, "--json", "number,title,state,url",
    ], timeout=45)
    if not result["ok"]:
        return {"status": "search_failed", "detail": result["stderr"]}
    try:
        issues = json.loads(result["stdout"])
    except ValueError:
        return {"status": "search_failed", "detail": "invalid GitHub response"}
    return {"status": "ok", "repository": repo, "issues": issues}


def _publish(args):
    if not _PUBLISH_LOCK.acquire(blocking=False):
        return {"status": "publication_in_progress", "detail": "another issue publication is being reconciled"}
    try:
        return _publish_once(args)
    finally:
        _PUBLISH_LOCK.release()


def _publish_once(args):
    component = _component(args)
    reproduction_id = str(args.get("reproduction_id", ""))
    proof = _PROOFS.get(reproduction_id)
    if not proof or proof.get("component") != component or not proof.get("completed") or not proof.get("fixture_sensitive"):
        return {"status": "blocked", "detail": "a successful isolated reproduction is required"}
    title = str(args.get("title", "")).strip()
    body = str(args.get("body", "")).strip()
    if not title or len(title) > 180 or not body or len(body) > 12000:
        return {"status": "invalid_issue", "detail": "title/body is empty or exceeds size limits"}
    if _SECRET_RE.search(title) or _SECRET_RE.search(body):
        return {"status": "blocked", "detail": "issue title/body contains content matched by the sensitive-data filter"}
    repo = _ISSUE_REPO
    marker_search = _run([
        "gh", "issue", "list", "--repo", repo, "--state", "all", "--limit", "1000",
        "--search", f"{proof['reproduction_id']} in:body", "--json", "number,title,url",
    ], timeout=45)
    if not marker_search["ok"]:
        return {"status": "dedupe_check_failed", "detail": marker_search["stderr"]}
    try:
        prior_publication = json.loads(marker_search["stdout"])
    except ValueError:
        return {"status": "dedupe_check_failed", "detail": "invalid GitHub reproduction-marker response"}
    if prior_publication:
        return {"status": "duplicate", "issues": prior_publication, "detail": "matching reproduction ID already published"}
    existing = _run([
        "gh", "issue", "list", "--repo", repo, "--state", "all", "--limit", "1000",
        "--search", title, "--json", "number,title,url",
    ], timeout=45)
    if not existing["ok"]:
        return {"status": "dedupe_check_failed", "detail": existing["stderr"]}
    try:
        matches = json.loads(existing["stdout"])
    except ValueError:
        return {"status": "dedupe_check_failed", "detail": "invalid GitHub response"}
    if any(str(item.get("title", "")).casefold() == title.casefold() for item in matches):
        return {"status": "duplicate", "issues": matches}
    if f"`{proof['reproduction_id']}`" not in body:
        body += f"\n\nReproduction evidence ID: `{proof['reproduction_id']}` (revision `{proof['revision']}`, image `{proof['image_id']}`)."
    evidence = (
        f"\n\nReproducer command: `{proof['command']}`\n\n"
        "```text\n" + proof.get("public_stdout", "") + "\n```"
    )
    body += evidence + f"\n\nCode repository: `{_COMPONENT_REPOS[component]}`"
    if len(body) > 12000 or _SECRET_RE.search(body):
        return {"status": "blocked", "detail": "verified reproduction evidence exceeds limits or sensitive-data checks"}
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", prefix="triage-issue-", delete=True) as body_file:
        body_file.write(body)
        body_file.flush()
        result = _run(["gh", "issue", "create", "--repo", repo, "--title", title, "--body-file", body_file.name, *_ISSUE_LABELS], timeout=60)
    if not result["ok"]:
        return {"status": "publish_failed", "detail": result["stderr"]}
    url = result["stdout"].strip().splitlines()[-1] if result["stdout"].strip() else ""
    match = re.fullmatch(r"https://github\.com/[^/]+/[^/]+/issues/(\d+)", url)
    if not match or f"github.com/{repo}/issues/" not in url:
        return {"status": "published_unverified", "url": url}
    number = match.group(1)
    verify = _run(["gh", "issue", "view", number, "--repo", repo, "--json", "number,title,body,url"], timeout=45)
    if not verify["ok"]:
        return {"status": "published_unverified", "url": url}
    try:
        issue = json.loads(verify["stdout"])
    except ValueError:
        return {"status": "published_unverified", "url": url}
    if issue.get("title") != title or issue.get("body") != body or issue.get("url") != url:
        return {"status": "published_unverified", "url": url}
    return {"status": "verified", "repository": repo, "number": int(number), "url": url}


def _publish_cron_failure(args):
    if not _PUBLISH_LOCK.acquire(blocking=False):
        return {"status": "publication_in_progress", "detail": "another issue publication is being reconciled"}
    try:
        return _publish_cron_failure_once(args)
    finally:
        _PUBLISH_LOCK.release()


def _publish_cron_failure_once(args):
    finding_id = str(args.get("finding_id", ""))
    finding = _CRON_FINDINGS.get(finding_id)
    if not finding:
        return {"status": "blocked", "detail": "use a finding ID returned by the current cron health check"}
    repo = _ISSUE_REPO
    title = f"[cron] {finding['job_name']}: {finding['kind']}"
    observed_date = str(finding["observed_at"])[:10]
    signature_lines = _detail_signature(finding["detail"])
    signature_hashes = _signature_hashes(signature_lines)
    body = (
        "## Scheduler health finding\n\n"
        f"- Job: `{finding['job_name']}` (`{finding['job_id']}`)\n"
        f"- Failure: `{finding['kind']}`\n"
        f"- Observed: `{finding['observed_at']}`\n"
        f"- Schedule: `{json.dumps(finding.get('schedule'), sort_keys=True)}`\n"
        f"- Detail: {finding['detail']}\n\n"
        f"Scheduler health finding ID: `{finding_id}`\n"
        f"Scheduler health episode: {finding_id} {finding['observed_at']}\n"
        f"Scheduler health signature: {json.dumps(signature_hashes)}\n"
    )
    # Structured IDs are system-generated hex, not secrets; an all-digit job
    # ID would otherwise trip the digit-run branch. Mask standalone
    # occurrences in scan copies only — the published title/body stay
    # verbatim. An occurrence flanked by a digit-group separator, or
    # adjoining a digit across any run of whitespace/colon/digit-group
    # separators, is part of a longer number (e.g. a phone in schedule
    # text) and stays visible to the filter. job_name joins the mask set
    # only when digit-only: a keyword-named job must stay visible so
    # `token: <value>` in schedule
    # text still trips the filter.
    job_id = str(finding.get("job_id", ""))
    job_name = str(finding.get("job_name", ""))
    mask_ids = {job_id, finding_id}
    if job_name.isdigit():
        mask_ids.add(job_name)

    # Mask the structured IDs (system-generated hex, not secrets) inside
    # known generated template fragments only, and leave free-form
    # evidence (schedule display/detail text) verbatim: a fragmented
    # longer digit run joining digits to a coincidental ID there must stay
    # visible to the filter. The scan copies only feed the secret check;
    # the published title/body stay verbatim.
    #
    # ponytail: a fragment list replaces the old neighbour-scan heuristic
    # (~60 lines), which needed a new separator class every review round;
    # if a generated template line moves, add its new fragment here.
    _fragments = [
        f"[cron] {finding['job_name']}:",
        f"- Job: `{finding['job_name']}` (`{finding['job_id']}`)",
        f"Scheduler health finding ID: `{finding_id}`",
        f"Scheduler health episode: {finding_id} {finding['observed_at']}",
    ]

    def _masked(text):
        # Re-encode runs of JSON whitespace escapes in free-form schedule
        # display text as spaces (e.g. `"display": "call 345\t<id>"`),
        # then mask IDs inside the generated fragments above only.
        text = re.sub(r"(?:\\[tn])+",
                      lambda m: " " * sum(1 for c in m.group(0)[1::2] if c in "tn"),
                      text)
        for structured_id in sorted(mask_ids, key=len, reverse=True):
            if not structured_id:
                continue
            for fragment in _fragments:
                if structured_id in fragment:
                    text = text.replace(fragment, fragment.replace(structured_id, "structured-id"), 1)
        return text

    if _SECRET_RE.search(_masked(title)) or _SECRET_RE.search(_masked(body)):
        return {"status": "blocked", "detail": "scheduler evidence contains content matched by the sensitive-data filter"}
    # One open issue per job, failure kind and material detail (friday-os#507):
    # same detail comments on the open issue, unseen error detail files a new
    # issue naming the change, recurrence after a recovery comment files new.
    # The projection is marker-sized; see _cron_issue_jq.
    title_search = _run([
        "gh", "issue", "list", "--repo", repo, "--state", "open", "--limit", "1000",
        "--search", f'"{title}" in:title', "--json", "number,title,url,body,comments",
        "--jq", _cron_issue_jq(title),
    ], timeout=45, stdout_limit=_CRON_DEDUPE_STDOUT_LIMIT)
    if not title_search["ok"]:
        return {"status": "dedupe_check_failed", "detail": title_search.get("stderr", "")}
    try:
        # _run redacts gh stdout, so an all-digit job name comes back redacted.
        titles = (title, _SECRET_RE.sub("[REDACTED]", title))
        still_open = [issue for issue in json.loads(title_search["stdout"])
                      if isinstance(issue, dict) and issue.get("title") in titles]
    except ValueError:
        return {"status": "dedupe_check_failed", "detail": "invalid GitHub open-issue response"}

    def known_hashes(issue):
        hashes = set(issue.get("hashes") or [])
        if not hashes and issue.get("detail"):
            hashes = set(_signature_hashes(_detail_signature(issue["detail"])))
        return hashes

    new_hashes = set(signature_hashes)
    # An empty signature (punctuation-only detail) never subset-matches:
    # it files new rather than hiding in an old issue (friday-os#507).
    subset = [issue for issue in still_open if new_hashes and new_hashes <= known_hashes(issue)]
    active = [issue for issue in subset
              if not str(issue.get("last_marker", "")).startswith("Scheduler health recovery:")]
    recovered = [issue for issue in subset if issue not in active]
    if active and any(str(issue.get("last_episode", "")).rsplit(" ", 1)[-1][:10] == observed_date
                      for issue in active):
        return {"status": "duplicate",
                "issues": [{"number": i["number"], "title": i["title"], "url": i.get("url", "")} for i in active]}
    if active:
        oldest = min(active, key=lambda issue: issue["number"])
        run_count = int(oldest.get("episode_count") or 0) + 1
        final_body = (f"Still failing: observed {observed_date} (run {run_count}); "
                      f"failure detail unchanged.\n\n{body}")
        if _SECRET_RE.search(_masked(final_body)):
            return {"status": "blocked", "detail": "scheduler evidence contains content matched by the sensitive-data filter"}
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", prefix="triage-cron-", delete=True) as body_file:
            body_file.write(final_body)
            body_file.flush()
            result = _run(["gh", "issue", "comment", str(oldest["number"]), "--repo", repo,
                           "--body-file", body_file.name], timeout=60)
        if not result["ok"]:
            return {"status": "publish_failed", "detail": result.get("stderr", "")}
        return {"status": "duplicate",
                "issues": [{"number": oldest["number"], "title": oldest["title"], "url": oldest.get("url", "")}]}
    if still_open:
        oldest = min(still_open, key=lambda issue: issue["number"])
        seen = set().union(*(known_hashes(issue) for issue in still_open)) if still_open else set()
        # The synthetic overflow line is a hash, not evidence: render it as
        # fixed text, or all-digit hex trips the digit-run filter below
        # and blocks publishing (friday-os#543). Exact match only, so a
        # real detail line starting "overflow:" still shows verbatim.
        unseen = ["overflow detail changed" if re.fullmatch(r"overflow:[0-9a-f]{12}", line) else line
                  for line, hashed in zip(signature_lines, signature_hashes) if hashed not in seen]
        if recovered:
            header = f"Recurrence after recovery on open #{min(i['number'] for i in recovered)}."
        else:
            header = f"Materially different from open #{oldest['number']}: new error detail not seen there."
        if unseen:
            header += "\nNew detail: " + "; ".join(unseen)
        body = f"{header}\n\n{body}"
        if _SECRET_RE.search(_masked(body)):
            return {"status": "blocked", "detail": "scheduler evidence contains content matched by the sensitive-data filter"}
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", prefix="triage-cron-", delete=True) as body_file:
        body_file.write(body)
        body_file.flush()
        result = _run(["gh", "issue", "create", "--repo", repo, "--title", title,
                       "--body-file", body_file.name, *_ISSUE_LABELS], timeout=60)
    if not result["ok"]:
        return {"status": "publish_failed", "detail": result.get("stderr", "")}
    url = result.get("stdout", "").strip().splitlines()[-1] if result.get("stdout", "").strip() else ""
    match = re.fullmatch(r"https://github\.com/[^/]+/[^/]+/issues/(\d+)", url)
    if not match or f"github.com/{repo}/issues/" not in url:
        return {"status": "published_unverified", "url": url}
    number = match.group(1)
    verify = _run(["gh", "issue", "view", number, "--repo", repo, "--json", "number,title,body,url"], timeout=45)
    if not verify["ok"]:
        return {"status": "published_unverified", "url": url}
    try:
        issue = json.loads(verify["stdout"])
    except (TypeError, ValueError):
        return {"status": "published_unverified", "url": url}
    # _run redacts matched runs in gh stdout, so an all-digit ID read back
    # from GitHub arrives as [REDACTED]; accept the redacted form of body too.
    redacted_body = _SECRET_RE.sub("[REDACTED]", body)
    redacted_title = _SECRET_RE.sub("[REDACTED]", title)
    if issue.get("title") not in (title, redacted_title) or issue.get("body") not in (body, redacted_body) or issue.get("url") != url:
        return {"status": "published_unverified", "url": url}
    return {"status": "verified", "repository": repo, "number": int(number), "url": url}


_COLLECT_SCHEMA = {
    "name": "triage_collect_snapshot",
    "description": "Collect and return exactly one bounded, redacted log snapshot for an approved service.",
    "parameters": {"type": "object", "properties": {"component": {"type": "string", "enum": list(_COMPONENTS)}}, "required": ["component"], "additionalProperties": False},
}
_REPRO_SCHEMA = {
    "name": "triage_run_reproducer",
    "description": "Run a supplied reproduction at the captured image revision, with fixture.txt, in a disposable, networkless, read-only, resource-bounded container with no host mounts.",
    "parameters": {"type": "object", "properties": {"component": {"type": "string", "enum": list(_COMPONENTS)}, "collection_id": {"type": "string"}, "revision": {"type": "string"}, "command": {"type": "string"}, "fixture": {"type": "string"}}, "required": ["component", "collection_id", "revision", "command", "fixture"], "additionalProperties": False},
}
_SEARCH_SCHEMA = {
    "name": "triage_search_issues",
    "description": "Search all open and closed issues in the fixed repository for this component.",
    "parameters": {"type": "object", "properties": {"component": {"type": "string", "enum": list(_COMPONENTS)}, "query": {"type": "string"}}, "required": ["component", "query"], "additionalProperties": False},
}
_PUBLISH_SCHEMA = {
    "name": "triage_publish_finding",
    "description": "Create a deduplicated-confirmed-finding issue in the component's fixed repository after a successful isolated reproduction.",
    "parameters": {"type": "object", "properties": {"component": {"type": "string", "enum": list(_COMPONENTS)}, "reproduction_id": {"type": "string"}, "title": {"type": "string"}, "body": {"type": "string"}}, "required": ["component", "reproduction_id", "title", "body"], "additionalProperties": False},
}
_CRON_HEALTH_SCHEMA = {
    "name": "triage_check_cron_health",
    "description": "Read the live cron jobs, ticker heartbeat, and execution history; report missed, late, failed, or undelivered enabled jobs, and comment one recovery on open cron-failure issues whose job succeeded again.",
    "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
}
_PUBLISH_CRON_SCHEMA = {
    "name": "triage_publish_cron_failure",
    "description": "Publish one verified scheduler-health finding returned by the current cron health check, with stable deduplication and read-back verification.",
    "parameters": {"type": "object", "properties": {"finding_id": {"type": "string"}}, "required": ["finding_id"], "additionalProperties": False},
}


def _json_result(handler):
    """The gateway accepts only string tool results, so serialize the dict payloads."""
    def wrapped(args, **_dispatcher_context):
        # Hermes injects task_id/session_id into any handler taking **kwargs; the handlers take only args.
        result = handler(args)
        return result if isinstance(result, str) else json.dumps(result, sort_keys=True)
    return wrapped


def register(ctx):
    for name, schema, handler in (
        ("triage_collect_snapshot", _COLLECT_SCHEMA, _collect),
        ("triage_run_reproducer", _REPRO_SCHEMA, _reproduce),
        ("triage_search_issues", _SEARCH_SCHEMA, _search_issues),
        ("triage_publish_finding", _PUBLISH_SCHEMA, _publish),
        ("triage_check_cron_health", _CRON_HEALTH_SCHEMA, _cron_health),
        ("triage_publish_cron_failure", _PUBLISH_CRON_SCHEMA, _publish_cron_failure),
    ):
        ctx.register_tool(
            name=name,
            toolset="log_issue_triage",
            schema=schema,
            handler=_json_result(handler),
            description=schema["description"],
        )
