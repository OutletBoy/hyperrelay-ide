"""
T3.3.4 Relay Orchestra — Session State CRUD
=============================================
Persists ``OrchestraSession`` objects to disk as JSON files in
``relay/orchestra/sessions/``.

Public API::

    create_session(base_dir, session)  -> OrchestraSession
    load_session(base_dir, session_id) -> Optional[OrchestraSession]
    save_session(base_dir, session)    -> None
    delete_session(base_dir, session_id) -> bool
    list_sessions(base_dir)            -> List[OrchestraSession]
    find_session_by_chat(base_dir, chat_file) -> Optional[OrchestraSession]

Created: T3.3.4 Slice 01 — 2026-03-21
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

from server.engine.orchestra.contracts import OrchestraSession

logger = logging.getLogger(__name__)

# BUG-ORCH-3: Module-level lock prevents concurrent writes from
# supervisor daemon thread + HTTP request threads corrupting the JSON.
_write_lock = threading.Lock()


# ════════════════════════════════════════════════════════════════════════════
# Helpers
# ════════════════════════════════════════════════════════════════════════════


def _sessions_dir(base_dir: str) -> Path:
    """Return and ensure the sessions directory exists."""
    p = Path(base_dir) / "orchestra" / "sessions"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _session_path(base_dir: str, session_id: str) -> Path:
    """File path for a session JSON."""
    return _sessions_dir(base_dir) / f"{session_id}.json"


# ════════════════════════════════════════════════════════════════════════════
# CRUD
# ════════════════════════════════════════════════════════════════════════════


def create_session(base_dir: str, session: OrchestraSession) -> OrchestraSession:
    """Persist a new session. Raises ValueError if the ID already exists."""
    path = _session_path(base_dir, session.id)
    if path.exists():
        raise ValueError(f"Orchestra session '{session.id}' already exists")
    _write(path, session)
    logger.info("[Orchestra] Session created: id=%s chat=%s", session.id, session.chat_file)
    return session


def load_session(base_dir: str, session_id: str) -> Optional[OrchestraSession]:
    """Load a session by ID. Returns None if not found."""
    path = _session_path(base_dir, session_id)
    if not path.exists():
        return None
    return _read(path)


def save_session(base_dir: str, session: OrchestraSession) -> None:
    """Overwrite an existing session on disk."""
    path = _session_path(base_dir, session.id)
    _write(path, session)


def delete_session(base_dir: str, session_id: str) -> bool:
    """Delete a session file. Returns True if it existed."""
    path = _session_path(base_dir, session_id)
    if not path.exists():
        return False
    path.unlink()
    logger.info("[Orchestra] Session deleted: id=%s", session_id)
    return True


def list_sessions(base_dir: str) -> List[OrchestraSession]:
    """List all persisted sessions."""
    d = _sessions_dir(base_dir)
    results: List[OrchestraSession] = []
    for f in sorted(d.glob("orch_*.json")):
        s = _read(f)
        if s is not None:
            results.append(s)
    return results


def find_session_by_chat(base_dir: str, chat_file: str) -> Optional[OrchestraSession]:
    """Find the session bound to a specific chat file."""
    for s in list_sessions(base_dir):
        if s.chat_file == chat_file:
            return s
    return None


# ════════════════════════════════════════════════════════════════════════════
# Internal I/O
# ════════════════════════════════════════════════════════════════════════════


# BUG-ORCH-5: OneDrive file sync can lock JSON files intermittently.
_IO_MAX_RETRIES = 3
_IO_RETRY_DELAY = 0.2  # seconds (multiplied by attempt number)


def _write(path: Path, session: OrchestraSession) -> None:
    """Atomic write: serialize → temp file → rename.

    BUG-ORCH-3: The supervisor daemon thread and HTTP request threads
    can call save_session() concurrently. Without atomic writes +
    locking, partial writes can corrupt the JSON file.

    BUG-ORCH-5: Retries on PermissionError for OneDrive sync locks.
    """
    data = json.dumps(session.to_dict(), indent=2, ensure_ascii=False)
    for attempt in range(_IO_MAX_RETRIES):
        try:
            with _write_lock:
                # Write to temp file in the same directory, then atomic rename
                fd, tmp_path = tempfile.mkstemp(
                    dir=str(path.parent), suffix=".tmp", prefix=".orch_"
                )
                try:
                    os.write(fd, data.encode("utf-8"))
                    os.close(fd)
                    # os.replace is atomic on both POSIX and Windows (NTFS)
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
                    "[Orchestra] PermissionError writing %s (attempt %d/%d), retrying in %.1fs",
                    path.name, attempt + 1, _IO_MAX_RETRIES, delay,
                )
                time.sleep(delay)
            else:
                logger.error("[Orchestra] PermissionError writing %s after %d retries", path.name, _IO_MAX_RETRIES)
                raise


def _read(path: Path) -> Optional[OrchestraSession]:
    """Read and deserialize a session. Retries on PermissionError (BUG-ORCH-5)."""
    for attempt in range(_IO_MAX_RETRIES):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return OrchestraSession.from_dict(data)
        except PermissionError:
            if attempt < _IO_MAX_RETRIES - 1:
                delay = _IO_RETRY_DELAY * (attempt + 1)
                logger.warning(
                    "[Orchestra] PermissionError reading %s (attempt %d/%d), retrying in %.1fs",
                    path.name, attempt + 1, _IO_MAX_RETRIES, delay,
                )
                time.sleep(delay)
            else:
                logger.error("[Orchestra] PermissionError reading %s after %d retries", path.name, _IO_MAX_RETRIES)
                return None
        except Exception as exc:
            logger.warning("[Orchestra] Failed to read session %s: %s", path.name, exc)
            return None
    return None
