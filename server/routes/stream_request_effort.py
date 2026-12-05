"""
Rebuild route -- a send's reasoning level and output cap
========================================================
``parse_stream_request`` step 7: the effort level the request runs at, the
OpenAI reasoning record, the person's level word for the notice that compares
it with the wire, and the Longest reply cap. Moved out of the parser
(modelsense-floor attempt 3, item 13) because the parser is past the sec-9
size limit.
"""

from __future__ import annotations

from server.engine_rebuild.effort_system import apply_request_reasoning, resolve_request_effort
from server.engine_rebuild.reasoning_notice import note_picked_level
from server.engine_rebuild.roster_defaults import apply_longest_reply


def apply_effort_and_reply(data: dict, agent_cfg: dict | None, model_config, base_url):
    """The request's reasoning level and output cap: ``(effort_level,
    model_config, error)``. Effort: the body, else the roster knob (opus55bridge
    D2); OpenAI also records the raw ask + a custom endpoint's declared levels
    (responseseffort). The person's level word is recorded for the notice that
    compares it with the wire (reasoning_notice, modelsense-floor). Longest
    reply (settingslift S5): a custom number the person saved becomes the
    output cap every bridge sends."""
    params = (agent_cfg or {}).get("parameters")
    effort_level = resolve_request_effort(data.get("effort_level", ""), params, model_config)
    model_config, reasoning_err = apply_request_reasoning(data, agent_cfg, model_config, base_url)
    if reasoning_err is not None:
        return effort_level, model_config, reasoning_err
    model_config = note_picked_level(data, agent_cfg, model_config)
    return effort_level, apply_longest_reply(params, model_config), None
