"""Deleting a file the way Windows File Explorer does: to the Recycle Bin.

>>> A RECYCLE CALL THAT SUCCEEDS HAS NOT NECESSARILY RECYCLED ANYTHING. <<<

``SHFileOperationW`` with ``FOF_ALLOWUNDO`` means "keep undo information IF
POSSIBLE". When it is not possible -- the drive has no Recycle Bin, the bin is
turned off for that drive, the item is bigger than the bin, or the path is not
a full path -- Windows deletes the item for good and still returns 0. With the
silent flags this module must use (the server has no window to show a Windows
dialog in), nothing warns anyone. On the PC this was written on, drive C: had
its bin turned off (``NukeOnDelete = 1``), so every "recycle" there was a
permanent delete that reported success.

So this module decides BEFORE the call whether the bin can take the item
(``recycle_policy``), and the caller asks the person when it cannot. After the
call it checks that the bin actually grew; if it did not, the reply says the
item was deleted permanently instead of claiming it can be restored.

The call itself (Microsoft Learn, SHFILEOPSTRUCTW): ``wFunc = FO_DELETE``,
``fFlags = FOF_ALLOWUNDO | FOF_NO_UI`` to recycle (no ``FOF_ALLOWUNDO`` to
delete permanently), ``pFrom`` a FULLY QUALIFIED path ended by TWO NULs, and
never a ``\\\\?\\`` path -- "SHFileOperation fails on any path prefixed with
\\\\?\\". A nonzero return OR ``fAnyOperationsAborted`` means it did not
happen. Junctions inside a folder are removed as links; their targets stay.

``IFileOperation`` is Microsoft's newer API, but it is COM and wants a
single-threaded apartment; the server handles each request on its own thread,
and the standard library has no COM helper. ``SHFileOperationW`` works from
any thread and needs only ``ctypes``.

Only Windows can recycle here. Elsewhere ``recycle_policy`` answers "no", the
person is asked, and a permanent delete removes the item without following
links.
"""
import ctypes
import ntpath
import os
import shutil
import sys

WINDOWS = sys.platform == "win32"

FO_DELETE = 0x0003
FOF_SILENT = 0x0004
FOF_NOCONFIRMATION = 0x0010
FOF_ALLOWUNDO = 0x0040
FOF_NOCONFIRMMKDIR = 0x0200
FOF_NOERRORUI = 0x0400
FOF_NO_UI = FOF_SILENT | FOF_NOCONFIRMATION | FOF_NOERRORUI | FOF_NOCONFIRMMKDIR

DRIVE_REMOVABLE = 2
DRIVE_FIXED = 3
DRIVE_REMOTE = 4
DRIVE_CDROM = 5
DRIVE_RAMDISK = 6

_LONG = "\\\\?\\"
_LONG_UNC = "\\\\?\\UNC\\"


class SHFILEOPSTRUCTW(ctypes.Structure):
    # Natural alignment on 64-bit; shellapi.h packs it to 1 byte on 32-bit.
    _pack_ = 1 if ctypes.sizeof(ctypes.c_void_p) == 4 else 8
    _fields_ = [
        ("hwnd", ctypes.c_void_p),
        ("wFunc", ctypes.c_uint),
        ("pFrom", ctypes.c_wchar_p),
        ("pTo", ctypes.c_wchar_p),
        ("fFlags", ctypes.c_ushort),
        ("fAnyOperationsAborted", ctypes.c_int),
        ("hNameMappings", ctypes.c_void_p),
        ("lpszProgressTitle", ctypes.c_wchar_p),
    ]


class SHQUERYRBINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", ctypes.c_uint32),
        ("i64Size", ctypes.c_longlong),
        ("i64NumItems", ctypes.c_longlong),
    ]


# ------------------------------------------------------------------ the path

def shell_path(path):
    """The exact string Windows is handed: full, normalised, never ``\\\\?\\``.

    Raises ``ValueError`` for anything that is not a full path -- a relative
    path makes ``FOF_ALLOWUNDO`` a silent no-op (a permanent delete).
    """
    if path is None:
        raise ValueError("no path")
    p = os.fspath(path)
    if not p or "\0" in p:
        raise ValueError("empty path, or a NUL in it")
    if p.startswith(_LONG_UNC):
        p = "\\\\" + p[len(_LONG_UNC):]
    elif p.startswith(_LONG):
        p = p[len(_LONG):]
    drive, _ = ntpath.splitdrive(p)
    if not drive or not ntpath.isabs(p):
        raise ValueError("not a full path: %r" % p)
    return ntpath.normpath(p)


