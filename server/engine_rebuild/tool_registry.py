"""tool_registry.py -- per-session tool instance factory.

Produces a fresh dict of tool instances for each session. Stateless tools
receive zero constructor args; the single stateful tool
(StructuredOutputTool) receives its schema and session mode via explicit
keyword injection below. Future stateful tools extend the explicit branch.

The factory returns keys by tool.name (NOT class name) so downstream
lookup uses the identifier the LLM sees.
"""
from __future__ import annotations

from server.engine_rebuild import tools as _tools_pkg
from server.engine_rebuild.mode_policy import is_tool_available
from server.engine_rebuild.permission_engine import SessionPermConfig
from server.engine_rebuild.tool_base import BaseTool

__all__ = ["build_session_registry"]


def build_session_registry(
    session_config: SessionPermConfig,
    *,
    output_schema: dict | None = None,
    is_noninteractive: bool = False,
    mode: str = "code",
) -> dict[str, BaseTool]:
    """Instantiate every tool in tools.__all__ for a single session.

    Keyword-only args let the injection set grow without breaking existing
    callers when a new stateful tool arrives. *mode* gates AXIS-1 availability:
    a tool the session mode does not expose (per mode_policy.is_tool_available)
    is left off the wire. Default 'code' = full availability (legacy-safe).
    """
    registry: dict[str, BaseTool] = {}
    for cls_name in _tools_pkg.__all__:
        cls = getattr(_tools_pkg, cls_name)
        if cls_name == "StructuredOutputTool":
            instance = cls(output_schema=output_schema, is_noninteractive=is_noninteractive)
        else:
            instance = cls()
        # is_enabled() is the tool's own gate for this session -- a tool
        # may decline to surface itself (e.g. StructuredOutputTool only
        # appears in non-interactive sessions).  Honouring it here keeps
        # disabled tools out of the wire payload; otherwise the provider
        # sees a schema it rejects (OpenAI 400 on structured_output) or
        # the model hallucinates a call the dispatcher cannot serve.
        if not instance.is_enabled():
            continue
        # AXIS-1: drop tools the session mode does not expose. is_tool_available owns the
        # fail-closed decision (relay/benign passthrough; tier filter; unclassified -> excluded).
        if not is_tool_available(instance.name, mode):
            continue
        registry[instance.name] = instance
    return registry
