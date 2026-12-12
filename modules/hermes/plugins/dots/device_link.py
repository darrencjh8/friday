"""Device linking for the Dots tab in the Hermes dashboard (friday-os#97).

The router keeps the devices: it mints one-time codes, asks Cloudflare for each device's client
certificate and revokes them (codex-router ``router/devices.py``). This module is the gateway's
side of it: it calls the router's manager device routes with the machine key
(``DOTS_ROUTER_KEY``, the router's ``LITELLM_MASTER_KEY``; owner's choice) and turns a fresh code
into the link the Dots app opens. The app then pairs straight with the router's public address,
proving the code with an HMAC, so the code is the only secret the link carries and it works once,
for five minutes.

Used by the dashboard tab (``dashboard/plugin_api.py``) and by the phone, which asks for a code
over its socket when it scans the desktop app's QR code and hands the code to the PC through the
encrypted pairing relay.
"""

import io
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request

# The router as Hermes reaches it (compose service name; the laptop override points it at the server).
ROUTER_INTERNAL = "http://codex-router:4100"
# The router as a device reaches it: the pair route is the one manager route open without a login.
ROUTER_PUBLIC = "https://router.fridayos.fyi"
TIMEOUT = 20
DEVICE_ID = re.compile(r"^[A-Za-z0-9-]{1,64}$")


class LinkError(Exception):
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
        except (ValueError, AttributeError):
            message = None
        raise LinkError(message or f"the router answered HTTP {error.code}") from None
    except (urllib.error.URLError, TimeoutError, ValueError) as error:
        raise LinkError(f"the router could not be reached: {error}") from None


def link_url(router: str, code: str) -> str:
    """What the Dots app opens: the router to pair with and the one-time code."""
    return "dotshermes://link?" + urllib.parse.urlencode({"router": router, "code": code})


def new_link() -> dict:
    """A fresh one-time code (it replaces any pending one) and the link that carries it."""
    answer = _call("POST", "/manager/api/devices/code")
    code, router = str(answer.get("code") or ""), public_url()
    if not code:
        raise LinkError("the router sent no code")
    return {"router": router, "code": code, "expires_in": answer.get("expires_in"), "link": link_url(router, code)}


def devices() -> list:
    return list(_call("GET", "/manager/api/devices").get("devices") or [])


def revoke(device_id: str) -> dict:
    if not DEVICE_ID.match(device_id or ""):
        raise LinkError("unknown device id")
    return _call("POST", f"/manager/api/devices/{device_id}/revoke")


def qr_svg(text: str) -> str:
    """``text`` as an SVG QR code (the ``qrcode`` package Hermes already ships)."""
    import qrcode
    import qrcode.image.svg

    out = io.BytesIO()
    qrcode.make(text, image_factory=qrcode.image.svg.SvgPathImage, border=2).save(out)
    return out.getvalue().decode()
