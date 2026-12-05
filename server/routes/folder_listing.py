"""folder_listing.py -- what the folder sheet may list, open and make (phonefolder).

The path rules (``path_refusal``), the per-drive time limit (``run_keyed``),
the drive and quick-access lists, one folder's listing (folders first, then the
files, which the sheet shows dimmed) and the new-folder name rules.
server/routes/project_folders.py answers the routes; this module never reads a
request. Guide: docs/Master-Project-Guide/rebuild/frontend/phone-shell.md.

A SLOW DRIVE NEVER HOLDS THE SHEET. Every touch of the disk runs in a worker
thread with a time limit; one drive (or share) never has more than one thread
stuck on it (``run_keyed``), and a drive that does not answer is shown as
"Not responding" instead of failing the whole list.
"""

import os
import stat
import sys
import threading
import time

GONE = "That folder is gone. Pick another."
NO_ACCESS = "This PC won't let the IDE read that folder."
NOT_FOLDER = "That isn't a folder."
NETWORK = "Network folders can't be opened from another device."
NOT_FULL = "That path isn't a full folder path."
TOO_SLOW = "That folder took too long to answer."
NOT_READY = "That drive isn't ready. Put the disc in or reconnect the drive, then try again."
BAD_NAME = 'A folder name can\'t be empty, be . or .., end in a dot, or use \\ / : * ? " < > |.'
LONG_NAME = "That name is too long. Use 255 characters or fewer."
RESERVED_NAME = "Windows keeps that name for itself. Pick another."
NAME_TAKEN = "There's already something with that name here."
NO_MAKE = "This PC won't let the IDE make a folder there."

#: The longest path Windows takes (the extended-length limit); longer is refused.
MAX_PATH_CHARS = 32767
MAX_NAME_CHARS = 255
#: Each drive, share or folder that has not answered by then is "Not responding".
LIST_LIMIT_S = 3.0
LIST_CAP = 500
#: How many links deep a link's own text is read before it is, in doubt, a network place.
LINK_DEPTH = 8
DRIVE_NO_ROOT = 1
DRIVE_REMOTE = 4
_WIN = sys.platform == "win32"
_BAD_CHARS = set('\\/:*?"<>|')
_RESERVED = {"CON", "PRN", "AUX", "NUL"} | {"COM%d" % n for n in range(1, 10)} | {"LPT%d" % n for n in range(1, 10)}
#: Windows' own ids for the quick-access places (SHGetKnownFolderPath).
_KNOWN = (("Desktop", "B4BFCC3A-DB2C-424C-B029-7FE99A87C641"),
          ("Documents", "FDD39AD0-238F-46AF-ADB4-6C85480369C7"),
          ("Downloads", "374DE290-123F-4565-9164-39C4925E467B"))

# The seams the tests replace.
_scandir = os.scandir
_realpath = os.path.realpath
_isdir = os.path.isdir
_mkdir = os.mkdir
_readlink = os.readlink


def _islink(path):
    """A symlink or junction, read from the link itself (lstat), never its target."""
    return os.path.islink(path) or getattr(os.path, "isjunction", lambda _p: False)(path)


class FolderRefused(Exception):
    def __init__(self, status, words):
        super().__init__(words)
        self.status = status
        self.words = words


# --- the per-drive time limit ---

_held = {}                      # drive key -> the thread last started for it
_held_lock = threading.Lock()


def drive_key(path):
    """The drive (or share) a path lives on: the unit one stuck thread is kept to."""
    norm = os.path.normcase(os.path.normpath(str(path or "")))
    drive = os.path.splitdrive(norm)[0]
    if drive:
        return drive
    parts = [p for p in norm.split(os.sep) if p]
    return os.sep + os.sep.join(parts[:2])


