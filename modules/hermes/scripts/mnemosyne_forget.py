#!/usr/bin/env python3
"""Forget stale Mnemosyne memories: candidates, guarded apply, retention prune.

Mnemosyne's sleep consolidation only compresses; nothing is ever dropped, so a
date the owner corrected keeps resurfacing in recall and sleep proposals. This
script is the forget half, run weekly before sleep:

  candidates          List rows that look stale and were not already judged
                      and write them to
                      $HERMES_HOME/tmp/mnemosyne-forget-candidates.json for the
                      forget cron agent to judge. Read-only.
  apply --plan FILE   Forget the rows a plan names, after re-checking every
                      entry in code. --dry-run reports without writing.
  prune               Hard-delete archive entries older than 30 days and audit
                      entries older than a year.

A plan is {"forget": [{"id": ..., "reason": ..., "evidence_id": ...}]}. Each
reason is verified against the database, so the agent cannot drop a durable
fact on its own judgment:

  superseded         evidence_id names a newer, short owner message ("[USER]
                     ...") that reads as a correction and shares a real part of
                     the row's words, not counting gateway or attachment text.
  expired            the row is a one-off (reminder, deadline) whose event_date
                     has passed, and nothing marks it as recurring.
  noise              the row is test noise such as a memory probe.
  rejected_proposal  a sleep model-refresh proposal the owner rejected.

One bad entry refuses the whole plan. A forgotten row is first appended, in
full, to $HERMES_HOME/mnemosyne/archive/forgotten.jsonl, then deleted from the
live database together with what was derived from it: vectors, embeddings,
annotations, gists, extracted facts, and an episodic summary of that row alone.
A summary that also covers rows being kept is never touched, only reported, so
one stale line cannot take unrelated facts with it. An audit line without the
content goes to $HERMES_HOME/logs/mnemosyne-forget-audit.jsonl.
"""

import argparse
import contextlib
import datetime
import fcntl
import glob
import hashlib
import json
import os
import re
import sqlite3
import sys

HOME = os.environ.get("HERMES_HOME", "/opt/data")
DATA_DIR = os.environ.get("MNEMOSYNE_DATA_DIR", os.path.join(HOME, "mnemosyne", "data"))
DB = os.path.join(DATA_DIR, "mnemosyne.db")
CANDIDATES = os.path.join(HOME, "tmp", "mnemosyne-forget-candidates.json")
ARCHIVE = os.path.join(HOME, "mnemosyne", "archive", "forgotten.jsonl")
AUDIT = os.path.join(HOME, "logs", "mnemosyne-forget-audit.jsonl")
# Candidates the agent was shown and kept, one key per row (with its evidence),
# recorded after a successful apply. They are not shown again until a new
# correction names them; a run that failed before applying records nothing.
REVIEWED = os.path.join(HOME, "cron", "mnemosyne-forget-reviewed.json")
# One weekly agent turn can judge about 40 candidates; mechanical hints
# (re-verified by check() at apply) drain before semantic superseded ones.
# ponytail: fixed 40 mirrors memory-approve-queue; raise only if the
# backlog persistently outlives a week.
CANDIDATE_LIMIT = 40
HINT_ORDER = {"rejected_proposal": 0, "noise": 1, "expired": 2, "superseded": 3}
ARCHIVE_DAYS = int(os.environ.get("MNEMOSYNE_FORGET_ARCHIVE_DAYS", "30"))
AUDIT_DAYS = int(os.environ.get("MNEMOSYNE_FORGET_AUDIT_DAYS", "365"))

