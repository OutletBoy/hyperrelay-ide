"""action_fingerprint.py -- what an action IS, for the permission wall's memory.

The Recently Blocked one-shot pass (confinement/auto_blocked.py) and the engine's denial
count (PermissionEngine.record_denial) key on one fingerprint of (tool name, inputs). Moved
out of permission_engine.py (past its sec-9 ceiling) by liveout-a fix 1, which added the
display-only rule below; permission_engine re-exports ``_fingerprint`` so every
``from server.engine_rebuild.permission_engine import _fingerprint`` keeps resolving.

THE MODEL'S WORDS NEVER DECIDE WHETHER A PERMISSION MATCHES. A tool may DECLARE inputs that
are only shown to the person -- the shell tools' ``description``, the model's one-line label
of what the command does -- as a class attribute ``display_only_params``. Those are dropped
before hashing, so a person's approval of ``rm -rf build`` matches the same command however
the model labels it on the retry, and one action is counted once. The set is read from each
tool's own declaration (never a list of names kept here), so a future tool's label field is
covered by declaring it. A tool with none declared hashes byte for byte as before, so every
fingerprint already held stays valid.

Guide: docs/Master-Project-Guide/rebuild/backend/tools/permission-engine.md ("Denial
fingerprints").
"""
from __future__ import annotations

import hashlib
import json
import logging
from typing import Optional

__all__ = ["_display_only_map", "_display_only_fields", "_fingerprint"]

logger = logging.getLogger(__name__)


def _display_only_map(pkg) -> dict:
    """{tool name: its declared ``display_only_params``} for every tool in *pkg* (a module
    with ``__all__``, the tools package in production) that declares any. A declaration that
    is not a collection, or a tool that cannot be built to read its name, is skipped."""
    found: dict = {}
    for cls_name in getattr(pkg, "__all__", ()):
        cls = getattr(pkg, cls_name, None)
        fields = getattr(cls, "display_only_params", None)
        if not fields or not isinstance(fields, (tuple, list, frozenset, set)):
            continue
        try:
            # keyed on the tool's EXACT name, the same string the hash keeps: a differently
            # cased name is another tool and drops nothing (liveout-a fix 1 review, nit 1)
            found[str(cls().name)] = frozenset(
                f for f in fields if isinstance(f, str))
        except Exception:
            logger.warning("_display_only_map: %s declares display-only inputs but could "
                           "not be built; its labels stay in its fingerprint", cls_name,
                           exc_info=True)
    return found


_DISPLAY_ONLY: Optional[dict] = None


def _display_only_fields(tool_name: str) -> frozenset:
    """The declared display-only inputs of *tool_name* (built once from the tools package).
    If the package cannot be read, nothing is cached and nothing is dropped: the whole input
    is hashed, so a pass asks again -- the wall never matches more widely."""
    global _DISPLAY_ONLY
    found = _DISPLAY_ONLY
    if found is None:
        try:
            from server.engine_rebuild import tools as _tools_pkg
            found = _display_only_map(_tools_pkg)
        except Exception:
            logger.debug("_display_only_fields: tools package unreadable", exc_info=True)
            return frozenset()
        if found:   # an empty map (a half-imported package) is never kept: read again next call
            _DISPLAY_ONLY = found
    return found.get(str(tool_name or ""), frozenset())


def _fingerprint(tool_name: str, params: dict) -> str:
    """sha256 of (tool name, inputs less the tool's declared display-only fields)."""
    drop = _display_only_fields(tool_name) if isinstance(params, dict) else frozenset()
    if drop:
        params = {k: v for k, v in params.items() if k not in drop}
    try:
        payload = json.dumps(
            {"tool": tool_name, "params": params},
            sort_keys=True,
            default=str,
        )
    except Exception as _fp_exc:
        logger.debug(
            "_fingerprint: json serialization failed for tool '%s' -- "
            "falling back to repr-based payload: %s",
            tool_name,
            _fp_exc,
        )
        payload = f"{tool_name}::{repr(params)}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()
