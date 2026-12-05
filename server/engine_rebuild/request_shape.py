"""Rebuild Engine -- the shape of a request on the old external-AI routes.

reasonday-d2 (plan docs/PLANS/rebuild-engine/
2026-11-17-reasonday-d2-external-ai-request-shape-reads-the-profile.md, rule
A4 of the reasonday program). The two old routes, ``/api/external_ai``
(``server/routes/external_ai_nonstream.py``) and ``/api/external_ai/stream``
(``server/routes/external_ai.py``), used to pick a request's shape from
pieces of the model's NAME: ``gpt-5`` / ``gpt-4.1`` / ``o3`` / ``o4`` chose
the Responses API (and with it, no token field), and ``gemini-2`` /
``gemini-3`` chose a thinking budget or a level. A model released tomorrow
got the wrong shape. Both routes read it here now (CLAUDE.md sec-4.6):

* WHICH ENDPOINT, and with it the token field, is a fact about the ROUTE --
  the provider the agent is set to -- never the model. OpenAI's own route
  runs every model on the Responses API, exactly as the IDE's own OpenAI
  bridge does (``api_client._pick_bridge``); every other route (a compatible
  server, a local one, DeepSeek, ...) takes chat completions with
  ``max_tokens``, so a compatible server that serves a GPT-named model gets
  its own route's answer, never OpenAI's.
* THE GEMINI THINKING CONFIG is the model's resolved profile
  (``profile_reasoning.gemini_thinking_fields``: a level word when the
  profile lists levels, the dynamic budget when it takes a budget, neither
  when no knob is known -- ``includeThoughts`` alone, as the IDE's own Gemini
  bridge sends).
* WHERE IT GOES (fix1): the agent's own ``base_url`` when it names one, and
  OpenAI's host only on the ``openai`` route; another route with no
  ``base_url`` is refused, never sent to OpenAI. THE REASONING OBJECT on the
  streaming Responses path is the profile's (``openai_reasoning``: the IDE's
  own Responses bridge rule), where the old code chose it for ``gpt-5.1`` /
  ``gpt-5.2`` in the name.

One function per decision, imported by both routes, so the streaming and the
non-streaming answer for the same model can never differ.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from server.engine_rebuild.effort_system import (
    OPENAI_REASONING_EFFORTS, budget_path_levels, decide_openai_reasoning,
)
from server.engine_rebuild.env_resolution import should_disable_thinking
from server.engine_rebuild.model_router import Provider, get_model_config
from server.engine_rebuild.profile_reasoning import gemini_thinking_fields, takes_reasoning_effort

_log = logging.getLogger(__name__)

# The one route whose own bridge is the Responses API (api_client._pick_bridge;
# tests/test_reasonday_request_shape.py pins the two together).
RESPONSES_ROUTE = Provider.OPENAI.value
RESPONSES_PATH = "/responses"
CHAT_PATH = "/chat/completions"
CHAT_TOKEN_FIELD = "max_tokens"
CHAT_TOKEN_CAP = 4096        # the old route's cap, unchanged
NO_REPLY = "No response"     # the old route's words for an empty answer
OPENAI_BASE_URL = "https://api.openai.com/v1"   # the openai route's host when the agent names none
DEFAULT_EFFORT = "low"       # the old streaming route's reasoning default, unchanged


@dataclass(frozen=True)
class OpenAIWire:
    """An OpenAI-shaped request's endpoint path and its token-cap field
    (``None``: the request carries no cap, as the Responses body never did)."""
    path: str
    token_field: str | None

    @property
    def is_responses(self) -> bool:
        return self.path == RESPONSES_PATH


_RESPONSES = OpenAIWire(RESPONSES_PATH, None)
_CHAT = OpenAIWire(CHAT_PATH, CHAT_TOKEN_FIELD)


def openai_wire(provider: Any) -> OpenAIWire:
    """The wire for an agent set to *provider* (any case, spaces ignored); a
    missing or malformed provider is the default chat wire, never a crash."""
    route = provider.strip().lower() if isinstance(provider, str) else ""
    return _RESPONSES if route == RESPONSES_ROUTE else _CHAT


def openai_body(wire: OpenAIWire, model: str, system_prompt: str,
                messages: list[dict[str, Any]]) -> dict[str, Any]:
    """The request body for *wire*. Responses: the conversation flattened into
    one ``input`` text, system prompt first (the old route's form); chat
    completions: the messages as they are, with the token cap. Rebuilt the
    same way for the tool re-call, so a Responses re-call never carries a
    ``messages`` field that API does not take."""
    if wire.is_responses:
        parts = [f"[SYSTEM]\n{system_prompt}"]
        parts += [f"[{str(m.get('role') or 'user').upper()}]\n{m['content']}" for m in messages
                  if m.get("role") != "system" and m.get("content")]
        return {"model": model, "input": "\n\n".join(parts)}
    return {"model": model, "messages": messages, wire.token_field: CHAT_TOKEN_CAP}


def _responses_text(result: dict[str, Any]) -> str:
    if "output_text" in result:
        return result.get("output_text")
    if "output" not in result:
        return NO_REPLY
    output = result.get("output", [])
    if not (isinstance(output, list) and output):
        return str(output)
    first = output[0]
    if not isinstance(first, dict):
        return str(first)
    content = first.get("content", [])
    if isinstance(content, list) and content:
        return content[0].get("text", NO_REPLY)
    return str(first)


def openai_reply_text(wire: OpenAIWire, result: dict[str, Any]) -> str:
    """The answer text of a non-streaming reply on *wire* (the old route's
    reading, one copy for the first call and the tool re-call)."""
    if wire.is_responses:
        return _responses_text(result)
    return result.get("choices", [{}])[0].get("message", {}).get("content", NO_REPLY)


def openai_url(wire: OpenAIWire, provider: Any, base_url: Any) -> str | None:
    """Where a request on *wire* goes: the agent's own ``base_url`` when it
    has one (a compatible server naming a GPT model keeps its host), else
    OpenAI's host on the ``openai`` route only. Any other route with no
    ``base_url`` is ``None``: the caller refuses, never sending the request
    (and its key) to OpenAI by default."""
    base = base_url.strip().rstrip("/") if isinstance(base_url, str) else ""
    if not base:
        if not (isinstance(provider, str) and provider.strip().lower() == RESPONSES_ROUTE):
            return None
        base = OPENAI_BASE_URL
    return f"{base}{wire.path}"


def openai_headers(api_key: Any) -> dict[str, str]:
    """The request headers; ``Authorization`` only when there is a key (a
    keyless local server gets none, never ``Bearer None``)."""
    headers = {"Content-Type": "application/json"}
    if isinstance(api_key, str) and api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    return headers


def openai_reasoning(model: Any, agent_params: Any) -> dict[str, Any] | None:
    """The Responses ``reasoning`` object for *model*, or ``None`` for none.

    Sent only when the resolved profile says an OpenAI request for the model
    carries a level (``profile_reasoning.takes_reasoning_effort``); the level
    is the agent's ``reasoning_effort`` (none, junk or a malformed value: the
    old route's default, ``low``), brought to one the profile declares by the
    IDE's own Responses bridge rule (``effort_system.decide_openai_reasoning``,
    the server's effort and thinking switches included)."""
    cfg = get_model_config(model if isinstance(model, str) else "")
    if cfg.provider is not Provider.OPENAI or not takes_reasoning_effort(cfg):
        return None
    asked = agent_params.get("reasoning_effort") if isinstance(agent_params, dict) else None
    word = asked.strip().lower() if isinstance(asked, str) else ""
    if word not in OPENAI_REASONING_EFFORTS:
        word = DEFAULT_EFFORT
    decision = decide_openai_reasoning(
        word, cfg, legacy_effort=DEFAULT_EFFORT, budget_levels=budget_path_levels(),
        thinking_disabled=should_disable_thinking())
    if decision.note:
        _log.info("external-AI reasoning: %s", decision.note)
    if decision.effort is None:
        return None
    return {"effort": decision.effort, "summary": "auto"}


def gemini_thinking_config(model: Any, agent_params: Any) -> dict[str, Any] | None:
    """The Gemini ``thinking_config`` for an agent's parameters, or ``None``
    when the agent has thinking off (or its parameters are not a mapping).
    The level or budget is the resolved profile's; the asked level is the
    agent's ``thinking_level`` (none, junk or a word Gemini lacks: ``high``,
    the old default, brought to a level the model declares)."""
    if not isinstance(agent_params, dict) or not agent_params.get("thinking_enabled"):
        return None
    return {"include_thoughts": True,
            **gemini_thinking_fields(model, agent_params.get("thinking_level"))}
