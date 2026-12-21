"""Apply the Mnemosyne patches on every gateway start.

The patches used to run only at container boot. Hermes rebuilds its dependency
environment whenever a plugin update needs new Python packages, and the gateway
restarts into the new copy, so after any such update cron lost Mnemosyne recall
until the next container restart. A bundled backend plugin loads in every
gateway process, so this one patches the modules that process imported. The
patches themselves (pinned hashes, wrappers) live in
patches/patch-mnemosyne-cron-readonly.py and
patches/patch-mnemosyne-degrade-savepoint.py; this file only calls them.
Each patch is applied independently: one refusing (an upgrade changed its
pinned module) never blocks the other or gateway start.
"""

from __future__ import annotations

import importlib
import importlib.util
import logging

logger = logging.getLogger(__name__)

PATCH = "/opt/hermes-defaults/patches/patch-mnemosyne-cron-readonly.py"
BEAM_PATCH = "/opt/hermes-defaults/patches/patch-mnemosyne-degrade-savepoint.py"
EXPECTED_SHA256 = None  # None: the patch's own pin. Tests point it at a stand-in module.
BEAM_EXPECTED_SHA256 = None


def _apply(patch_path, module, expected_sha256):
    spec = importlib.util.spec_from_file_location("friday_patch_mnemosyne", patch_path)
    patch = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(patch)
    args = (expected_sha256,) if expected_sha256 else ()
    return patch.apply(module, *args)


def register(ctx):
    try:
        import mnemosyne_hermes
    except ImportError:
        return  # Mnemosyne is not installed in this environment: nothing to patch.
    try:
        logger.info("mnemosyne-cron-readonly: %s",
                    _apply(PATCH, mnemosyne_hermes, EXPECTED_SHA256))
    except Exception as exc:  # never break gateway start; cron then keeps Mnemosyne's default (no recall)
        logger.warning("mnemosyne-cron-readonly: patch not applied, cron has no Mnemosyne recall: %s", exc)
    try:
        beam = importlib.import_module("mnemosyne.core.beam")
        logger.info("mnemosyne-degrade-savepoint: %s",
                    _apply(BEAM_PATCH, beam, BEAM_EXPECTED_SHA256))
    except Exception as exc:  # never break gateway start; degradation then keeps logging the savepoint error
        logger.warning("mnemosyne-degrade-savepoint: patch not applied, "
                       "degrade_episodic keeps logging 'no such savepoint: degrade_row': %s", exc)
