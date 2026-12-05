"""
Stream Registry — Provider-agnostic active stream tracking
============================================================
Extracted from ``llm_bridge.py`` in T7.1 Phase 4 Step 2.

Tracks active HTTP response objects so ``handle_stop()`` can close
connections and actually stop token generation mid-stream.

Also contains XAI-specific state (legacy partial snapshots).

T7.1 Phase 4 — created 2026-03-06
"""

from __future__ import annotations

import threading
from typing import Any, Dict, Optional


# ════════════════════════════════════════════════════════════════════════════
# XAI-SPECIFIC STATE
# ════════════════════════════════════════════════════════════════════════════
_XAI_STREAM_LOCK = threading.RLock()
_XAI_ACTIVE_RESPONSES: Dict[str, Any] = {}
_XAI_PARTIAL_SNAPSHOTS: Dict[str, Dict[str, Any]] = {}


# ════════════════════════════════════════════════════════════════════════════
# PHASE 39: PROVIDER-AGNOSTIC ACTIVE STREAM REGISTRY
# ════════════════════════════════════════════════════════════════════════════
# Tracks the HTTP response object for ANY provider's active stream so that
# handle_stop() can close the connection and actually stop token generation.
# Previously only XAI had this; Gemini/Claude/OpenAI kept streaming after stop.
# ════════════════════════════════════════════════════════════════════════════
_ACTIVE_STREAM_LOCK = threading.RLock()
_ACTIVE_STREAMS: Dict[str, Any] = {}  # session_id -> response object


def register_active_stream(session_id: str, response: Any) -> None:
    """Register an active HTTP stream response for a session (any provider)."""
    if not session_id:
        return
    with _ACTIVE_STREAM_LOCK:
        _ACTIVE_STREAMS[str(session_id)] = response


def unregister_active_stream(session_id: str) -> None:
    """Remove stream registration after normal completion."""
    if not session_id:
        return
    with _ACTIVE_STREAM_LOCK:
        _ACTIVE_STREAMS.pop(str(session_id), None)


def abort_active_stream(session_id: str) -> bool:
    """
    Close the active HTTP stream for ANY provider to stop token generation.
    
    Returns True if a stream was found and closed.
    Also tries the legacy XAI-specific registry as fallback.
    """
    if not session_id:
        return False
    sid = str(session_id)
    closed = False
    
    # 1. Try universal registry first
    with _ACTIVE_STREAM_LOCK:
        resp = _ACTIVE_STREAMS.pop(sid, None)
        if resp:
            try:
                resp.close()
                closed = True
                print(f"🛑 [Phase 39] Closed active stream for session {sid[:8]}...")
            except Exception:
                closed = True  # Connection was already closing
    
    # 2. Fallback to XAI-specific registry (legacy)
    if not closed:
        with _XAI_STREAM_LOCK:
            resp = _XAI_ACTIVE_RESPONSES.pop(sid, None)
            if resp:
                try:
                    resp.close()
                    closed = True
                except Exception:
                    closed = True
    
    return closed


def is_stop_requested(session_id: str) -> bool:
    """
    Check if user has requested stop for this session.
    
    Provider-agnostic utility that can be called from ANY streaming loop.
    Reads session metadata from the session manager.
    """
    if not session_id:
        return False
    try:
        from uuid import UUID as UUID_TYPE
        from server.core.session_manager import get_session_manager
        mgr = get_session_manager()
        s = mgr.get_session(UUID_TYPE(session_id))
        if not s:
            return False
        meta = getattr(s, 'metadata', None) or {}
        return meta.get('stop_requested') is True
    except Exception:
        return False


def abort_xai_stream(session_id: str) -> bool:
    """Legacy XAI-specific abort. Now delegates to abort_active_stream()."""
    return abort_active_stream(session_id)


def get_xai_partial_snapshot(session_id: str) -> Optional[Dict[str, Any]]:
    if not session_id:
        return None
    with _XAI_STREAM_LOCK:
        snap = _XAI_PARTIAL_SNAPSHOTS.get(str(session_id))
        return dict(snap) if isinstance(snap, dict) else None


def clear_xai_partial_snapshot(session_id: str) -> None:
    if not session_id:
        return
    with _XAI_STREAM_LOCK:
        _XAI_PARTIAL_SNAPSHOTS.pop(str(session_id), None)
