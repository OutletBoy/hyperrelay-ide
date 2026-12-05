"""edit_log_store_record -- one EditLog record for a tool that rewrites a store file whole.

``role_write`` (roles.json) and ``makeup_write`` (a profile's soul or dreams file, and a
personality file of the persona library) save through their own stores rather than through the staging area,
so neither produces the FileEditRecord a file tool gets for free. ``record_store_edit``
writes that record after a successful save, so the turn's Undo (the revert preview and
``revert_last``) restores the file -- or removes it, when the save created it.

Moved unchanged from ``RoleWriteTool._record_edit_log`` (aimakeup part c, C5): one
helper, no copy. A record that cannot be written is logged and the save stands.
Guide: docs/Master-Project-Guide/rebuild/backend/edit-log.md
"""
from __future__ import annotations

import logging
import os
import uuid
from datetime import datetime, timezone
from typing import Any

__all__ = ["record_store_edit"]

logger = logging.getLogger(__name__)


def record_store_edit(ctx: Any, path: str, pre_content: str,
                      post_content: str | None = None, *, operation: str = "edit") -> None:
    """Record *path*'s change in the EditLog for revert support.

    *pre_content* is the file's text read just before the save ("" when the file did
    not exist, which makes the record ``is_create``). *post_content*, when given, is the
    text the save wrote, hashed as is: a re-read after the save's lock is released may
    already hold a second writer's text, and the undo's drift check would then pass over
    that writer's change. None re-reads the file (role_write's call). *operation* is
    "delete" when the save removed the file (makeup_write's delete_personality, persona
    c1): the Undo writes *pre_content* back. Never raises.
    """
    from server.engine_rebuild.edit_log import (
        FileEditRecord, compute_content_hash, get_default_edit_log, newline_view,
    )
    from server.engine_rebuild.portable_revert_path import (
        to_stored, current_root_and_uuid,
    )

    name = os.path.basename(path)
    if post_content is None:
        post_content = _read_post(path)

    try:
        _root, _puid = current_root_and_uuid()
        _stored, _portable = to_stored(os.path.abspath(path), _root)
        record = FileEditRecord(
            edit_id=uuid.uuid4().hex,
            session_id=ctx.session_id or "",
            timestamp_iso=datetime.now(timezone.utc).isoformat(),
            path=_stored,
            path_portable=_portable,
            origin_project=None if _portable else (_puid or None),
            operation=operation,
            pre_content=pre_content,
            pre_content_hash=compute_content_hash(pre_content),
            post_content_hash=compute_content_hash(newline_view(post_content)),
            is_create=not bool(pre_content),
            tool_use_id=ctx.tool_use_id,
        )
        log = get_default_edit_log()
        log.record(record)
        logger.info(
            "Recorded EditLog entry for %s session=%s path=%s is_create=%s",
            name, ctx.session_id, os.path.abspath(path), not bool(pre_content),
        )
    except Exception as exc:
        logger.error("EditLog record failed for %s: %s", name, exc, exc_info=True)


def _read_post(path: str) -> str:
    """The file's text right after the save, "" when it cannot be read (logged)."""
    try:
        if os.path.isfile(path):
            with open(path, "rb") as fh:
                return fh.read().decode("utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        logger.error("EditLog post_content read failed for %s: %s", path, exc)
    return ""
