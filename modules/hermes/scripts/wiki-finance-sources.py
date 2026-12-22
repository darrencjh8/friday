#!/usr/bin/env python3
"""Pre-run script for the weekly wiki-finance-refresh job.

Fetches every read-only source the audit needs, each complete for its window, and
keeps the captures in the private cache, never in the wiki (wiki writes go through
the board). stdout tells the job which files to read and which source failed.
"""
import glob
import importlib.util
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("wiki_source_snapshot", os.path.join(HERE, "wiki-source-snapshot.py"))
snapshot = importlib.util.module_from_spec(spec)
spec.loader.exec_module(snapshot)

KEEP = 2  # captures per source: this one and the one before, to compare


def main():
    os.umask(0o077)  # balances and transactions: readable by the agent only
    snapshot.RAW = os.path.join(snapshot.HOME, "cache", "wiki-finance-refresh")
    code = snapshot.main([])
    # an unchanged source keeps its old file in use, so drop only older captures of the same source
    for name in {os.path.basename(p).split("-20")[0] for p in glob.glob(os.path.join(snapshot.RAW, "*-20*.md"))}:
        for old in sorted(glob.glob(os.path.join(snapshot.RAW, f"{name}-20*.md")), key=os.path.getmtime)[:-KEEP]:
            os.remove(old)
    return code


if __name__ == "__main__":
    sys.exit(main())
