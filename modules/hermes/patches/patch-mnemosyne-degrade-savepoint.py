#!/usr/bin/env python3
"""Stop Mnemosyne degradation logging "no such savepoint: degrade_row".

mnemosyne-memory 3.15.1 degrade_episodic wraps each row in
SAVEPOINT degrade_row, updates the row, then refreshes its embedding via
_vec_insert. That helper calls _vec_table_insert with its commit=True
default, which commits the whole transaction and destroys the savepoint,
so the RELEASE degrade_row after it raises OperationalError on every
degraded row (and the ROLLBACK TO in the except handler raises the same,
logged as "Regex extraction failed, skipping"). The row itself was
already committed, so degradation worked; the per-row atomicity the
savepoint exists for did not, and the tier counters undercounted.

Every _vec_insert caller in 3.15.1 commits afterwards itself
(consolidate_to_episodic, the embedding refresh via RELEASE, and
import_from_dict), so _vec_insert must not commit. This patch appends a
redefinition that passes commit=False. It refuses any beam.py other
than the pinned 3.15.1 module, so an upgrade has to re-check the
callers above before it re-enables the fix.

Hermes rebuilds its dependency environment whenever a plugin update
needs new Python packages, and the gateway restarts into the new,
unpatched copy. So the bundled plugin plugins/mnemosyne-cron-readonly
calls apply() on every gateway start: it patches the module already
loaded in that process and its file.
"""

import hashlib
import os
import sys
from pathlib import Path

MARKER = "# friday-patch: mnemosyne degrade savepoint"
# The version 50-seed-defaults pins, and the sha256 of
# mnemosyne/core/beam.py in that release. The patch test fails when the
# seed pin moves without these.
PINNED_VERSION = "3.15.1"
PINNED_SHA256 = "00d79c0642a01b666473fd6e36749ed012802930ea8694eb24f3b17593a20aa0"

TAIL = f'''

{MARKER}
def _vec_insert(conn, rowid, embedding):
    # Callers commit afterwards themselves; committing here destroys a
    # caller's savepoint (degrade_episodic's degrade_row).
    _vec_table_insert(conn, "vec_episodes", rowid, embedding, commit=False)


_friday_degrade_savepoint = True
'''


def patch(text: str, expected_sha256: str = PINNED_SHA256) -> str:
    if MARKER in text:
        return text
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    if digest != expected_sha256:
        raise ValueError(f"unexpected mnemosyne beam module (sha256 {digest}); not the pinned {PINNED_VERSION}")
    return text + TAIL


def write(path: Path, text: str) -> None:
    # Keep the plugin environment's owner and mode so the provider manager
    # (running as hermes) can still reinstall over the file.
    st = path.stat()
    tmp = path.with_suffix(".py.tmp")
    tmp.write_text(text, encoding="utf-8")
    os.chmod(tmp, st.st_mode)
    os.chown(tmp, st.st_uid, st.st_gid)
    tmp.replace(path)


def apply(module, expected_sha256: str = PINNED_SHA256) -> str:
    """Patch an imported mnemosyne.core.beam module in place, and its file.

    When the file is not the pinned module, nothing changes and the error is raised."""
    path = Path(module.__file__)
    text = path.read_text(encoding="utf-8")
    patched = patch(text, expected_sha256)
    done = []
    if not getattr(module, "_friday_degrade_savepoint", False):
        exec(compile(TAIL, str(path), "exec"), vars(module))
        done.append("loaded module")
    if patched != text:
        write(path, patched)
        done.append("file")
    return f"patched {' and '.join(done)} {path}" if done else f"{path} already patched"


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: patch-mnemosyne-degrade-savepoint.py <mnemosyne/core/beam.py>", file=sys.stderr)
        return 2
    path = Path(argv[1])
    try:
        text = path.read_text(encoding="utf-8")
        patched = patch(text)
        if patched != text:
            write(path, patched)
            print(f"patch-mnemosyne-degrade-savepoint: patched {path}")
        else:
            print(f"patch-mnemosyne-degrade-savepoint: {path} already patched")
    except (OSError, ValueError) as exc:
        print(f"patch-mnemosyne-degrade-savepoint: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
