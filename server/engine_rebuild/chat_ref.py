"""chat_ref.py -- which chat a piece of work belongs to: its uuid in its chats folder.

toolsfirst S3, review round fix-1. Plan:
docs/PLANS/ide-product/2026-12-02-toolsfirst-the-ides-tools-work-like-claude-codes.md
("S3 bgrun", the S3 review round row). Guide: docs/Master-Project-Guide/rebuild/backend/bg-tasks.md.

A chat FILE NAME is not an identity: the person names chats, two projects can
each have a "main.json", and a rename changes the name while the chat stays the
same. Background tasks and todo lists are therefore keyed by the chat's
``chat_uuid`` (minted into the chat file, ``server/core/chat_io.py``) PLUS its
chats folder (one per project). The current file name is looked up from the
uuid only when it is needed -- an end note, a chatsync event -- so a rename
needs no move.

- ``ref_of(chats_dir, name)`` -- the chat file *name* in *chats_dir* as a
  ``ChatRef``; None when the file is missing, not a plain name, or carries no
  uuid yet.
- ``current_name(chats_dir, uuid, hint)`` -- the file that carries *uuid* now:
  *hint* first (one small read), then a scan of the folder.
- ``same_folder(a, b)`` -- two spellings of one chats folder compare equal.
"""
from __future__ import annotations

import dataclasses
import logging
import os
import re
from pathlib import Path
from typing import Optional

_log = logging.getLogger(__name__)

__all__ = ["ChatRef", "current_name", "folder_key", "ref_of", "same_folder", "uuid_of"]

#: The first bytes of a chat file read to find its uuid (the envelope writes it first).
_PREFIX_BYTES = 4096
_UUID_FIRST = re.compile(rb'^\s*\{\s*"chat_uuid"\s*:\s*"([^"\\]{1,200})"')


@dataclasses.dataclass(frozen=True)
class ChatRef:
    """One chat: its chats folder, its uuid, and the file name it had when it
    was looked up (``""`` when only the uuid is known, e.g. after a delete)."""

    chats_dir: str
    uuid: str
    name: str = ""

    @property
    def folder(self) -> str:
        return folder_key(self.chats_dir)


def folder_key(chats_dir) -> str:
    """One spelling per chats folder (absolute, case-folded where the OS folds)."""
    return os.path.normcase(os.path.abspath(str(chats_dir))) if chats_dir else ""


def same_folder(a, b) -> bool:
    return bool(a) and bool(b) and folder_key(a) == folder_key(b)


def _plain_name(name) -> Optional[str]:
    if not isinstance(name, str) or not name or os.path.basename(name) != name:
        return None
    if name.startswith(".") or ":" in name or not name.endswith(".json"):
        return None
    return name


def uuid_of(path) -> Optional[str]:
    """The chat_uuid of the chat file *path*; None when it has none or cannot
    be read. Reads only the first bytes when the envelope starts with it."""
    try:
        with open(path, "rb") as fh:
            head = fh.read(_PREFIX_BYTES)
    except OSError:
        return None
    found = _UUID_FIRST.match(head)
    if found:
        try:
            return found.group(1).decode("utf-8")
        except UnicodeDecodeError:
            return None
    if head.lstrip()[:1] != b"{":
        return None                                    # a bare chat: no uuid yet
    from server.core.chat_io import load_chat_messages
    return load_chat_messages(path)[0]


def ref_of(chats_dir, name) -> Optional[ChatRef]:
    """The chat file *name* in *chats_dir*, or None (no such plain file, or
    no uuid yet)."""
    plain = _plain_name(name)
    if not chats_dir or plain is None:
        return None
    uid = uuid_of(Path(chats_dir) / plain)
    return ChatRef(str(chats_dir), uid, plain) if uid else None


def current_name(chats_dir, chat_uuid, hint: str = "") -> Optional[str]:
    """The file in *chats_dir* that carries *chat_uuid* now, or None (the chat
    was deleted, or the folder is unknown). *hint*, the last known name, is
    tried first."""
    if not chats_dir or not chat_uuid:
        return None
    folder = Path(chats_dir)
    plain = _plain_name(hint)
    if plain and uuid_of(folder / plain) == chat_uuid:
        return plain
    try:
        names = sorted(p.name for p in folder.glob("*.json") if p.is_file())
    except OSError:
        _log.warning("the chats folder could not be listed", exc_info=True)
        return None
    for candidate in names:
        if candidate != plain and _plain_name(candidate) and uuid_of(folder / candidate) == chat_uuid:
            return candidate
    return None
