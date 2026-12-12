#!/usr/bin/env python3
"""Battery receiver for Darren's spare phone, and its low-battery alert.

The spare-phone app (hermes-dots spare-phone/) POSTs its battery level here:

  POST /battery  JSON {device_id, level_pct, charging, temperature_c, timestamp}
                 with header Authorization: Bearer <device key>
  GET  /battery  the last report, or 404 before the first one

Alert rule (Darren, 7 Dec 2026): when a report is below 25% and not charging,
send one Dots message through the Hermes notify webhook. It alerts once per
discharge: charging, or a report at 30% or more, re-arms it. If reports stop,
there is no follow-up message.

The alert is decided on each POST, so no cron is needed. State (the last
report and the alert flag) lives in STATE_DIR, so a restart does not repeat
an alert. Stdlib only. Keep it on the LAN: no TLS, the key is the only auth.

The phone's key comes from pairing on the router manager (friday-os#97): the
router writes the SHA-256 of every paired battery key to BATTERY_KEYS, a JSON
list, and this receiver re-reads it on each report, so a new pairing or a
revoke applies at once. BATTERY_SECRET, the old shared key, is still accepted
while set, until the spare phone is paired; then it is removed.
"""
import hashlib
import hmac
import json
import os
from pathlib import Path
import sys
import time
import http.server
import urllib.request

LOW = 25
RESET = 30


def notify(message, url, secret, urlopen=urllib.request.urlopen, now=time.time):
    """POST to the Hermes notify webhook, signed the way the gateway verifies (V2)."""
    body = json.dumps({"message": message}).encode()
    ts = str(int(now()))
    req = urllib.request.Request(url, body, method="POST", headers={
        "Content-Type": "application/json",
        "X-Webhook-Timestamp": ts,
        "X-Webhook-Signature": hmac.new(secret.encode(), body, hashlib.sha256).hexdigest(),
        "X-Webhook-Signature-V2": hmac.new(secret.encode(), ts.encode() + b"." + body,
                                           hashlib.sha256).hexdigest(),
    })
    try:
        with urlopen(req, timeout=10):
            pass
        return True
    except Exception as e:  # never let a lost alert take the receiver down
        print(f"alert not delivered: {type(e).__name__}", flush=True)
        return False


def key_ok(header, secret, keys_file):
    """True for `Bearer <paired key>` (by hash, from keys_file) or `Bearer <secret>`."""
    token = header[len("Bearer "):] if header.startswith("Bearer ") else ""
    if not token:
        return False
    if secret and hmac.compare_digest(token, secret):
        return True
    try:
        hashes = json.loads(Path(keys_file).read_text()) if keys_file else []
    except Exception:  # unreadable or not JSON: no paired keys, fail closed
        hashes = []
    digest = hashlib.sha256(token.encode()).hexdigest()
    return any(isinstance(h, str) and hmac.compare_digest(digest, h) for h in hashes)


def make_server(address, secret, state_dir, send, keys_file=None):
    """send(message) delivers an alert and returns True when it went out."""
    store = state_dir / "battery.json"
    flag = state_dir / "alerted"

    def check_alert(level, charging):
        if charging or level >= RESET:
            flag.unlink(missing_ok=True)
        elif level < LOW and not flag.exists():
            # Mark only after a delivered alert, so a failed one retries on the next report.
            if send(f"Spare phone battery is at {level}% and not charging. Please plug it in.") is not False:
                flag.touch()

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            # the Authorization header is never logged: only address, method, path, status.
            print(f"{self.address_string()} {format % args}", flush=True)

        def _send(self, code, payload):
            body = json.dumps(payload).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            if self.path != "/battery":
                return self._send(404, {"error": "not found"})
            if not key_ok(self.headers.get("Authorization", ""), secret, keys_file):
                return self._send(401, {"error": "unauthorized"})
            try:
                report = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)))
                level, charging = report["level_pct"], report["charging"]
                if not isinstance(level, int) or not isinstance(charging, bool):
                    raise ValueError
            except Exception:
                return self._send(400, {"error": "bad json"})
            store.write_text(json.dumps(report))
            check_alert(level, charging)
            self._send(200, {"ok": True})

        def do_GET(self):
            if self.path != "/battery":
                return self._send(404, {"error": "not found"})
            if not store.exists():
                return self._send(404, {"error": "no report yet"})
            self._send(200, json.loads(store.read_text()))

    return http.server.ThreadingHTTPServer(address, Handler)


def main():
    secret = os.environ.get("BATTERY_SECRET", "")
    keys_file = os.environ.get("BATTERY_KEYS", "")
    if not secret and not keys_file:
        sys.exit("neither BATTERY_KEYS nor BATTERY_SECRET is set")
    notify_url = os.environ.get("NOTIFY_URL", "")
    webhook_secret = os.environ.get("HERMES_WEBHOOK_SECRET", "")
    state_dir = Path(os.environ.get("STATE_DIR", "/state"))
    state_dir.mkdir(parents=True, exist_ok=True)

    def send(message):
        if not notify_url or not webhook_secret:
            print("NOTIFY_URL or HERMES_WEBHOOK_SECRET unset, alert not sent", flush=True)
            return False
        return notify(message, notify_url, webhook_secret)

    port = int(os.environ.get("PORT", "8765"))
    print(f"listening on :{port}", flush=True)
    make_server(("0.0.0.0", port), secret, state_dir, send, keys_file).serve_forever()


if __name__ == "__main__":
    main()
