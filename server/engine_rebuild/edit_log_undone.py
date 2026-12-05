"""edit_log_undone.py -- the per-session record of tool_use_ids whose change was undone.

cardrevert: a change card's Undo names its tool call (``tool_use_id``). Once that
change is undone, the same card must never fall back to ANOTHER change on the
file, after a reload, a second tab or an IDE restart. ``EditLog`` keeps one
``UndoneStore``; the store persists each session's set beside the session's
record file as ``<safe>.undone`` (a JSON list of ids, atomic write).

A torn or unreadable ``.undone`` file reads as an empty set and marks the
session corrupt, so the id-less fallback fails closed for that session.

Fix round 2: a card whose Undo the id-less fallback served is remembered by
the card's own id (``claim`` at lookup, kept by ``mark`` once the change is
undone), and a session whose ids are not yet on disk is ``unsaved``: its record
file is not rewritten until they are, so a restart never forgets an undone id.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Callable

_log = logging.getLogger(__name__)

__all__ = ["UndoneStore", "undone_path_for"]


def undone_path_for(session_path: Path | None) -> Path | None:
    """The ``.undone`` file beside a session's record file (None in memory-only mode)."""
    return session_path.with_suffix(".undone") if session_path is not None else None


class UndoneStore:
    """Undone tool_use_ids per session. Callers hold the EditLog lock."""

    def __init__(self) -> None:
        self.ids: dict[str, set[str]] = {}
        self.corrupt: set[str] = set()
        self.unsaved: set[str] = set()
        self.claims: dict[str, set[str]] = {}

    def claim(self, edit_id: str, tool_use_id: str) -> None:
        """Note that a card asking for *tool_use_id* was served record *edit_id*."""
        if tool_use_id:
            self.claims.setdefault(edit_id, set()).add(tool_use_id)

    def mark(self, session_id: str, record: Any) -> None:
        """Record *record* as undone: its own id and every card id that claimed it."""
        new = set(self.claims.pop(record.edit_id, ()))
        if record.tool_use_id:
            new.add(record.tool_use_id)
        if new:
            self.ids.setdefault(session_id, set()).update(new)
            self.unsaved.add(session_id)

    def flush(self, session_id: str, path: Path | None,
              write: Callable[[Path, Any], None]) -> bool:
        """Save the session's ids if they are behind; True iff they are on disk."""
        return session_id not in self.unsaved or self.save(session_id, path, write)

    def save(self, session_id: str, path: Path | None,
             write: Callable[[Path, Any], None]) -> bool:
        """Atomic-write the session's ids through *write*; False (logged) on failure."""
        if path is not None:
            try:
                write(path, sorted(self.ids.get(session_id, ())))
            except Exception as exc:
                _log.warning("EditLog undone persist failed for session %s: %s", session_id, exc)
                return False
        self.unsaved.discard(session_id)
        return True

    def load(self, session_id: str, path: Path | None) -> None:
        """Read the session's ids from *path*; torn -> empty set, marked corrupt."""
        self.corrupt.discard(session_id)
        if path is None or not path.exists():
            self.ids.setdefault(session_id, set())
            return
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            ok = isinstance(raw, list) and all(isinstance(x, str) and x for x in raw)
        except Exception as exc:
            _log.warning("EditLog undone load failed for session %s: %s", session_id, exc)
            ok, raw = False, []
        if not ok:
            self.ids[session_id] = set()
            self.corrupt.add(session_id)
            return
        self.ids.setdefault(session_id, set()).update(raw)

    def refuses(self, session_ids: list[str], tool_use_id: str) -> bool:
        """True iff one of *session_ids* undid *tool_use_id* or its record is torn."""
        return any(
            sid in self.corrupt or tool_use_id in self.ids.get(sid, ())
            for sid in session_ids
        )

    def undone_elsewhere(self, tool_use_id: str, exclude_sids) -> bool:
        """True iff a session outside *exclude_sids* undid *tool_use_id*."""
        return any(
            sid not in exclude_sids and tool_use_id in ids
            for sid, ids in self.ids.items()
        )

    def forget(self, session_id: str, edit_ids=()) -> None:
        """Drop the session's in-memory state (reset_session unlinks the file)."""
        self.ids.pop(session_id, None)
        self.corrupt.discard(session_id)
        self.unsaved.discard(session_id)
        for edit_id in edit_ids:
            self.claims.pop(edit_id, None)
