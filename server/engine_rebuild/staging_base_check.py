"""staging_base_check.py -- is each staged file still what its change was made from?

Plan: docs/PLANS/ide-product/2026-11-19-commitfresh-a-save-during-the-reply-is-never-overwritten.md

A file tool stages its change; the bytes reach the disk later, when the
StagingArea commits. If the person saves the file in their editor in between,
writing the staged bytes would silently overwrite their save. So the commit
first asks ``split_by_base``: per path, the FIRST staged op's ``backup`` is the
base -- the disk content the change was computed from (None: the file did not
exist). A path whose disk no longer holds exactly those bytes is left out of
the commit with all its ops (an optimistic write: the write carries the version
it expects). Later ops on a path hold staged states, never disk, so only the
first op's backup is compared.

The bytes decide. A size difference answers without reading; otherwise the file
is streamed in blocks and compared against the base in place, so a huge file is
never loaded a second time. A file that cannot be read (locked, a folder now)
cannot be vouched for, so it counts as changed.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Iterable, Optional

__all__ = ["changed_paths", "disk_holds", "split_by_base"]

_BLOCK = 1 << 20


def disk_holds(path: Path, base: Optional[bytes]) -> bool:
    """True when the file at *path* is exactly *base* (None: the file is absent).

    Absence is judged the way the base was taken (a read that finds no file),
    so a broken link counts as absent on both sides.
    """
    try:
        fh = open(path, "rb")
    except FileNotFoundError:
        return base is None
    except OSError:
        return False  # cannot read it (a folder, a lock): never vouch for it
    with fh:
        if base is None:
            return False
        try:
            if os.fstat(fh.fileno()).st_size != len(base):
                return False
            view = memoryview(base)
            offset = 0
            while True:
                block = fh.read(_BLOCK)
                if not block:
                    return offset == len(base)
                end = offset + len(block)
                if end > len(base) or view[offset:end] != block:
                    return False
                offset = end
        except OSError:
            return False


def changed_paths(ops: Iterable) -> list[Path]:
    """The paths, in first-staged order, whose disk no longer holds their base."""
    bases: dict[Path, Optional[bytes]] = {}
    for op in ops:
        bases.setdefault(op.path, op.backup)
    return [path for path, base in bases.items() if not disk_holds(path, base)]


def split_by_base(ops: list) -> tuple[list, tuple[Path, ...]]:
    """``(ops to commit, dropped paths)``: every op of a changed path is dropped together."""
    dropped = changed_paths(ops)
    if not dropped:
        return list(ops), ()
    gone = set(dropped)
    return [op for op in ops if op.path not in gone], tuple(dropped)
