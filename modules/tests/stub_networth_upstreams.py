#!/usr/bin/env python3
"""Stub the networth server's upstreams (Actual + PP) with test fixtures.

Test support only — not shipped. Lets the real server run locally and
every screen be screenshotted without live data.

Usage:
  python3 stub_networth_upstreams.py [--port 18301]
  NETWORTH_ACTUAL_URL=http://127.0.0.1:18301 \
  NETWORTH_PP_STATUS_URL=http://127.0.0.1:18301/tools/pp-status \
  NETWORTH_CONFIG=/tmp/nw-config.json \
  NETWORTH_HISTORY=/tmp/nw-history.json \
  NETWORTH_SPX_CACHE=/tmp/nw-spx.json \
  python3 modules/hermes/scripts/networth-server.py --port 8301

Then open http://127.0.0.1:8301/ (all screens, no live data).
"""

import argparse
import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_networth_server import ACCOUNTS, PP_STATUS, TXNS, TODAY  # noqa: E402

# Shift the fixture transactions to the current month so Activity has
# data to show (the fixtures are dated around TODAY = 2026-03-15).
# Amounts, accounts and flags are unchanged; only dates move. The latest
# non-future fixture transaction lands today; the "future" one stays
# future, so the future-transaction filter still works.
import datetime as _dt

_LATEST = max((_dt.date.fromisoformat(t["date"]) for t in TXNS
               if t.get("date") and _dt.date.fromisoformat(t["date"]) <= TODAY),
              default=TODAY)
_SHIFT = (_dt.date.today() - _LATEST).days


def _shift(date_str):
    try:
        d = _dt.date.fromisoformat(date_str)
    except ValueError:
        return date_str
    return (d + _dt.timedelta(days=_SHIFT)).isoformat()


TXNS = [dict(t, date=_shift(t["date"])) if t.get("date") else t
        for t in TXNS]

PAYEES = [{"id": "p1", "name": "Supermarket"}]
CATEGORIES = [
    {"id": "c1", "name": "Groceries"},
    {"id": "c2", "name": "Dining"},
]


class Stub(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    def _json(self, obj):
        body = json.dumps(obj).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.startswith("/accounts"):
            self._json(ACCOUNTS)
        elif self.path.startswith("/transactions"):
            self._json(TXNS)
        elif self.path.startswith("/payees"):
            self._json(PAYEES)
        elif self.path.startswith("/categories"):
            self._json(CATEGORIES)
        elif self.path.startswith("/tools/pp-status"):
            self._json(PP_STATUS)
        else:
            self.send_response(404)
            self.end_headers()

    def do_POST(self):
        if self.path.startswith("/tools/pp-status"):
            length = int(self.headers.get("Content-Length") or 0)
            if length:
                self.rfile.read(length)
            self._json(PP_STATUS)
        else:
            self.send_response(404)
            self.end_headers()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=18301)
    parser.add_argument("--host", default="127.0.0.1")
    args = parser.parse_args()
    server = ThreadingHTTPServer((args.host, args.port), Stub)
    print("networth upstream stub on %s:%d" % (args.host, args.port),
          flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
