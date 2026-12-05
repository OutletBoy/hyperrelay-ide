"""Can the model of a running answer read a message mid-answer? (phonesend-3)

A message the person sends while an answer arrives reaches the model at the
answer's next STEP BOUNDARY (``steer_delivery``). Only a model that runs tool
steps has one: its answer pauses for a tool result and asks again, and that
next request can carry the words. A model that cannot call tools answers in
one request, so a message sent meanwhile waits and runs as the next turn the
moment the reply ends.

Decided from the RESOLVED capability profile (``capabilities.resolve``: the
person's per-agent override, then live detection, then the manifest, then the
floor), never from a list of model or provider names. A model nobody has
listed resolves to the floor, whose ``tool_calling`` is False: its messages
wait, which is always correct, just later. A turn whose tools are switched
off (``enabled_tools: []``) has no step either. Resolution never raises
through here: a failure is the floor.
"""
from __future__ import annotations

import logging
from typing import Any, Mapping

_log = logging.getLogger(__name__)


def turn_can_steer(model_id: str | None, agent_record: Mapping[str, Any] | None = None,
                   *, tools_offered: bool = True) -> bool:
    """True when an answer by *model_id* (with its agent's record) can read a
    message at a step boundary."""
    if not model_id or not tools_offered:
        return False
    try:
        from server.engine_rebuild.capabilities import resolve
        return bool(resolve(str(model_id), dict(agent_record or {})).tool_calling)
    except Exception:  # noqa: BLE001 -- an unknown shape gets the floor, never a crash
        _log.warning("capability of %r unresolved; its steer messages wait", model_id,
                     exc_info=True)
        return False


def request_can_steer(data: Mapping[str, Any]) -> bool:
    """``turn_can_steer`` for a Rebuild stream request: its model and agent
    record resolved as the stream resolves them (``stream_request_parser``),
    and its tools off only when the request says ``enabled_tools: []``."""
    data = data or {}
    try:
        from server.routes.stream_request_parser import _resolve_agent_config
        record = _resolve_agent_config(dict(data)) or {}
    except Exception:  # noqa: BLE001
        record = {}
    model = data.get("model") or record.get("model")
    tools = data.get("enabled_tools")
    offered = not (isinstance(tools, (list, tuple)) and len(tools) == 0)
    return turn_can_steer(model, record, tools_offered=offered)