REASONS = ("superseded", "expired", "noise", "rejected_proposal")
OWNER = "[USER]"
PROPOSAL_SOURCE = "sleep_model_refresh_proposal"
CORRECTION = re.compile(r"\b(shouldn'?t|should not|not the|actually|correction|wrong|instead|no longer|update all)\b", re.I)
# Text the gateway wraps around the owner's words. It is not what they said, and
# its fixed wording ("instead", "correction", chat ids) made unrelated messages
# look like corrections of each other.
BOILERPLATE = (
    re.compile(r"\[The user sent an? [^:\]]*:[^\]]*\]"),
    re.compile(r"-{3} Attached Context -{3}.*", re.S),
    re.compile(r"Gateway message origin \([^)]*\):\s*\{[^{}]*\}"),
    re.compile(r"User correction during the turn:\s*"),
)
# The assistant message the owner replied to: it names the subject, but a
# correction word inside it is the assistant's, not the owner's.
REPLY_QUOTE = re.compile(r'\[Replying to: "(?:[^"\\]|\\.)*"\]', re.S)
# A correction is a short message; a long one is a batch or a relayed brief that
# touches many subjects and would "correct" all of them.
CORRECTION_MAX_CHARS = 400
# Words a correction shares with the row, as a share of the shorter of the two.
OVERLAP = 0.3
# "due" alone is not a one-off: bills are due every month.
ONE_OFF = re.compile(r"\b(remind(er)?|deadline|one[- ]off|appointment)\b", re.I)
RECURRING = re.compile(r"\b(every|each|daily|nightly|monthly|weekly|yearly|annual(ly)?|recurring|always|usually"
                       r"|per (day|month|week|year)|(mon|tues|wednes|thurs|fri|satur|sun|week)days|weekends|mornings|evenings)\b"
                       r"|/month", re.I)
# Only a message that is itself a probe, not one that talks about probes.
NOISE = re.compile(r"^\s*(\[USER\]\s*)?(read-only )?memory probe\b", re.I)
STOP = frozenset("""the and for that this with from are was were has have had but not you your
    yes our its it's should shouldn actually wrong correction instead longer update all reflect
    user replying please can will just also about into than then them they what when which""".split())
# Tables that hold rows derived from a memory, keyed by the memory id.
DERIVED = (("annotations", "memory_id"), ("gists", "memory_id"), ("memory_embeddings", "memory_id"),
           ("memory_events", "memory_id"), ("memory_validations", "memory_id"), ("facts", "source_msg_id"),
           ("memoria_facts", "source_memory_id"), ("memoria_timelines", "source_memory_id"),
           ("memoria_instructions", "source_memory_id"), ("memoria_preferences", "source_memory_id"),
           ("memoria_kg", "source_memory_id"), ("memoria_persona", "source_memory_id"))
VECTORS = {"working_memory": "vec_working", "episodic_memory": "vec_episodes"}


def now():
    return datetime.datetime.now().astimezone()


def parse_time(value):
    try:
        parsed = datetime.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.astimezone()


def tokens(text):
    return {t for t in re.findall(r"[a-z0-9]+", text.lower()) if len(t) >= 3 and t not in STOP}


def sources(row):
    return [s for s in (row.get("summary_of") or "").split(",") if s]


def metadata(row):
    try:
        value = json.loads(row.get("metadata_json") or "{}")
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def clean(text):
    for pattern in BOILERPLATE:
        text = pattern.sub(" ", text)
    return text


def own_words(row):
    """The owner's own words in a message, without gateway text or the quoted reply."""
    return REPLY_QUOTE.sub(" ", clean(row["content"])).replace(OWNER, "", 1).strip()


def is_correction(row):
    if row["_table"] != "working_memory" or not is_owner(row):
        return False
    words = own_words(row)
    return len(words) <= CORRECTION_MAX_CHARS and bool(CORRECTION.search(words))


def is_owner(row):
    return row["content"].lstrip().startswith(OWNER)


def connect(readonly):
    uri = f"file:{DB}?mode=ro" if readonly else f"file:{DB}"
    conn = sqlite3.connect(uri, uri=True, timeout=30)
    conn.row_factory = sqlite3.Row
    return conn


def tables(conn):
    return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type IN ('table', 'view')")}


def has_column(conn, table, column):
    return any(r[1] == column for r in conn.execute(f"PRAGMA table_info({table})"))


def load_rows(conn):
    rows = {}
    for table in ("working_memory", "episodic_memory"):
        for r in conn.execute(f"SELECT rowid AS _rowid, * FROM {table}"):
            row = dict(r)
            row["_table"] = table
            rows[row["id"]] = row
    return rows


