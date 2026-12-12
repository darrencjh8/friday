"""Backend of the Devices tab, mounted by the Hermes dashboard at /api/plugins/dots/.

The dashboard's own login (behind Cloudflare Access) guards these routes; they ask the router
through ../device_link.py, which holds the machine key.
"""

import importlib.util
from pathlib import Path

from fastapi import APIRouter, HTTPException

_spec = importlib.util.spec_from_file_location("dots_device_link", Path(__file__).resolve().parents[1] / "device_link.py")
device_link = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(device_link)

router = APIRouter()


def _ask(call, *args):
    try:
        return call(*args)
    except device_link.LinkError as error:
        raise HTTPException(status_code=502, detail=str(error)) from None


@router.get("/devices")
def list_devices():
    return {"devices": _ask(device_link.devices)}


@router.post("/link")
def new_link():
    """A one-time link for the Dots app, and the same link as a QR code for a phone to scan."""
    link = _ask(device_link.new_link)
    return {**link, "qr_svg": device_link.qr_svg(link["link"])}


@router.post("/devices/{device_id}/revoke")
def revoke(device_id: str):
    return _ask(device_link.revoke, device_id)
