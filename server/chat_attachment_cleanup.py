"""chat_attachment_cleanup -- the copies the chat keeps do not pile up (droppath D4).

A file dropped from outside the project is copied into
``<project>/.pinpals/chat-attachments/`` (server/routes/chat_attachments.py) and
the chat names the copy as ``@.pinpals/chat-attachments/<name>``. Two things
remove copies nobody needs any more:

* deleting a chat removes every copy that chat named and no other chat names
  (``remove_copies_of_deleted_chat``, called by POST /api/chats/delete);
* a copy that no chat names and that is older than 30 days is removed by
  ``sweep_stale_copies`` -- a dropped file that was never sent is kept for that
  long, so a draft does not lose its file. The sweep runs on the timer the
  server already has (the stats saver, ``server/outbound_stats.py``), at most
  once every ``SWEEP_EVERY_SEC``; no thread of its own.

A name read out of a chat is only ever used as ONE file inside the attachments
folder: it must be a name the save route could have written, and its real
location must sit directly in that folder, so a chat that says
``../../src/x`` removes nothing.
"""

import os
import re
import time

#: The folder the save route writes into. The same tuple as
#: server/routes/chat_attachments.py::ATTACH_PARTS, held here because the routes
#: package imports this module (a test holds the two equal).
ATTACH_PARTS = (".pinpals", "chat-attachments")
MAX_AGE_DAYS = 30
SWEEP_EVERY_SEC = 6 * 60 * 60
_NAMED = re.compile(r"\.pinpals/chat-attachments/([A-Za-z0-9_.\-]+)")
_last_sweep = {"at": None}


def copies_named_in(text):
    """Every attachment name a chat's text mentions."""
    return {name for name in _NAMED.findall(str(text or "")) if name.strip(".-") == name}


def _folder(project_root):
    return os.path.join(project_root, *ATTACH_PARTS) if project_root else None


def _named_by_chats(chats_dir):
    names = set()
    if not chats_dir or not os.path.isdir(chats_dir):
        return names
    for entry in os.listdir(chats_dir):
        # <chat>.chatsync.json is the sync log kept beside a chat (and left
        # behind when the chat is deleted); it is not a chat, so it names nothing.
        if not entry.endswith(".json") or entry.endswith(".chatsync.json"):
            continue
        try:
            with open(os.path.join(chats_dir, entry), "r", encoding="utf-8", errors="replace") as handle:
                names |= copies_named_in(handle.read())
        except OSError:
            continue
    return names


def _remove(folder, name):
    target = os.path.join(folder, name)
    if os.path.dirname(os.path.realpath(target)) != os.path.realpath(folder):
        return False
    if not os.path.isfile(target):
        return False
    try:
        os.remove(target)
        return True
    except OSError:
        return False


def read_chat_text(path):
    """A chat file's raw text, read before the chat is deleted; '' when unreadable."""
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            return handle.read()
    except OSError:
        return ""


def remove_copies_of_deleted_chat(chat_text, project_root, chats_dir):
    """Remove the copies a deleted chat named that no remaining chat names.

    Call AFTER the chat file is gone from ``chats_dir``. Returns how many were
    removed. Never raises: a chat delete never fails over its copies.
    """
    try:
        folder = _folder(project_root)
        if not folder or not os.path.isdir(folder):
            return 0
        orphans = copies_named_in(chat_text) - _named_by_chats(chats_dir)
        return sum(1 for name in sorted(orphans) if _remove(folder, name))
    except Exception as exc:                     # noqa: BLE001 - see docstring
        print("[Cleanup] Could not remove chat copies: %s" % exc)
        return 0


def sweep_stale_copies(project_root, chats_dir, now=None, max_age_days=MAX_AGE_DAYS):
    """Remove copies no chat names and older than ``max_age_days``. Returns the count."""
    folder = _folder(project_root)
    if not folder or not os.path.isdir(folder):
        return 0
    cutoff = (time.time() if now is None else now) - max_age_days * 24 * 60 * 60
    named = _named_by_chats(chats_dir)
    removed = 0
    for name in sorted(os.listdir(folder)):
        if name in named:
            continue
        try:
            if os.path.getmtime(os.path.join(folder, name)) >= cutoff:
                continue
        except OSError:
            continue
        if _remove(folder, name):
            removed += 1
    return removed


def _active():
    from server import workspace
    return workspace.get_active_project_root(), workspace.get_chats_dir()


def sweep_if_due(now=None):
    """The stats-timer hook: sweep the open project at most once per interval."""
    now = time.time() if now is None else now
    last = _last_sweep["at"]
    if last is not None and now - last < SWEEP_EVERY_SEC:
        return None
    _last_sweep["at"] = now
    project_root, chats_dir = _active()
    return sweep_stale_copies(project_root, chats_dir, now=now)