def run_keyed(jobs, limit_s):
    """Run ``[(key, work), ...]`` under one shared time limit, one thread per key.

    -> ``[("ok", value) | ("error", exc) | ("slow", None), ...]`` in job order.
    A key whose previous thread is still running (a dead drive) is waited for
    inside the same limit; if it is still stuck the job answers "slow" and NO new
    thread is started, so typing in the search box never piles threads on a drive.
    """
    deadline = time.monotonic() + limit_s
    groups = {}
    for index, (key, work) in enumerate(jobs):
        groups.setdefault(key, []).append((index, work))
    started, deferred = [], []

    def start(key, items):
        box = {}

        def run():
            try:
                for index, work in items:
                    try:
                        box[index] = ("ok", work())
                    except BaseException as exc:    # noqa: BLE001 -- carried to the caller
                        box[index] = ("error", exc)
            finally:
                # only a stuck thread is worth remembering: a finished one leaves
                # no entry, so distinct paths from the phone never pile up
                with _held_lock:
                    if _held.get(key) is threading.current_thread():
                        del _held[key]
        thread = threading.Thread(target=run, name="folder-sheet " + key, daemon=True)
        _held[key] = thread
        thread.start()
        started.append((thread, box))

    for key, items in groups.items():
        with _held_lock:
            held = _held.get(key)
            if held is not None and held.is_alive():
                deferred.append((key, items, held))
            else:
                start(key, items)
    for key, items, held in deferred:
        while True:                 # the drive may pass to another request's thread
            held.join(max(0.0, deadline - time.monotonic()))
            with _held_lock:
                current = _held.get(key)
                if current is None or not current.is_alive():
                    start(key, items)
                    break
            if time.monotonic() >= deadline:
                break
            held = current
    out = [("slow", None)] * len(jobs)
    for thread, box in started:
        thread.join(max(0.0, deadline - time.monotonic()))
        for index, answer in dict(box).items():
            out[index] = answer
    return out


def timed(work, key, limit_s=None):
    """One job under the per-drive limit: its value, its exception, or 504."""
    kind, value = run_keyed([(key, work)], LIST_LIMIT_S if limit_s is None else limit_s)[0]
    if kind == "slow":
        raise FolderRefused(504, TOO_SLOW)
    if kind == "error":
        raise value
    return value


# --- the path rules ---

def _drive_type(root):
    """Windows' GetDriveTypeW for ``X:\\`` (1 = no such drive, 4 = a network drive)."""
    import ctypes
    return int(ctypes.windll.kernel32.GetDriveTypeW(str(root)))


def _is_network(raw, norm):
    if raw.startswith(("\\\\", "//")) or norm.startswith(("\\\\", "//")):
        return True
    if _WIN:
        drive = os.path.splitdrive(norm)[0]
        if drive.startswith(("\\\\", "//")):
            return True
        if len(drive) == 2 and drive[1] == ":":
            try:
                return _drive_type(drive.upper() + "\\") == DRIVE_REMOTE
            except Exception:
                # in doubt, a network folder: another device is refused it, and
                # at the PC a link to it is shown as a network row, never followed
                return True
    return False


def _resolved(norm):
    """The whole path with every link in it followed (``\\\\?\\`` taken off a local one)."""
    real = str(_realpath(norm))
    if real.startswith("\\\\?\\") and not real[4:].upper().startswith("UNC\\"):
        real = real[4:]
    return real


def _link_text(path):
    """Where the link (or junction) at ``path`` leads, as its own text says -- the
    target is never touched -- or None when ``path`` is not a readable link."""
    try:
        if not _islink(path):
            return None
        target = str(_readlink(path))
    except (OSError, ValueError):
        return None
    for prefix in ("\\\\?\\", "\\??\\"):
        if target.startswith(prefix):
            rest = target[len(prefix):]
            target = "\\\\" + rest[4:] if rest.upper().startswith("UNC\\") else rest
            break
    if not os.path.isabs(target) and not target.startswith(("\\\\", "//")):
        target = os.path.join(os.path.dirname(os.path.normpath(path)), target)
    return target


def _share_behind(path):
    """The network place the link at ``path`` leads to, read link by link from
    each link's own text (at most LINK_DEPTH deep), or None. Past the limit the
    chain is, in doubt, a network place (never followed); a chain that comes
    back to a link already read never reaches a share."""
    seen = set()
    current = path
    for _ in range(LINK_DEPTH):
        target = _link_text(current)
        if target is None:
            return None
        if _is_network(target, os.path.normpath(target)):
            return target
        key = os.path.normcase(os.path.normpath(target))
        if key in seen:
            return None
        seen.add(key)
        current = target
    return current if _link_text(current) is not None else None


def network_link_target(path):
    """The network place a link somewhere in ``path`` leads to, or None.

    Walked from the drive down, each part's links read from their own text, and stopped
    at the first link to a share -- so nothing behind it is ever touched (a
    sleeping share would hold the drive's thread for tens of seconds)."""
    norm = os.path.normpath(str(path or ""))
    drive, rest = os.path.splitdrive(norm)
    if drive.startswith(("\\\\", "//")):
        return None                 # the path itself names a share: the text rule's case
    current = drive + os.sep if drive else os.sep
    for part in [p for p in rest.split(os.sep) if p]:     # normpath used os.sep throughout
        current = os.path.join(current, part)
        target = _share_behind(current)
        if target is not None:
            return target
    return None


