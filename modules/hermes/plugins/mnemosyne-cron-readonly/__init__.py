"""Apply the Mnemosyne cron read-only patch on every gateway start.

The patch used to run only at container boot. Hermes rebuilds its dependency
environment whenever a plugin update needs new Python packages, and the gateway
restarts into the new copy, so after any such update cron lost Mnemosyne recall
until the next container restart. A bundled backend plugin loads in every
gateway process, so this one patches the module that process imported. The
patch itself (pinned hash, read-only wrapper) lives in
patches/patch-mnemosyne-cron-readonly.py; this file only calls it.
"""

from __future__ import annotations

import importlib.util
import logging

logger = logging.getLogger(__name__)

PATCH = "/opt/hermes-defaults/patches/patch-mnemosyne-cron-readonly.py"
EXPECTED_SHA256 = None  # None: the patch's own pin. Tests point it at a stand-in module.


def register(ctx):
    try:
        import mnemosyne_hermes
    except ImportError:
        return  # Mnemosyne is not installed in this environment: nothing to patch.
    try:
        spec = importlib.util.spec_from_file_location("friday_patch_mnemosyne_cron_readonly", PATCH)
        patch = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(patch)
        args = (EXPECTED_SHA256,) if EXPECTED_SHA256 else ()
        logger.info("mnemosyne-cron-readonly: %s", patch.apply(mnemosyne_hermes, *args))
    except Exception as exc:  # never break gateway start; cron then keeps Mnemosyne's default (no recall)
        logger.warning("mnemosyne-cron-readonly: patch not applied, cron has no Mnemosyne recall: %s", exc)
