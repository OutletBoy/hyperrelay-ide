"""
Rebuild permission engine -- the plan-mode write gate's own tests, shared
=========================================================================
``permission_engine.PermissionEngine._check_plan_mode_block`` refuses, in plan mode, a write
whose arguments carry no path. The two tests it makes -- is this the plan mode, is this call
a write -- live here so that a second reader can ask the same question without a second copy
of the rule:

- ``is_plan_write`` -- the gate's write test (the gate imports it).
- ``refuses_every_call`` -- whether the gate refuses EVERY call of a tool in a mode,
  whatever its arguments. The prompt's ``self_improvement`` section
  (``section_builders.py``) asks it, so the prompt never names a save tool the gate refuses.

Moved out of ``permission_engine.py`` (over its size ceiling) rather than grown into it.
``permission_engine`` is imported lazily here, inside the functions, because it imports this
module at load time.

Guide: docs/Master-Project-Guide/rebuild/backend/tools/permission-engine.md.
"""

from __future__ import annotations

from typing import Any

# The one mode whose write gate refuses a write that names no path.
PLAN_MODE = "plan"


def is_plan_write(tool_name: str, params: dict, tool: Any = None) -> bool:
    """Whether the plan-mode write gate treats this call as a write.

    A tool instance answers through its capability flag; without one, the engine's legacy
    ``_WRITE_TOOL_IDS`` set answers. bash is never a write here: its own branch decides.
    """
    if tool is not None:
        return (not bool(tool.is_read_only(params))) and tool_name != "bash"
    from server.engine_rebuild.permission_engine import _WRITE_TOOL_IDS
    return tool_name in _WRITE_TOOL_IDS


def refuses_every_call(tool: Any, mode: str) -> bool:
    """Whether the permission engine BLOCKs every call of *tool* in *mode*, whatever its
    arguments.

    Today that is exactly one rule, the plan-mode write gate: in plan mode a write that
    can never carry a path is BLOCKed. A tool can never carry a path when no parameter of
    its input schema is a key the engine's ``_extract_path`` reads. A tool whose schema
    cannot be read counts as refused (fail closed: it is never advertised).
    """
    from server.engine_rebuild.mode_policy import normalize_interaction_mode
    from server.engine_rebuild.permission_engine import _extract_path

    if normalize_interaction_mode(mode) != PLAN_MODE:
        return False
    if not is_plan_write(getattr(tool, "name", ""), {}, tool):
        return False
    try:
        properties = (tool.input_schema() or {}).get("properties") or {}
    except Exception:
        return True
    probe = {key: "x" for key in properties if isinstance(key, str)}
    return _extract_path(probe, tool) is None
