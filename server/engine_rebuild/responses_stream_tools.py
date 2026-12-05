"""Rebuild Engine -- Responses API tool translation (CC shape -> Responses shape).

Extracted from ``responses_stream`` (sec-9, compaction slice C-10) so the
bridge file does not grow past its size. ``responses_stream`` re-exports both
names; behaviour is unchanged.
"""

from __future__ import annotations

from typing import Any


def _translate_tools_responses(
    cc_tools: tuple[dict[str, Any], ...] | list[dict[str, Any]],
) -> list[dict[str, Any]] | None:
    """Flatten Chat-Completions function tools into the Responses tool shape.

    Input (CC):       ``{"type":"function","function":{name,description,parameters}}``
    Output (Responses): ``{"type":"function",name,description,parameters,strict}``

    Returns ``None`` when no function tools are present so the ``tools`` key is
    omitted from the request entirely (parity with ``xai_stream``). NO native
    ``web_search`` tool is added in Slice 1a.
    """
    out: list[dict[str, Any]] = []
    for tool in cc_tools or ():
        if isinstance(tool, dict) and tool.get("type") == "function" and "function" in tool:
            fn = tool["function"]
            out.append({
                "type": "function",
                "name": fn.get("name", ""),
                "description": fn.get("description", ""),
                "parameters": fn.get("parameters", {}),
                # Default strict:False (mcp_bridge.py:89 pattern): only pre-authored
                # tools that explicitly set strict:True in their CC function block get
                # strict mode. OpenAI Responses API rejects strict:True when the schema
                # lacks additionalProperties:false (DEFECT-1 / HTTP 400 live-smoke S1).
                "strict": fn.get("strict", False),
            })
    return out or None


def _engine_tools_to_cc(
    enabled_tools: tuple[dict[str, Any], ...] | list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Wrap raw engine tool schemas in the Chat-Completions function envelope.

    ``TurnContext.enabled_tools`` carries raw engine schemas
    (``{name, description, parameters|input_schema}``), NOT the CC envelope.
    This mirrors ``xai_stream._translate_tools`` so the downstream
    ``_translate_tools_responses`` (which expects CC shape, like the Stable
    ``flatten_tools_for_responses``) receives the shape its contract requires.
    """
    wrapped: list[dict[str, Any]] = []
    for spec in enabled_tools or ():
        if not isinstance(spec, dict):
            continue
        params = spec.get("parameters") or spec.get("input_schema") or {}
        wrapped.append({
            "type": "function",
            "function": {
                "name": spec.get("name", ""),
                "description": spec.get("description", ""),
                "parameters": params,
            },
        })
    return wrapped


def _output_index(event: dict[str, Any]) -> int:
    """Read a streamed event's ``output_index`` (the tool slot key),
    defaulting to 0. Moved here from responses_stream (aimakeup-d, sec-9)."""
    idx = event.get("output_index", 0)
    return idx if isinstance(idx, int) else 0