def build_operation(path, recycle):
    """The SHFILEOPSTRUCTW for one delete, and the buffer ``pFrom`` points at.

    The buffer must outlive the call: the structure only holds its address.
    """
    full = shell_path(path)
    # create_unicode_buffer adds one NUL after the text; the "\0" adds the
    # second, so the list of paths ends with two, as the API requires.
    buf = ctypes.create_unicode_buffer(full + "\0")
    op = SHFILEOPSTRUCTW()
    op.hwnd = None
    op.wFunc = FO_DELETE
    op.pFrom = ctypes.cast(buf, ctypes.c_wchar_p)
    op.pTo = None
    op.fFlags = FOF_NO_UI | (FOF_ALLOWUNDO if recycle else 0)
    op.fAnyOperationsAborted = 0
    return op, buf


def _shell_delete(path, recycle):
    """Run one delete through the shell. Returns (return code, aborted)."""
    if not WINDOWS:
        return _posix_delete(path)
    op, buf = build_operation(path, recycle)
    rc = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
    del buf
    return int(rc), bool(op.fAnyOperationsAborted)


def _posix_delete(path):
    """Permanent delete where there is no shell: links are removed, never followed."""
    try:
        if os.path.islink(path) or not os.path.isdir(path):
            os.unlink(path)
        else:
            shutil.rmtree(path)
        return 0, False
    except FileNotFoundError:
        return 2, False
    except PermissionError:
        return 5, False
    except OSError as exc:
        return int(getattr(exc, "errno", 0) or 1), False


# ------------------------------------------------------------------ what is there

def _is_link(entry_or_path):
    if isinstance(entry_or_path, os.DirEntry):
        entry = entry_or_path
        return entry.is_symlink() or bool(getattr(entry, "is_junction", lambda: False)())
    path = entry_or_path
    isjunction = getattr(os.path, "isjunction", lambda p: False)
    return os.path.islink(path) or isjunction(path)


def item_stats(path):
    """What deleting ``path`` would remove: files, folders, links, bytes.

    A link (symlink or junction) is counted as a link and never entered, so a
    count never reaches outside the item, and neither does the delete.
    """
    stats = {"files": 0, "folders": 0, "links": 0, "bytes": 0}
    if _is_link(path):
        stats["links"] = 1
        return stats
    if not os.path.isdir(path):
        stats["files"] = 1
        try:
            stats["bytes"] = os.path.getsize(path)
        except OSError:
            pass
        return stats
    pending = [path]
    while pending:
        folder = pending.pop()
        try:
            entries = list(os.scandir(folder))
        except OSError:
            continue
        for entry in entries:
            if _is_link(entry):
                stats["links"] += 1
            elif entry.is_dir(follow_symlinks=False):
                stats["folders"] += 1
                pending.append(entry.path)
            else:
                stats["files"] += 1
                try:
                    stats["bytes"] += entry.stat(follow_symlinks=False).st_size
                except OSError:
                    pass
    return stats


# ------------------------------------------------------------------ can the bin take it

def _volume_root(path):
    if not WINDOWS:
        return os.path.abspath(os.sep)
    buf = ctypes.create_unicode_buffer(1024)
    if ctypes.windll.kernel32.GetVolumePathNameW(shell_path(path), buf, len(buf)):
        return buf.value
    return ntpath.splitdrive(shell_path(path))[0] + "\\"


def _drive_type(root):
    return int(ctypes.windll.kernel32.GetDriveTypeW(root))


def _volume_settings(root):
    """This user's Recycle Bin settings for the volume ``root`` is on.

    ``{"nuke": True}`` is the "Don't move files to the Recycle Bin" box in the
    bin's properties; ``max_mb`` is its size limit. ``None`` = not recorded
    (Windows then uses its defaults, which keep the bin on).
    """
    import winreg
    buf = ctypes.create_unicode_buffer(128)
    if not ctypes.windll.kernel32.GetVolumeNameForVolumeMountPointW(root, buf, len(buf)):
        return {"nuke": None, "max_mb": None}
    name = buf.value  # \\?\Volume{guid}\
    guid = name[name.find("{"):name.find("}") + 1]
    key = r"Software\Microsoft\Windows\CurrentVersion\Explorer\BitBucket\Volume" + "\\" + guid
    out = {"nuke": None, "max_mb": None}
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as handle:
            for value, field in (("NukeOnDelete", "nuke"), ("MaxCapacity", "max_mb")):
                try:
                    data, _ = winreg.QueryValueEx(handle, value)
                    out[field] = bool(data) if field == "nuke" else int(data)
                except OSError:
                    pass
    except OSError:
        pass
    return out


