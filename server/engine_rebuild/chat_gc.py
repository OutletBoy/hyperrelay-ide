"""server/engine_rebuild/chat_gc.py -- Reference-complete teardown of a deleted
chat's Track-3 revert artifacts (EditLog session + attributed .fork-backup
sidecars) and in-memory auto-mode state (auto_walls.clear_session), scoped
strictly to one immutable chat_uuid.

Track-3 S7a. DATA-LOSS tier: the bright line is "never GC something still
referenced." Scoping by chat_uuid is the reference-completeness guarantee --
records are partitioned by session_id (= chat_uuid) and forks mint their OWN
chat_uuid, so a parent teardown can never reach a fork's records/sidecars.

CALLER CONTRACT: the caller has already removed the chat CONTENT file and MUST
hold the chat lock for the duration (G2 quiescence -- no race with a live
writer). This function does NOT acquire the chat lock (the caller's span must
cover the content removal too); EditLog.reset_session takes EditLog's own lock.
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Optional

from server.engine_rebuild.edit_log import EditLog, get_default_edit_log

_log = logging.getLogger(__name__)


def gc_deleted_chat(
    chat_uuid: Optional[str],
    *,
    chats_dir: str,
    edit_log: Optional[EditLog] = None,
) -> dict:
    """GC a deleted chat's EditLog session, auto-mode state, and .fork-backup sidecars.

    Scoped to *chat_uuid*. When *chat_uuid* is None (pre-mint bare chat), the
    EditLog purge and auto-mode clear are no-ops and no sidecars are attributable --
    the S7b orphan sweep reclaims any legacy timestamp-only sidecars. Returns counts.
    """
    log = edit_log if edit_log is not None else get_default_edit_log()
    result = {"editlog_purged": False, "sidecars_removed": 0}

    if not chat_uuid:
        return result

    # (1) EditLog: reset_session clears records + unlinks the session file,
    #     idempotent and graceful on a missing file.
    log.reset_session(chat_uuid)
    result["editlog_purged"] = True

    # (1b) Auto-mode pause counters and Recently Blocked state for this chat (realauto-a2 J5).
    from server.engine_rebuild.confinement import auto_walls
    auto_walls.clear_session(chat_uuid)

    # (1c) readfresh F6: what the AI read in this chat goes with it.
    from server.engine_rebuild.session_read_tracker import get_default_tracker
    get_default_tracker().reset_session(chat_uuid)

    # (2) Sidecars: exact prefix-glob `.fork-backup-<chat_uuid>-*` -- NEVER an
    #     rsplit on '-' (the uuid/timestamp boundary is not split-safe). A
    #     sibling uuid sharing a leading run is prefix-disjoint and untouched.
    removed = 0
    prefix = f".fork-backup-{chat_uuid}-"
    base = Path(chats_dir)
    try:
        for sc in base.glob(f"{prefix}*.json"):
            # Defensive: glob already prefix-anchored; startswith re-asserts intent.
            if not sc.name.startswith(prefix):
                continue
            try:
                sc.unlink()
                removed += 1
            except FileNotFoundError:
                pass
            except OSError as exc:
                _log.warning("chat_gc: sidecar unlink failed %s: %s", sc, exc)
    except OSError as exc:
        _log.warning("chat_gc: sidecar scan failed in %s: %s", chats_dir, exc)
    result["sidecars_removed"] = removed
    return result
