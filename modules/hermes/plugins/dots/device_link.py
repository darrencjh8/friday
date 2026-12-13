"""Desktop linking through the phone (friday-os#97).

All device linking lives in dots-link, Friday's link page (link.fridayos.fyi, hermes-dots
``web/linking.mjs``): one-time codes, Cloudflare client certificates, revoke, battery keys and the
PC's update token. The gateway's only part is the phone's socket: the phone scans the desktop
app's QR code and asks here for a code, which this module gets from dots-link's gateway listener
(``DOTS_LINK_GATEWAY_KEY``). The phone hands the answer to the PC through the encrypted pairing
relay, and the PC pairs with the link page, proving the code with an HMAC. The code works once,
for five minutes.
"""

import json
import os
import urllib.error
import urllib.request

# dots-link's gateway listener as Hermes reaches it (compose service name; the laptop override
# points it at the server).
LINK_GATEWAY = "http://dots-link:8791/gateway/code"
TIMEOUT = 20


    """Raised when the link page cannot be reached or refuses; its message is safe to show."""
    """dots-link could not be asked, or refused; the message is safe to show the owner."""


def new_link() -> dict:
    """A fresh one-time code from dots-link: ``{pair, code}``, plus ``update`` when it has the token."""
    key = os.environ.get("DOTS_LINK_GATEWAY_KEY")
    if not key:
        raise LinkError("DOTS_LINK_GATEWAY_KEY is not set, so Friday cannot ask the link page for a code")
    request = urllib.request.Request(LINK_GATEWAY, method="POST", data=b"", headers={"Authorization": f"Bearer {key}"})
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            answer = json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as error:
        raise LinkError(f"the link page answered HTTP {error.code}") from None
    except (urllib.error.URLError, TimeoutError, ValueError) as error:
        raise LinkError(f"the link page could not be reached: {error}") from None
    if not answer.get("code") or not answer.get("pair"):
        raise LinkError("the link page sent no code")
    link = {"pair": str(answer["pair"]), "code": str(answer["code"])}
    update = answer.get("update")
    if isinstance(update, dict) and update.get("id") and update.get("secret"):
        link["update"] = {"id": str(update["id"]), "secret": str(update["secret"])}
    return link
