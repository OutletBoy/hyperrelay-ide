"""
Overtime V2 — Session State CRUD
==================================
Persists ``OvertimeSession`` objects to disk as JSON files in
``relay/overtime/sessions/``.

Public API::

    create_session(base_dir, session)           -> OvertimeSession
    load_session(base_dir, session_id)          -> Optional[OvertimeSession]
    save_session(base_dir, session)             -> None
    delete_session(base_dir, session_id)        -> bool
    list_sessions(base_dir)                     -> List[OvertimeSession]
    find_session_by_chat(base_dir, chat_file)   -> Optional[OvertimeSession]

Created: Phase A — 2026-03-28
Adapted from server.engine.orchestra.session (atomic write + OneDrive retry patterns).
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
import threading
import time
from pathlib import Path
from typing import List, Optional

from server.engine.overtime.contracts import OvertimeSession

logger = logging.getLogger(__name__)

# Module-level lock prevents concurrent writes from multiple request threads
# corrupting the session JSON (same pattern as orchestra/session.py).
_write_lock = threading.Lock()

# OneDrive file sync can lock JSON files intermittently — retry on PermissionError.
_IO_MAX_RETRIES = 3
_IO_RETRY_DELAY = 0.2  # seconds (multiplied by attempt number)


# ════════════════════════════════════════════════════════════════════════════
# Path helpers
# ════════════════════════════════════════════════════════════════════════════


def _sessions_dir(base_dir: str) -> Path:
    """Return and ensure the overtime sessions directory exists."""
    p = Path(base_dir) / "overtime" / "sessions"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _session_path(base_dir: str, session_id: str) -> Path:
    """File path for a session JSON."""
    return _sessions_dir(base_dir) / f"{session_id}.json"


# ════════════════════════════════════════════════════════════════════════════
# CRUD
# ════════════════════════════════════════════════════════════════════════════


def create_session(base_dir: str, session: OvertimeSession) -> OvertimeSession:
    """Persist a new session. Raises ValueError if the ID already exists."""
    path = _session_path(base_dir, session.id)
    if path.exists():
        raise ValueError(f"Overtime session '{session.id}' already exists")
    _write(path, session)
    logger.info("[Overtime] Session created: id=%s chat=%s", session.id, session.chat_file)
    return session


def load_session(base_dir: str, session_id: str) -> Optional[OvertimeSession]:
    """Load a session by ID. Returns None if not found."""
    path = _session_path(base_dir, session_id)
    if not path.exists():
        return None
    return _read(path)


def save_session(base_dir: str, session: OvertimeSession) -> None:
    """Overwrite an existing session on disk."""
    path = _session_path(base_dir, session.id)
    _write(path, session)


def delete_session(base_dir: str, session_id: str) -> bool:
    """Delete a session file. Returns True if it existed."""
    path = _session_path(base_dir, session_id)
    if not path.exists():
        return False
    path.unlink()
    logger.info("[Overtime] Session deleted: id=%s", session_id)
    return True


def list_sessions(base_dir: str) -> List[OvertimeSession]:
    """List all persisted Overtime sessions."""
    d = _sessions_dir(base_dir)
    results: List[OvertimeSession] = []
    for f in sorted(d.glob("ot_*.json")):
        s = _read(f)
        if s is not None:
            results.append(s)
    return results


def find_session_by_chat(base_dir: str, chat_file: str) -> Optional[OvertimeSession]:
    """Find the most recent RUNNING session bound to a specific chat file."""
    for s in list_sessions(base_dir):
        if s.chat_file == chat_file:
            return s
    return None


# ════════════════════════════════════════════════════════════════════════════
# Internal I/O
# ════════════════════════════════════════════════════════════════════════════


def _write(path: Path, session: OvertimeSession) -> None:
    """Atomic write: serialize → temp file → os.replace (atomic on NTFS + POSIX).

    Retries on PermissionError for OneDrive sync locks.
    Uses _write_lock to prevent concurrent partial writes.
    """
    data = json.dumps(session.to_dict(), indent=2, ensure_ascii=False)
    for attempt in range(_IO_MAX_RETRIES):
        try:
            with _write_lock:
                fd, tmp_path = tempfile.mkstemp(
                    dir=str(path.parent), suffix=".tmp", prefix=".ot_"
                )
                try:
                    os.write(fd, data.encode("utf-8"))
                    os.close(fd)
                    os.replace(tmp_path, str(path))
                except Exception:
                    try:
                        os.close(fd)
                    except OSError:
                        pass
                    try:
                        os.unlink(tmp_path)
                    except OSError:
                        pass
                    raise
            return  # success
        except PermissionError:
            if attempt < _IO_MAX_RETRIES - 1:
                delay = _IO_RETRY_DELAY * (attempt + 1)
                logger.warning(
                    "[Overtime] PermissionError writing %s (attempt %d/%d), retrying in %.1fs",
                    path.name, attempt + 1, _IO_MAX_RETRIES, delay,
                )
                time.sleep(delay)
            else:
                logger.error(
                    "[Overtime] PermissionError writing %s after %d retries",
                    path.name, _IO_MAX_RETRIES,
                )
                raise


def _read(path: Path) -> Optional[OvertimeSession]:
    """Read and deserialize a session. Retries on PermissionError."""
    for attempt in range(_IO_MAX_RETRIES):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return OvertimeSession.from_dict(data)
        except PermissionError:
            if attempt < _IO_MAX_RETRIES - 1:
                delay = _IO_RETRY_DELAY * (attempt + 1)
                logger.warning(
                    "[Overtime] PermissionError reading %s (attempt %d/%d), retrying in %.1fs",
                    path.name, attempt + 1, _IO_MAX_RETRIES, delay,
                )
                time.sleep(delay)
            else:
                logger.error(
                    "[Overtime] PermissionError reading %s after %d retries",
                    path.name, _IO_MAX_RETRIES,
                )
                return None
        except Exception as exc:
            logger.warning("[Overtime] Failed to read session %s: %s", path.name, exc)
            return None
    return None