def _drive_not_ready(norm):
    if not _WIN:
        return False
    drive = os.path.splitdrive(norm)[0]
    if len(drive) != 2 or drive[1] != ":" or _isdir(drive + "\\"):
        return False
    try:
        return _drive_type(drive.upper() + "\\") > DRIVE_NO_ROOT
    except Exception:
        return False


def path_refusal(raw, remote):
    """``(status, words)`` when ``raw`` may not be listed or opened, else None.

    Every caller: a str, absolute (with a drive on Windows), no NUL, no ``..``
    part, at most 32,767 characters, an existing folder. A request not from the
    PC also may not name a network folder (UNC, ``\\\\?\\``, ``\\\\.\\``, a mapped
    network drive) -- judged on the text AND on the path with every link in it
    followed -- which would make the PC connect out on the phone's word.
    ``~``, ``%VAR%`` and ``$VAR`` are never expanded: such a path is not absolute.
    """
    if not isinstance(raw, str) or not raw or len(raw) > MAX_PATH_CHARS or "\x00" in raw:
        return 400, NOT_FULL
    norm = os.path.normpath(raw)
    if remote and _is_network(raw, norm):
        return 400, NETWORK
    if ".." in raw.replace("\\", "/").split("/"):
        return 400, NOT_FULL
    if not os.path.isabs(raw) or (_WIN and not os.path.splitdrive(norm)[0]):
        return 400, NOT_FULL
    if remote:
        if network_link_target(norm) is not None:     # read from the links' text: the share is never touched
            return 400, NETWORK
        real = _resolved(norm)
        if _is_network(real, real):
            return 400, NETWORK
    if not os.path.exists(norm):
        return (503, NOT_READY) if _drive_not_ready(norm) else (404, GONE)
    if not _isdir(norm):
        return 400, NOT_FOLDER
    return None


def opened_path(raw):
    """The folder a remote open switches to: a link (or junction) opens its target."""
    norm = os.path.normpath(raw)
    if os.path.islink(norm) or getattr(os.path, "isjunction", lambda _p: False)(norm):
        return _resolved(norm)
    return raw


# --- the drives and the quick-access places ---

