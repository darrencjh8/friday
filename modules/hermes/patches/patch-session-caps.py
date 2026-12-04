#!/usr/bin/env python3
"""Build-time patch for upstream session_retention.py: session count and size caps.

Upstream auto-prune only deletes ended sessions older than ``sessions.retention_days``. A busy
month can still grow state.db without bound inside that window, so this patch adds two optional
caps, read from the same ``sessions`` config block, that run right after the age prune and
stale-open sweep and before the VACUUM decision:

* ``max_sessions``: when the total session count is above it, delete the least recently active
  ended sessions until it fits.
* ``max_db_mb``: while the used bytes of state.db (pages not on the freelist) are above it,
  delete the least recently active ended sessions, in batches sized from the average
  bytes per session. Skipped when the backend has no store admin.

Both use upstream ``store.maintenance.prune_sessions`` (so pinned rows, open rows, rows under a
live write guard and rows whose ledger holds work are never deleted) followed by upstream
``after_sessions_removed`` (plugin hook, media release, transcript files), and 0 or unset
disables a cap. When both are set, whichever is tighter wins. Deleted rows count toward
``pruned``, so the usual VACUUM gate reclaims the space.

Usage: patch-session-caps.py [path]   (default /opt/hermes/session_retention.py)
Idempotent; exits non-zero if the upstream text has drifted.
"""

import sys
from pathlib import Path

DEFAULT_PATH = "/opt/hermes/session_retention.py"
MARKER = "# openclaw-patch: session count/size caps"

OLD_WIRING = '''        result["closed"] = len(closed)
'''

NEW_WIRING = '''        result["closed"] = len(closed)
        ''' + MARKER + '''
        result["capped"] = capped = _openclaw_enforce_caps(store, admin, store_home, sessions_dir, media_root)
        result["pruned"] = pruned = pruned + capped
'''

HELPERS = '''

def _openclaw_cap_limits():
    """(max_sessions, max_db_mb) from the active profile's ``sessions`` config; 0 = off."""
    try:
        from hermes_cli.config import load_config
        cfg = (load_config() or {}).get("sessions") or {}
        return max(0, int(cfg.get("max_sessions") or 0)), max(0.0, float(cfg.get("max_db_mb") or 0))
    except Exception as exc:
        logger.warning("state.db session caps skipped: %s", exc)
        return 0, 0.0


def _openclaw_session_total(store):
    """Every session row, ended or open, pinned included."""
    every = PruneCriteria(include_pinned=True)
    return (store.maintenance.count_prune_matches(None, criteria=every)
            + store.maintenance.count_open_prune_matches(None, criteria=every))


def _openclaw_prune_oldest(store, store_home, count, sessions_dir, media_root):
    """Delete up to about *count* least recently active ended sessions; returns rows deleted.
    Rows prune_sessions refuses (write guards, ledger work, kept ancestors) widen the window
    instead of stalling the cap."""
    candidates = store.maintenance.list_prune_candidates(None)
    take = max(1, count)
    while candidates:
        last = candidates[:take][-1]
        outcome = store.maintenance.prune_sessions(
            None, exclude_active_write_guards=True, media_root=media_root,
            criteria=PruneCriteria(last_active_before=float(last.last_active or last.started_at) + 1e-6))
        after_sessions_removed(store, store_home, outcome.deleted_ids, reason="prune", sessions_dir=sessions_dir)
        if outcome.count or take >= len(candidates):
            return outcome.count
        take *= 2
    return 0


def _openclaw_used_bytes(admin):
    size, ratio = admin.logical_size_bytes(), admin.freelist_ratio()
    return None if size is None or ratio is None else round(size * (1.0 - ratio))


def _openclaw_enforce_caps(store, admin, store_home, sessions_dir, media_root, limits=None):
    """Apply ``sessions.max_sessions`` and ``sessions.max_db_mb``; returns sessions deleted."""
    max_sessions, max_db_mb = _openclaw_cap_limits() if limits is None else limits
    removed = 0
    if max_sessions > 0:
        total = _openclaw_session_total(store)
        while total - removed > max_sessions:
            got = _openclaw_prune_oldest(store, store_home, total - removed - max_sessions, sessions_dir, media_root)
            if not got:
                break
            removed += got
    if max_db_mb > 0 and admin is not None:
        cap = max_db_mb * 1024 * 1024
        while True:
            used = _openclaw_used_bytes(admin)
            if used is None or used <= cap:
                break
            # Size the batch from the average row footprint so one pass lands near the cap.
            total = _openclaw_session_total(store)
            per_session = used / total if total else used
            need = int(-(-(used - cap) // per_session)) if per_session else 1
            got = _openclaw_prune_oldest(store, store_home, need, sessions_dir, media_root)
            if not got:
                break
            removed += got
    if removed:
        logger.info("state.db auto-maintenance: session caps (max_sessions=%d, max_db_mb=%g) "
                    "pruned %d session(s)", max_sessions, max_db_mb, removed)
    return removed
'''


class PatchError(Exception):
    pass


def patch_source(text: str) -> str:
    if MARKER in text:
        return text
    if text.count(OLD_WIRING) != 1 or "def run_auto_prune_and_vacuum" not in text:
        raise PatchError("upstream auto-prune wiring not found exactly once; update the patch")
    return text.replace(OLD_WIRING, NEW_WIRING).rstrip("\n") + "\n" + HELPERS


def main(argv) -> int:
    path = Path(argv[1] if len(argv) > 1 else DEFAULT_PATH)
    try:
        path.write_text(patch_source(path.read_text(encoding="utf-8")), encoding="utf-8")
    except (PatchError, OSError) as exc:
        print(f"patch-session-caps: {exc}", file=sys.stderr)
        return 1
    print(f"patch-session-caps: patched {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
