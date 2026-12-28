#!/usr/bin/env python3
"""Pre-run script for the weekly wiki-finance-refresh job.

Fetches every read-only source the audit needs, each complete for its window, and
keeps the captures in the private cache, never in the wiki (wiki writes go through
the board). stdout tells the job which files to read and which source failed. For
each changed source it also names a "changes" file: the diff from the capture before.
"""
import difflib
import glob
import importlib.util
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("wiki_source_snapshot", os.path.join(HERE, "wiki-source-snapshot.py"))
snapshot = importlib.util.module_from_spec(spec)
spec.loader.exec_module(snapshot)

KEEP = 2  # captures per source: this one and the one before, to compare

capture = snapshot.record


def record(name, fetch, now):
    """Capture a source and, when it changed, compare it with its previous capture."""
    result = capture(name, fetch, now)
    if result.get("previous"):
        old, new = (open(result[key], encoding="utf-8").read().splitlines() for key in ("previous", "file"))
        result["changes"] = os.path.join(snapshot.RAW, f"changes-{name}.diff")  # overwritten each run
        with open(result["changes"], "w", encoding="utf-8") as f:
            f.write("Every difference from the previous capture. A removed transaction may only have "
                    "left the date window; it is not proof of deletion.\n")
            f.write("\n".join(difflib.unified_diff(old, new, result["previous"], result["file"], lineterm="")) + "\n")
    return result


def main():
    os.umask(0o077)  # balances and transactions: readable by the agent only
    snapshot.RAW = os.path.join(snapshot.HOME, "cache", "wiki-finance-refresh")
    snapshot.record = record
    code = snapshot.main([])
    # an unchanged source keeps its old file in use, so drop only older captures of the same source
    for name in {os.path.basename(p).split("-20")[0] for p in glob.glob(os.path.join(snapshot.RAW, "*-20*.md"))}:
        for old in sorted(glob.glob(os.path.join(snapshot.RAW, f"{name}-20*.md")), key=os.path.getmtime)[:-KEEP]:
            os.remove(old)
    return code


if __name__ == "__main__":
    sys.exit(main())