def _list_drive_roots():
    lister = getattr(os, "listdrives", None)
    return list(lister()) if lister else ["%s:\\" % c for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ"]


def _volume_label(root):
    import ctypes
    name = ctypes.create_unicode_buffer(261)
    ok = ctypes.windll.kernel32.GetVolumeInformationW(str(root), name, 261, None, None, None, None, 0)
    return name.value if ok else ""


def _probe_drive(root):
    """(ready, label) for one drive root; runs in the drive's own worker thread."""
    if not _isdir(root):
        return False, ""
    try:
        return True, _volume_label(root)
    except Exception:
        return True, ""


def drive_rows(remote, limit_s=None):
    """The drives, each ``state`` ok / not-ready / not-responding; None off Windows.

    A network drive is left out for a request not from the PC. Each drive is
    probed in its own thread under one shared limit: a dead one is shown as not
    responding, never a hang or a 504 for the whole list.
    """
    if not _WIN:
        return None
    roots = []
    for root in _list_drive_roots():
        root = root.upper()
        try:
            kind = _drive_type(root)
        except Exception:
            kind = 0 if not remote else DRIVE_REMOTE
        if kind == DRIVE_NO_ROOT or (remote and kind == DRIVE_REMOTE):
            continue
        roots.append(root)
    answers = run_keyed([(drive_key(r), (lambda r=r: _probe_drive(r))) for r in roots],
                        LIST_LIMIT_S if limit_s is None else limit_s)
    rows = []
    for root, (kind, value) in zip(roots, answers):
        if kind == "ok":
            ready, label = value
            state = "ok" if ready else "not-ready"
        else:
            state, label = ("not-responding" if kind == "slow" else "not-ready"), ""
        rows.append({"name": root, "path": root, "link": False, "kind": "drive",
                     "label": label, "state": state})
    return rows


def _known_folder(guid):
    """Windows' own path for a known folder (Desktop may live in OneDrive), or None."""
    if not _WIN:
        return None
    import ctypes
    import uuid
    out = ctypes.c_wchar_p()
    key = ctypes.create_string_buffer(uuid.UUID(guid).bytes_le, 16)
    try:
        if ctypes.windll.shell32.SHGetKnownFolderPath(key, 0, None, ctypes.byref(out)) != 0:
            return None
        return out.value
    finally:
        if out:
            ctypes.windll.ole32.CoTaskMemFree(out)


def place_rows(remote, limit_s=None):
    """Desktop, Documents and Downloads, where each exists (a network one is left
    out for a request not from the PC)."""
    home = os.path.expanduser("~")
    named = []
    for name, guid in _KNOWN:
        try:
            path = _known_folder(guid)
        except Exception:
            path = None
        named.append((name, path or os.path.join(home, name)))

    def check(path):
        norm = os.path.normpath(path)
        if remote and (_is_network(path, norm) or _is_network(_resolved(norm), _resolved(norm))):
            return False
        return _isdir(norm)
    answers = run_keyed([(drive_key(p), (lambda p=p: check(p))) for _n, p in named],
                        LIST_LIMIT_S if limit_s is None else limit_s)
    return [{"name": name, "path": os.path.normpath(path), "kind": "place", "place": name.lower()}
            for (name, path), (kind, ok) in zip(named, answers) if kind == "ok" and ok]


# --- one folder's listing ---

def _is_hidden(entry):
    if entry.name.startswith("."):
        return True
    if _WIN:
        attrs = getattr(entry.stat(follow_symlinks=False), "st_file_attributes", 0)
        return bool(attrs & stat.FILE_ATTRIBUTE_HIDDEN)
    return False


def _modified(entry):
    for follow in (True, False):
        try:
            return entry.stat(follow_symlinks=follow).st_mtime
        except (OSError, ValueError):
            continue
    return None


def _share_link_is_dir(entry):
    """A link to a share is a folder when the link itself says so (a junction, or
    the directory flag on the link); its target is never asked."""
    junction = getattr(entry, "is_junction", None)
    if junction and junction():
        return True
    attrs = getattr(entry.stat(follow_symlinks=False), "st_file_attributes", None)
    return True if attrs is None else bool(attrs & stat.FILE_ATTRIBUTE_DIRECTORY)


def read_folder(path, hidden, filt, remote=False):
    """``(folders, files)`` one level under ``path``; an entry that will not stat is skipped.

    A link whose own text leads to a share is never followed: for a request not
    from the PC it is left out (the PC never connects out on the phone's word);
    at the PC it is a ``network`` link row with no date, so a sleeping share
    never holds the listing or the drive's thread."""
    needle = filt.casefold()
    folders, files = [], []
    with _scandir(path) as entries:
        for entry in entries:
            try:
                junction = getattr(entry, "is_junction", None)
                link = bool(entry.is_symlink() or (junction() if junction else False))
                network = link and _share_behind(entry.path) is not None
                if network and remote:
                    continue
                is_dir = _share_link_is_dir(entry) if network else entry.is_dir()
                if not hidden and _is_hidden(entry):
                    continue
                if needle and needle not in entry.name.casefold():
                    continue
            except OSError:
                continue
            row = {"name": entry.name, "path": os.path.join(path, entry.name), "link": link,
                   "modified": None if network else _modified(entry)}
            if network:
                row["network"] = True
            (folders if is_dir else files).append(row)
    return folders, files


def sort_rows(rows, by):
    """By name (case-insensitive) or by date modified, newest first (no date last)."""
    rows.sort(key=lambda r: r["name"].casefold())
    if by == "modified":
        rows.sort(key=lambda r: -(r.get("modified") or float("-inf")))
    return rows


def read_error(exc):
    """The (status, words) a listing error answers."""
    if isinstance(exc, FileNotFoundError):
        return 404, GONE
    if isinstance(exc, NotADirectoryError):
        return 400, NOT_FOLDER
    if getattr(exc, "winerror", None) == 21 or getattr(exc, "errno", None) == 123:
        return 503, NOT_READY       # ERROR_NOT_READY / ENOMEDIUM: no disc in the drive
    return 403, NO_ACCESS


# --- the new-folder name rules ---

def name_refusal(name):
    """``(status, words)`` when ``name`` cannot be a new folder's name, else None.

    The name is taken as given after its outer spaces are trimmed (as Windows
    trims them); it is one name, never a path.
    """
    if not isinstance(name, str):
        return 400, BAD_NAME
    name = name.strip()
    if not name or name in (".", "..") or name.endswith(".") or any(c in _BAD_CHARS or ord(c) < 32 for c in name):
        return 400, BAD_NAME
    if len(name) > MAX_NAME_CHARS:
        return 400, LONG_NAME
    if name.split(".", 1)[0].rstrip().upper() in _RESERVED:
        return 400, RESERVED_NAME
    return None


def make_folder(parent, name):
    """Make ``name`` inside ``parent`` (already checked); -> the new folder's path."""
    target = os.path.join(os.path.normpath(parent), name.strip())
    if os.path.lexists(target):
        raise FolderRefused(409, NAME_TAKEN)
    try:
        _mkdir(target)
    except FileExistsError:
        raise FolderRefused(409, NAME_TAKEN)
    except OSError as exc:
        status, words = read_error(exc)
        raise FolderRefused(status, NO_MAKE if status == 403 else words)
    return target