def corrections(rows):
    return [r for r in rows.values() if is_correction(r)]


def supersedes(fix, row):
    """True when fix is a newer owner correction about the same subject as row."""
    if fix["id"] == row["id"] or not is_correction(fix):
        return False
    fixed, written = parse_time(fix["timestamp"]), parse_time(row["timestamp"])
    if not fixed or not written or fixed <= written:
        return False
    fix_words, row_words = tokens(clean(fix["content"])), tokens(clean(row["content"]))
    shared = len(fix_words & row_words)
    return shared >= 3 and shared >= OVERLAP * min(len(fix_words), len(row_words))


def check(row, reason, evidence, today):
    """Return why this row may not be forgotten for this reason, or None."""
    if reason not in REASONS:
        return f"unknown reason {reason!r}"
    if row["_table"] == "episodic_memory" and len(sources(row)) > 1:
        return "multi-fact summary; forget its source rows instead"
    if reason == "superseded":
        if not evidence:
            return "superseded needs evidence_id of a newer owner correction"
        if not supersedes(evidence, row):
            return f"{evidence['id']} is not a newer owner correction about the same subject"
    elif reason == "expired":
        event = (row.get("event_date") or "")[:10]
        if not event or event >= today:
            return "no past event_date"
        if not ONE_OFF.search(row["content"]) or RECURRING.search(row["content"]):
            return "not a one-off"
    elif reason == "noise":
        if not NOISE.search(row["content"]):
            return "does not look like test noise"
    elif row.get("source") != PROPOSAL_SOURCE or metadata(row).get("status") != "rejected":
        return "not a rejected model-refresh proposal"
    return None


def find_candidates(conn):
    rows = load_rows(conn)
    fixes = corrections(rows)
    today = now().date().isoformat()
    found = []
    for row in rows.values():
        evidence = [f for f in fixes if supersedes(f, row)]
        for reason in REASONS[::-1]:  # most specific hint first
            if check(row, reason, evidence[0] if evidence else None, today) is None:
                found.append({
                    "id": row["id"], "table": row["_table"], "hint": reason, "source": row.get("source"),
                    "timestamp": row.get("timestamp"), "event_date": row.get("event_date"),
                    "content": row["content"][:500],
                    "evidence": [{"id": f["id"], "timestamp": f["timestamp"], "content": f["content"][:500]}
                                 for f in evidence],
                })
                break
    found.sort(key=lambda c: c["id"])
    return found


def review_key(candidate):
    """A kept candidate comes back only with a different hint or new evidence."""
    return "|".join([candidate["id"], candidate["hint"], *sorted(e["id"] for e in candidate.get("evidence", []))])


