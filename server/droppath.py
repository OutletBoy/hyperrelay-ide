"""droppath -- a file is linked where it lives, not copied.

Plan: docs/PLANS/done/ide-phone/2026-09-22-droppath-a-file-is-linked-where-it-lives-not-copied.md

The browser never tells the page where a DROPPED file lives, but the IDE's
server runs on the same computer and can look up any path a person types or
pastes. This module is the server's half of that:

* ``check_path`` -- D1: is this full path a real file? The chat box asks it
  before a pasted or typed path becomes a mention chip; a missing path stays
  text. A path inside the open project comes back as its project path, so the
  chip behaves exactly like one picked from the @ list.
* ``find_project_duplicate`` -- D2: a dropped file that is already in the open
  project (same name, same size, same content) is linked, not copied.
* ``too_big_to_copy`` -- D3: the advice given when a drop is over 10 MB.

D5 (a mention outside the open project refused when the request came from the
phone) was REMOVED by phoneparity on 2026-09-23, on the LA's word: "phone mode
should have no restrictions, it should act just like the desktop mode." A path
typed on the phone is checked and linked exactly as one typed at the PC. A
model's own file tools are governed by the tool permission system, not by this
module, on both.
"""

import hashlib
import ntpath
import os
import re

from server.pathguard import is_within

NOT_A_FULL_PATH = "That is not a full path (it should start with a drive or a slash)."

#: Folders the duplicate search never walks: the same set the file list skips
#: (server/routes/files.py::list_project_files), which includes .pinpals, so a
#: chat copy is never mistaken for the project's own file.
_SKIP_DIRS = {".git", "__pycache__", "node_modules", ".venv", "venv",
              ".hyperrelay", ".pinpals", "dist", "build", ".idea", ".vscode"}
#: A project so large the walk would stall the drop is treated as no match.
_MAX_WALK_FILES = 50000
_MB = 1024 * 1024

_DRIVE = re.compile(r"^[A-Za-z]:[\\/]")


def clean_raw(raw):
    """What a person pasted, minus the wrapping: spaces, quotes, a leading @."""
    text = str(raw or "").strip()
    if text.startswith("@"):
        text = text[1:]
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "\"'":
        text = text[1:-1]
    return text.strip()


def is_full_path(text):
    """A drive (``D:\\``), a network share (``\\\\host``) or a POSIX root (``/``)."""
    return bool(_DRIVE.match(text) or text.startswith("\\\\") or text.startswith("/"))


def _normalise(text):
    if _DRIVE.match(text) or text.startswith("\\\\"):
        return ntpath.normpath(text)
    return os.path.normpath(text)


def is_inside(path, project_root):
    """True when ``path`` resolves to the project folder or below it.

    Delegates to ``server.pathguard.is_within`` -- the shared containment
    check, so a comparison here is never by string prefix (ADR: pathguard
    enumeration, tests/test_pathguard.py).
    """
    return is_within(project_root, path)


def _project_path(path, project_root):
    return os.path.relpath(os.path.realpath(path), os.path.realpath(project_root)).replace(os.sep, "/")


def check_path(raw, project_root):
    """D1. One pasted or typed path -> what the chat box should do with it.

    ``{"ok": True, "exists": bool, "link", "label", "inside"}`` for a full path;
    ``{"ok": False, "error"}`` for text that is not a full path. The same
    answer on the phone as at the PC.
    """
    text = clean_raw(raw)
    if not text or not is_full_path(text):
        return {"ok": False, "error": NOT_A_FULL_PATH}
    path = _normalise(text)
    inside = is_inside(path, project_root)
    exists = os.path.isfile(path)
    link = _project_path(path, project_root) if (inside and exists) else path
    return {"ok": True, "exists": exists, "link": link,
            "label": ntpath.basename(path) or path, "inside": inside}


def find_project_duplicate(project_root, filename, data):
    """D2. The project path of a file with this name, size and content, or None."""
    if not project_root or not os.path.isdir(project_root) or not data:
        return None
    name = os.path.normcase(re.split(r"[\\/]", str(filename or ""))[-1])
    if not name:
        return None
    size = len(data)
    digest = None
    seen = 0
    for root, dirs, files in os.walk(project_root):
        dirs[:] = [d for d in dirs if d not in _SKIP_DIRS]
        for candidate in files:
            seen += 1
            if seen > _MAX_WALK_FILES:
                return None
            if os.path.normcase(candidate) != name:
                continue
            full = os.path.join(root, candidate)
            try:
                if os.path.getsize(full) != size:
                    continue
                if digest is None:
                    digest = hashlib.sha256(data).digest()
                with open(full, "rb") as handle:
                    if hashlib.sha256(handle.read()).digest() != digest:
                        continue
            except OSError:
                continue
            return _project_path(full, project_root)
    return None


def too_big_to_copy(size_bytes):
    """D3. The advice for a drop over the copy limit."""
    return "Too big to copy (%.1f MB). Paste its path instead to link it." % (size_bytes / _MB)
