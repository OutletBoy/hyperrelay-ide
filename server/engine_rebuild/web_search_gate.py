"""web_search_gate.py -- Server-side web-search capability gate (ADR-027 always-on).

Web search is ALWAYS-ON for capable providers.  Provider capability is the
SOLE gate: if the agent's model ships a native web-search handler the tool is
offered; otherwise it is stripped.  There is no per-agent toggle, no
WEB_SEARCH_DISABLED_MESSAGE, and no is_web_search_enabled resolver.

Layer 1 (primary) -- ``strip_disabled_web_search`` removes the web_search tool
name from the enabled-tools tuple when the agent is incapable, so the model
never receives a tool whose handler would error.

The ``web_search_capable`` boolean fed to this function comes from
``model_supports_web_search`` (agent_capabilities.py) -- single source of truth
per ADR-026.
"""
from __future__ import annotations

_WEB_SEARCH_TOOL_NAME = "web_search"


def strip_disabled_web_search(
    enabled_tool_names: tuple[str, ...], web_search_capable: bool
) -> tuple[str, ...]:
    """Layer 1: drop the web_search tool name when the provider is incapable.

    Pure function over the capability boolean.  No-op when capable; idempotent;
    preserves order and every other tool name.
    """
    if web_search_capable:
        return enabled_tool_names
    return tuple(n for n in enabled_tool_names if n != _WEB_SEARCH_TOOL_NAME)
