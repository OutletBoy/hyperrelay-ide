"""
Phase 29 Bug Fix: Live Relay State Store
=========================================
Module-level relay state that the frontend can update mid-chain via
POST /api/relay/state. The handoff execution path in routes.py and
the detection path in loop.py check this live state before each hop,
allowing the user to disable relay mid-handoff-chain.

Without this, relay_enabled was a snapshot from the initial HTTP request,
making the toggle ineffective during multi-hop chains (A→B→C).
"""
import threading
from typing import Dict

_lock = threading.Lock()
_relay_enabled: Dict[str, bool] = {}  # project_root (normalized) -> enabled


def _normalize_key(project_root: str) -> str:
    """Normalize project root for consistent dict keys across platforms."""
    import os
    return os.path.normcase(os.path.normpath(str(project_root)))


def set_relay_enabled(project_root: str, enabled: bool) -> None:
    """Update the live relay state. Called from /api/relay/state and at request start."""
    key = _normalize_key(project_root)
    with _lock:
        _relay_enabled[key] = enabled


def is_relay_enabled(project_root: str) -> bool:
    """Check the live relay state. Called before each handoff hop."""
    key = _normalize_key(project_root)
    with _lock:
        return _relay_enabled.get(key, True)  # Default: enabled
