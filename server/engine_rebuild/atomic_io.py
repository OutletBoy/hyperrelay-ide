"""Shared atomic file-write primitive for the Rebuild revert spine (Track-3 S5).

One write-temp + fsync + mode-preserve + atomic ``os.replace`` policy, consumed
by the core single-file revert restore-write site:
  - server/routes/engine_rebuild_revert_core.py::_atomic_replace (str payload)

(The redux engine formerly consumed this too via its own ``_atomic_write``;
Track-3 S6a routed redux's multi-file restore through ``staging.py::StagingArea``
-- the two-phase-commit multi-file primitive -- so ``atomic_write_bytes`` is now
the single-file primitive and ``StagingArea`` the multi-file one, per spec D2.)

Policy (converged from the former two divergent primitives):
  - fsync the tempfile's DATA before the rename so a crash cannot leave a
    visible target holding unflushed/garbage content (closes the corruption/
    zero-length window + guarantees atomicity). NOTE: fsyncs the FILE, not the
    parent directory -- NOT full rename-durability (the new dir entry surviving
    a crash would need an additional parent-dir fsync; optional follow-up).
  - RAISE FileNotFoundError on a missing parent directory rather than creating
    directories the user did not authorize (S4 containment ethos).
  - preserve the target's original mode bits across the swap (best-effort;
    POSIX-strong, Windows toggles only the read-only bit).
  - unlink the tempfile on any failure so no debris is left behind.
"""
from __future__ import annotations

import logging
import os
import tempfile
from pathlib import Path

_log = logging.getLogger(__name__)


def atomic_write_bytes(path: str, data: bytes) -> None:
    """Atomically overwrite *path* with *data*.

    Raises FileNotFoundError if the parent directory does not exist; re-raises
    PermissionError / OSError from the underlying write or rename. On any
    failure the sibling tempfile is unlinked first.
    """
    target = Path(path)
    parent = target.parent
    if not parent.exists():
        raise FileNotFoundError(f"Parent directory does not exist: {parent}")

    original_mode: int | None = None
    try:
        original_mode = os.stat(target).st_mode & 0o777
    except FileNotFoundError:
        original_mode = None

    fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=parent)
    tmp_path = Path(tmp_name)
    try:
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
                fh.flush()
                os.fsync(fh.fileno())
        except BaseException:
            try:
                tmp_path.unlink()
            except OSError:
                pass
            raise

        if original_mode is not None:
            try:
                os.chmod(tmp_path, original_mode)
            except OSError:
                _log.debug("chmod preserve failed for %s", tmp_path)

        os.replace(tmp_path, target)
    except BaseException:
        try:
            tmp_path.unlink()
        except OSError:
            pass
        raise
