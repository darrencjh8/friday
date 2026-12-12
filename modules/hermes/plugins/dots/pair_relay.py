"""Pairing relay for the Dots desktop app (and any browser client), served by the gateway.

Ported from hermes-dots web/api/_lib/pairing.ts, which the retired dots-web container used to
serve. The phone deposits the agent credentials, end-to-end encrypted for the client's
ephemeral key, under a random id; the client polls the same id and reads the deposit once.
The relay only ever holds ciphertext: it checks the shape, keeps a deposit 120 s at most and
deletes it on read.

    GET  ?id=<22 chars>  -> 200 + deposit (and delete), or 204 when there is none yet
    POST ?id=<22 chars>  -> 201 stored, 409 id already holds a deposit, 413 too large, 400 bad shape
"""

import json
import re
import time
from typing import Optional

TTL_SECONDS = 120
MAX_BODY_BYTES = 16 * 1024
# The gateway is public behind Cloudflare: cap what anonymous callers can make it hold.
# ponytail: a full relay answers 503; per-caller limits would be the upgrade if that ever trips.
MAX_DEPOSITS = 1000

_ID_RE = re.compile(r"^[A-Za-z0-9_-]{22}$")
# base64url; trailing `=` padding is tolerated (Java adds it by default).
_B64URL_RE = re.compile(r"^[A-Za-z0-9_-]+={0,2}$")


def normalize_deposit(raw: bytes) -> Optional[str]:
    """The deposit rewritten with its known fields only, or None when it is not a valid one."""
    try:
        o = json.loads(raw.decode("utf-8"))
    except ValueError:  # UnicodeDecodeError is one
        return None
    if not isinstance(o, dict):
        return None
    for field in ("epk", "iv", "ct"):
        value = o.get(field)
        if not isinstance(value, str) or not _B64URL_RE.match(value):
            return None
    return json.dumps({"v": o.get("v"), "epk": o["epk"], "iv": o["iv"], "ct": o["ct"]},
                      separators=(",", ":"))


class PairRelay:
    """In-memory store; a gateway restart drops pending deposits, which expire in 120 s anyway."""

    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self._deposits: dict[str, tuple[float, str]] = {}

    def _expire(self) -> None:
        now = self._clock()
        for key in [k for k, (until, _) in self._deposits.items() if until <= now]:
            del self._deposits[key]

    def get(self, pair_id: str) -> tuple[int, Optional[str]]:
        if not _ID_RE.match(pair_id):
            return 400, None
        self._expire()
        entry = self._deposits.pop(pair_id, None)
        return (200, entry[1]) if entry else (204, None)

    def post(self, pair_id: str, raw: bytes) -> int:
        if not _ID_RE.match(pair_id):
            return 400
        if len(raw) > MAX_BODY_BYTES:
            return 413
        body = normalize_deposit(raw)
        if body is None:
            return 400
        self._expire()
        if pair_id in self._deposits:
            return 409
        if len(self._deposits) >= MAX_DEPOSITS:
            return 503
        self._deposits[pair_id] = (self._clock() + TTL_SECONDS, body)
        return 201
