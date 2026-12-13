"""Desktop linking through the phone (friday-os#97).

The router keeps the devices: it mints one-time codes, asks Cloudflare for each device's client
certificate and revokes them (codex-router ``router/devices.py``). Phones are linked from Friday's
link page (link.fridayos.fyi, hermes-dots ``web/``). The desktop app gets linked through the
phone, which scans its QR code and asks this gateway for a code over its socket. This module calls the
router's code route with the machine key (``DOTS_ROUTER_KEY``, the router's
``LITELLM_MASTER_KEY``; owner's choice); the phone hands the code to the PC through the encrypted
pairing relay, and the PC pairs straight with the router's public address, proving the code with
an HMAC. The code works once, for five minutes.

With it goes the Cloudflare Access service token that lets the PC download its updates from
updates.fridayos.fyi/desktop/ (``DOTS_UPDATE_CLIENT_ID`` / ``DOTS_UPDATE_CLIENT_SECRET``), so the
installer is never public.
"""

import json
import os
import urllib.error
import urllib.request

# The router as Hermes reaches it (compose service name; the laptop override points it at the server).
ROUTER_INTERNAL = "http://codex-router:4100"
# The router as a device reaches it: the pair route is the one manager route open without a login.
ROUTER_PUBLIC = "https://router.fridayos.fyi"
TIMEOUT = 20


class LinkError(
    Exception,
):
    """The router could not be asked, or refused; the message is safe to show the owner."""


def public_url() -> str:
    return (os.environ.get("DOTS_ROUTER_URL") or ROUTER_PUBLIC).rstrip("/")


def _call(method: str, path: str) -> dict:
    key = os.environ.get("DOTS_ROUTER_KEY")
    if not key:
        raise LinkError("DOTS_ROUTER_KEY is not set, so Hermes cannot ask the router to link devices")
    request = urllib.request.Request(ROUTER_INTERNAL + path, method=method, data=b"" if method == "POST" else None,
                                     headers={"Authorization": f"Bearer {key}"})
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            return json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as error:
        try:
            message = json.loads(error.read() or b"{}").get("error", {}).get("message")
        except Exception:
            message = None
        raise LinkError(message or f"the router answered HTTP {error.code}") from None
    except (urllib.error.URLError, TimeoutError, ValueError) as error:
        raise LinkError(f"the router could not be reached: {error}") from None


def new_link() -> dict:
    """A fresh one-time code (it replaces any pending one) and the router to pair with."""
    answer = _call("POST", "/manager/api/devices/code")
    code, router = str(answer.get("code") or ""), public_url()
    if not code:
        raise LinkError("the router sent no code")
    return {"router": router, "code": code}


def update_token() -> dict | None:
    """The PC's update service token, or None until both halves are set."""
    client_id, secret = os.environ.get("DOTS_UPDATE_CLIENT_ID"), os.environ.get("DOTS_UPDATE_CLIENT_SECRET")
    return {"id": client_id, "secret": secret} if client_id and secret else None