def _policy_forbids_recycling():
    """The "Do not move deleted files to the Recycle Bin" group policy."""
    import winreg
    key = r"Software\Microsoft\Windows\CurrentVersion\Policies\Explorer"
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(hive, key) as handle:
                data, _ = winreg.QueryValueEx(handle, "NoRecycleFiles")
                if int(data):
                    return True
        except OSError:
            continue
    return False


def _drive_label(root):
    drive = ntpath.splitdrive(root)[0]
    return drive or root


def recycle_policy(path, size_bytes=None):
    """``(True, "")`` when the Recycle Bin can take ``path``; else
    ``(False, reason)`` with a reason a person can act on."""
    if not WINDOWS:
        return False, "This computer has no Recycle Bin HyperRelay can use."
    try:
        root = _volume_root(path)
    except ValueError:
        return False, "HyperRelay could not tell which drive this is on."
    label = _drive_label(root)
    kind = _drive_type(root)
    if kind == DRIVE_REMOTE:
        return False, "Items on a network drive (%s) do not go to the Recycle Bin." % label
    if kind == DRIVE_REMOVABLE:
        return False, "Items on a removable drive (%s) do not go to the Recycle Bin." % label
    if kind != DRIVE_FIXED:
        return False, "Drive %s has no Recycle Bin." % label
    if _policy_forbids_recycling():
        return False, "A Windows policy on this computer turns the Recycle Bin off."
    settings = _volume_settings(root)
    if settings.get("nuke"):
        return False, ("The Recycle Bin is turned off for drive %s on this computer. To turn it "
                       "on: right-click the Recycle Bin on the desktop, choose Properties, select "
                       "drive %s and pick Custom size." % (label, label))
    max_mb = settings.get("max_mb")
    if max_mb is not None and size_bytes is not None and size_bytes > max_mb * 1024 * 1024:
        return False, ("It is bigger than the Recycle Bin on drive %s can hold (%d MB)."
                       % (label, max_mb))
    return True, ""


def bin_count(root):
    """(items, bytes) in this user's Recycle Bin on ``root``, or None."""
    if not WINDOWS:
        return None
    info = SHQUERYRBINFO()
    info.cbSize = ctypes.sizeof(info)
    hr = ctypes.windll.shell32.SHQueryRecycleBinW(root, ctypes.byref(info))
    if hr != 0:
        return None
    return int(info.i64NumItems), int(info.i64Size)


# ------------------------------------------------------------------ the delete

_MISSING = {2, 3, 0x402}
_DENIED = {5, 0x78}
_IN_USE = {32, 33}
_TOO_LONG = {0x79, 0x7C, 0x81, 0xB7, 206}


def _failure(rc, aborted):
    if aborted:
        return "aborted", "Windows stopped before deleting it."
    if rc in _MISSING:
        return "missing", "It is no longer there."
    if rc in _IN_USE:
        return "in_use", "It is open in another program. Close it there and try again."
    if rc in _DENIED:
        return "denied", "Windows refused access to it."
    if rc in _TOO_LONG:
        return "too_long", "Its path is too long for Windows to delete it from here."
    return "failed", "Windows could not delete it (error 0x%X)." % rc


def delete(path, recycle):
    """Delete ``path`` (already checked to be inside the project).

    Returns a dict: ``ok``, ``deleted``, ``recycled``, ``code`` / ``message``
    when it did not happen, ``reason`` when the bin could not take it, and
    ``warning`` when Windows deleted it for good although the bin was asked.
    """
    full = shell_path(path)
    if not os.path.lexists(full):
        return {"ok": False, "deleted": False, "recycled": False,
                "code": "missing", "message": "It is no longer there."}
    root = before = None
    if recycle:
        stats = item_stats(full)
        can, reason = recycle_policy(full, stats["bytes"])
        if not can:
            return {"ok": False, "deleted": False, "recycled": False,
                    "code": "not_recycled", "message": reason, "reason": reason}
        root = _volume_root(full)
        before = bin_count(root)
    rc, aborted = _shell_delete(full, recycle)
    gone = not os.path.lexists(full)
    if rc != 0 or aborted or not gone:
        code, message = _failure(rc, aborted)
        if rc == 0 and not aborted:
            code, message = "failed", "Windows reported success, but it is still there."
        return {"ok": False, "deleted": gone, "recycled": False, "code": code, "message": message}
    if not recycle:
        return {"ok": True, "deleted": True, "recycled": False}
    after = bin_count(root)
    if before is not None and after is not None and after[0] <= before[0] and after[1] <= before[1]:
        return {"ok": True, "deleted": True, "recycled": False,
                "warning": "Windows deleted it permanently -- it did not go to the Recycle Bin."}
    return {"ok": True, "deleted": True, "recycled": True}