def load_json(path):
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
    except (FileNotFoundError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def reviewed_keys():
    # A file in the old {"digest": ...} form has no keys: everything is shown once.
    return set(load_json(REVIEWED).get("keys") or [])


def unreviewed(found):
    reviewed = reviewed_keys()
    return [c for c in found if review_key(c) not in reviewed]


def write_candidates(found):
    os.makedirs(os.path.dirname(CANDIDATES), exist_ok=True)
    tmp = CANDIDATES + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump({"generated_at": now().isoformat(), "candidates": found}, handle, indent=2)
    os.replace(tmp, CANDIDATES)


def cmd_candidates(_args):
    if not os.path.exists(DB):
        found = []
    else:
        with contextlib.closing(connect(readonly=True)) as conn:
            found = unreviewed(find_candidates(conn))
    found.sort(key=lambda c: (HINT_ORDER.get(c["hint"], 99), c["id"]))
    found = found[:CANDIDATE_LIMIT]
    write_candidates(found)
    print(json.dumps({"candidates": len(found), "file": CANDIDATES}))
    return 0


def load_vec(conn):
    """Load sqlite-vec so vector rows can be deleted; False when unavailable."""
    try:
        import sqlite_vec
        conn.enable_load_extension(True)
        sqlite_vec.load(conn)
        return True
    except Exception:
        return False


def reexec_in_plugin_env():
    """Run again under the Mnemosyne plugin's Python, which ships sqlite-vec."""
    if os.environ.get("MNEMOSYNE_FORGET_REEXEC"):
        return
    # The most recently installed environment that ships sqlite-vec.
    pattern = os.path.join(HOME, "installs", "*", "environments", "*", "venv")
    venvs = [v for v in glob.glob(pattern) if glob.glob(os.path.join(v, "lib", "python3*", "site-packages", "sqlite_vec"))]
    if venvs:
        python = os.path.join(max(venvs, key=os.path.getmtime), "bin", "python")
        os.environ["MNEMOSYNE_FORGET_REEXEC"] = "1"
        os.execv(python, [python, os.path.abspath(__file__), *sys.argv[1:]])


@contextlib.contextmanager
def locked(path):
    """Serialise apply's appends and prune's rewrite of the same file."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def append_jsonl(path, entries):
    with locked(path), open(path, "a", encoding="utf-8") as handle:
        for entry in entries:
            handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
        handle.flush()
        os.fsync(handle.fileno())


def mark_reviewed():
    """Record the candidates the agent was shown and kept, after a successful apply."""
    with contextlib.closing(connect(readonly=True)) as conn:
        current = {review_key(c) for c in find_candidates(conn)}
    shown = {review_key(c) for c in load_json(CANDIDATES).get("candidates") or []}
    # Keys of rows that were forgotten or are no longer candidates are dropped.
    keys = (reviewed_keys() | shown) & current
    os.makedirs(os.path.dirname(REVIEWED), exist_ok=True)
    tmp = REVIEWED + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump({"keys": sorted(keys)}, handle)
    os.replace(tmp, REVIEWED)


def bookkeep(report, *steps):
    """Run steps that only record what happened; a failure becomes a warning."""
    for step in steps:
        try:
            step()
        except Exception as error:
            report.setdefault("warnings", []).append(f"{type(error).__name__}: {error}")


def fail(message):
    print(json.dumps({"error": message}))
    return 1


def cmd_apply(args):
    with open(args.plan, encoding="utf-8") as handle:
        plan = json.load(handle).get("forget") or []
    if not os.path.exists(DB):
        return fail(f"no database at {DB}")
    conn = connect(readonly=False)
    try:
        present = tables(conn)
        vec_tables = [t for t in VECTORS.values() if t in present]
        if vec_tables and not load_vec(conn):
            conn.close()
            reexec_in_plugin_env()
            return fail(f"cannot load sqlite_vec to clean {', '.join(vec_tables)}; nothing forgotten")
        conn.execute(f"PRAGMA busy_timeout={int(os.environ.get('MNEMOSYNE_FORGET_BUSY_TIMEOUT', '30000'))}")
        conn.execute("BEGIN IMMEDIATE")
        rows = load_rows(conn)
        today = now().date().isoformat()

        errors, chosen = [], {}
        for entry in plan:
            row = rows.get(entry.get("id"))
            if row is None:
                errors.append(f"{entry.get('id')}: no such memory")
                continue
            why = check(row, entry.get("reason"), rows.get(entry.get("evidence_id") or ""), today)
            if why is None and entry.get("evidence_id") in {e["id"] for e in plan}:
                why = "evidence is itself being forgotten"
            if why:
                errors.append(f"{row['id']}: {why}")
            else:
                chosen[row["id"]] = (row, entry["reason"], entry.get("evidence_id"))
        if errors:
            conn.rollback()
            return fail("plan refused, nothing forgotten: " + "; ".join(errors))

        # An episodic summary goes with its sources only when every source is
        # forgotten; a summary that also covers kept rows is left and reported.
        kept = []
        for row in rows.values():
            covered = [s for s in sources(row) if s in chosen]
            if row["_table"] != "episodic_memory" or not covered or row["id"] in chosen:
                continue
            if len(covered) == len(sources(row)):
                chosen[row["id"]] = (row, "derived", covered[0])
            else:
                kept.append(row["id"])

        stamp = now().isoformat()
        archive, audit = [], []
        for memory_id, (row, reason, evidence_id) in sorted(chosen.items()):
            clean = {k: v for k, v in row.items() if not k.startswith("_") and not isinstance(v, bytes)}
            archive.append({"forgotten_at": stamp, "table": row["_table"], "reason": reason,
                            "evidence_id": evidence_id, "row": clean})
            audit.append({"forgotten_at": stamp, "id": memory_id, "table": row["_table"], "reason": reason,
                          "evidence_id": evidence_id,
                          "content_sha256": hashlib.sha256(row["content"].encode("utf-8")).hexdigest()})
        # A consolidated fact goes when all its sources go; one that also
        # rests on a kept row stays and is reported, like a mixed summary.
        cf_drop, cf_kept = [], []
        if "consolidated_facts" in present:
            for fact_id, sources_json in conn.execute("SELECT id, sources_json FROM consolidated_facts").fetchall():
                try:
                    fact_sources = set(json.loads(sources_json or "[]"))
                except (TypeError, ValueError):
                    continue
                if not fact_sources & chosen.keys():
                    continue
                (cf_drop if fact_sources <= chosen.keys() else cf_kept).append(fact_id)
        report = {"dry_run": args.dry_run, "forgotten": [{k: a[k] for k in ("id", "table", "reason", "evidence_id")}
                                                        for a in audit], "kept_summaries": sorted(kept),
                  "kept_consolidated_facts": sorted(cf_kept)}
        if args.dry_run or not chosen:
            conn.rollback()
            if not args.dry_run:
                bookkeep(report, mark_reviewed)
            print(json.dumps(report))
            return 0

        # Archive first, so a crash before the commit leaves a duplicate copy
        # rather than a loss. The archive entry also records reason and evidence.
        append_jsonl(ARCHIVE, archive)
        ids = list(chosen)
        marks = ",".join("?" * len(ids))
        for memory_id, (row, _reason, _evidence) in chosen.items():
            vec = VECTORS[row["_table"]]
            if vec in present:
                conn.execute(f"DELETE FROM {vec} WHERE rowid = ?", (row["_rowid"],))
        for table, column in DERIVED:
            if table in present and has_column(conn, table, column):
                conn.execute(f"DELETE FROM {table} WHERE {column} IN ({marks})", ids)
        for fact_id in cf_drop:
            conn.execute("DELETE FROM consolidated_facts WHERE id = ?", (fact_id,))
        for table in VECTORS:
            # FTS rows go with the base row through Mnemosyne's delete triggers.
            conn.execute(f"DELETE FROM {table} WHERE id IN ({marks})", ids)
        conn.commit()
        # The rows are gone now; a bookkeeping failure must not read as a failed
        # apply, or a retry would be refused for rows that no longer exist.
        bookkeep(report, lambda: append_jsonl(AUDIT, audit), mark_reviewed)
        print(json.dumps(report))
        return 0
    finally:
        conn.close()


def prune_file(path, days):
    if not os.path.exists(path):
        return 0
    with locked(path):
        return prune_locked(path, days)


def prune_locked(path, days):
    cutoff = now() - datetime.timedelta(days=days)
    kept, dropped = [], 0
    with open(path, encoding="utf-8") as handle:
        for line in handle:
            if not line.strip():
                continue
            try:
                stamp = parse_time(json.loads(line).get("forgotten_at", ""))
            except (ValueError, AttributeError):
                stamp = None  # a torn line is kept for a person to look at
            if stamp and stamp < cutoff:
                dropped += 1
            else:
                kept.append(line if line.endswith("\n") else line + "\n")
    if dropped:
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as handle:
            handle.writelines(kept)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    return dropped


def cmd_prune(_args):
    print(json.dumps({"archive_pruned": prune_file(ARCHIVE, ARCHIVE_DAYS),
                      "audit_pruned": prune_file(AUDIT, AUDIT_DAYS)}))
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("candidates").set_defaults(func=cmd_candidates)
    apply = sub.add_parser("apply")
    apply.add_argument("--plan", required=True)
    apply.add_argument("--dry-run", action="store_true")
    apply.set_defaults(func=cmd_apply)
    sub.add_parser("prune").set_defaults(func=cmd_prune)
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
