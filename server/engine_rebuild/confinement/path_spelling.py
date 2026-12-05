"""path_spelling -- one Windows path, one spelling, before any containment check.

Windows accepts several spellings for the same file. ``\\\\?\\C:\\x`` and
``\\\\.\\C:\\x`` name ``C:\\x``, and ``\\\\?\\UNC\\srv\\share\\x`` names
``\\\\srv\\share\\x``. ``pathlib`` keeps the prefix as part of the drive, even
after ``resolve()``, so a prefixed path never compares as under a plainly spelled
folder. Without this module the protected-file floor, the system-folder floor
and the workspace check each saw a different place from the one the operating
system writes (Astra finding 2; pathfloors item 10).

``plain_spelling`` is applied to every raw path before it is resolved
(``effects._canon``, ``protected_paths._resolve``, the file tools' resolver) and to
both sides of every containment compare (``reach.is_under``), so no check
depends on which spelling reached it.

A device-namespace path with no drive-letter or UNC equivalent -- a volume
GUID, ``GLOBALROOT``, a raw disk, a pipe -- returns ``None``. It names a real
place that no containment check can place, so every caller treats it as
unresolved: a card that no mode runs on its own, and a BLOCK on the file tools'
path. Nothing is guessed.

On Windows only, a path WITHOUT the prefix is also spelled the way Windows
opens it (permsafe-B round 1, CQ D): Windows drops the trailing dots and
spaces of every name (``.env.`` and ``.env `` open ``.env``) and reads
``name::$DATA`` as ``name`` itself, so ``Get-Content .env::$DATA`` read the key
file while every floor compared ``.env::$DATA``. An all-dot name (``.``,
``..``, ``...``) is left alone, and so is a named stream (``.env:alt``, a
different stream of the file). A prefixed path keeps its name literally,
because the prefix tells Windows not to drop anything.

Pure string work: no I/O, no globals, deterministic. The prefix rules run on
every platform; a POSIX path never starts with two slashes followed by ``?`` or
``.`` and a separator, and one that does would be read as unresolved (a card,
never a hole). The trailing-dot rule runs only on Windows, where it is what the
system does; on POSIX a name ending in a dot is a different file.
"""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Optional

__all__ = ["plain_spelling", "resolve_plain", "DeviceNamespacePath"]

# `\\?\` or `\\.\` (either separator, any mix): the device-namespace prefixes.
_DEVICE_PREFIX = re.compile(r"^[\\/]{2}[?.][\\/]")
# What may follow the prefix and still have a plain spelling.
_DRIVE = re.compile(r"^[A-Za-z]:(?:[\\/]|$)")
_UNC = re.compile(r"^UNC[\\/]([^\\/]+)[\\/]([^\\/]+)(.*)$", re.IGNORECASE | re.DOTALL)
# `name::$DATA` is the file's own data stream: the same bytes as `name`.
_DATA_STREAM = re.compile(r"::\$DATA(?=[\\/]|$)", re.IGNORECASE)
# Trailing dots and spaces of a name that has something else in it.
_TRAILING = re.compile(r"(?<=[^\\/. ])[. ]+(?=[\\/]|$)")


class DeviceNamespacePath(ValueError):
    """A device path with no plain spelling. The message is shown on a card."""


def plain_spelling(raw: str) -> Optional[str]:
    """*raw* without a ``\\\\?\\`` / ``\\\\.\\`` prefix, or None for a device path
    that has no drive-letter or UNC spelling. A path without the prefix keeps
    its separators; on Windows it loses what Windows drops (trailing dots and
    spaces, a ``::$DATA`` suffix -- see the module docstring)."""
    if not isinstance(raw, str):
        return raw
    m = _DEVICE_PREFIX.match(raw)
    if m is None:
        return _windows_opens(raw) if os.name == "nt" else raw
    rest = raw[m.end():]
    if _DRIVE.match(rest):
        return rest
    unc = _UNC.match(rest)
    if unc is not None:
        server, share, tail = unc.groups()
        return "\\\\" + server + "\\" + share + tail
    return None


def _windows_opens(raw: str) -> str:
    """The name Windows opens for *raw*: ``::$DATA`` and trailing dots and
    spaces dropped from each name; all-dot names kept."""
    return _TRAILING.sub("", _DATA_STREAM.sub("", raw))


def resolve_plain(p) -> Path:
    """``Path(plain_spelling(p)).resolve()``, spelled plainly on the way out too
    (``resolve()`` can hand a prefix back). Raises ``DeviceNamespacePath`` for a
    path with no plain spelling; other errors propagate as ``resolve()`` raises
    them."""
    raw = str(p)
    plain = plain_spelling(raw)
    if plain is None:
        raise DeviceNamespacePath(
            f"{raw!r} is a Windows device path, which cannot be checked against "
            "the protected folders")
    resolved = str(Path(plain).resolve())
    again = plain_spelling(resolved)
    if again is None:
        raise DeviceNamespacePath(
            f"{raw!r} leads to a Windows device path, which cannot be checked "
            "against the protected folders")
    return Path(again)
