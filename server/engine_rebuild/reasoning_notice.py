"""The notice a person sees when the reasoning level they chose is not what
the request carries.

modelsense-floor attempts 2-4 (dispatch addenda 1 item 5, 2 item 4, 3). Whether
to tell the person is decided by the WIRE, not the capability profile: each
bridge hands the request it really sends to ``tap_wire`` right after its own
builder, and the reasoning field is READ there. The notice never builds a
request itself -- a second build is not free (the Anthropic builder records the
cache anchor, and every builder has warn-once latches), so this module has no
side effect on any bridge. A level the person saved or sent that is not on the
wire -- a model at the safe floor, grok-4.5 on the Responses route, the
DeepSeek reasoner -- or that reaches it as another level, is said in one plain
sentence. No setting name, no config key, no "you picked" for a value the
person never chose.

* ``picked_level`` -- the level word the person saved or sent, or ``""``.
* ``note_picked_level`` -- the parser's one call: records that word (and a
  per-request key) on the request's ``ModelConfig``.
* ``arm_reasoning_notice`` -- the dispatch's first call: a ``WireTap`` for a
  request with a level to check, or ``None``. The told-once memory is read
  HERE, before anything is built or read: a chat already told (or already
  checked) for this model and level carries no tap, so a long agent run pays
  nothing per step. Once per chat; with no chat id once per message.
* ``tap_wire`` -- each bridge's call on the request it built: reads the
  reasoning field (``wire_reasoning``) of the FIRST build only.
* ``take_reasoning_notice`` -- the dispatch's call per event: the text to
  show, once. ``api_client`` yields it as a ``ModelNotice`` (SSE
  ``model_notice``) before the bridge's first event; the page shows it as a
  notice that stays until dismissed or read, on desktop and phone.
"""
from __future__ import annotations

import dataclasses
import json
import logging
import threading
import uuid

from server.engine_rebuild.model_router import ModelConfig, Provider

_log = logging.getLogger(__name__)

# Words that mean "no level picked": empty, and every word the agent manager's
# checker (server/agent_manager.py) accepts or falls back to for a saved
# reasoning_effort that is not a level -- ``none`` (OpenAI), ``regular`` (xAI).
# Pinned by tests/test_modelsense.py
# (test_not_a_pick_matches_the_agent_managers_off_words, the ADR-072 enforcer),
# so a new off word there fails the test until it is added here.
_NOT_A_PICK: frozenset[str] = frozenset({"", "none", "regular"})

# ("asked", scope, model, level) already checked and ("text", scope, model,
# text) already shown, scope = the chat id or "request:<key>": bounded FIFO
# under a lock (the dispatch runs on more than one thread).
_NOTICE_TOLD: dict[tuple[str, str, str], None] = {}
_NOTICE_TOLD_MAX = 512
_LOCK = threading.Lock()


def unsent_text() -> str:
    return ("This model does not take a reasoning level, so HyperRelay sent "
            "your message without one.")


def changed_text(asked: str, sent: str) -> str:
    return (f'This model cannot use the "{asked}" reasoning level, so HyperRelay '
            f'sent your message with "{sent}" instead.')


def picked_level(raw_request_effort: str | None, agent_parameters: dict | None) -> str:
    """The level the person sent with this message, else the one saved on the
    agent, lowercased; ``""`` when neither names a level."""
    raw = str(raw_request_effort or "").strip().lower()
    saved = str((agent_parameters or {}).get("reasoning_effort") or "").strip().lower()
    word = raw or saved
    return "" if word in _NOT_A_PICK else word


def note_picked_level(data: dict, agent_cfg: dict | None, model_config: ModelConfig) -> ModelConfig:
    """The parser's call: *model_config* carrying the person's level word and
    a key unique to this request (the no-chat-id dedupe), else unchanged."""
    word = picked_level((data or {}).get("effort_level", ""), (agent_cfg or {}).get("parameters"))
    if not word:
        return model_config
    return dataclasses.replace(model_config, effort_picked=word, notice_key=uuid.uuid4().hex)


def reset_reasoning_notice_memory() -> None:
    """Forget which notices were shown (tests; a restarted server starts empty)."""
    with _LOCK:
        _NOTICE_TOLD.clear()


def _word(value) -> str:
    return str(value or "").strip().lower()


# The wire routes a bridge names when it taps (one per request shape).
WIRE_CHAT = "chat"            # Chat Completions: OpenAI-compatible, xAI chat, DeepSeek
WIRE_RESPONSES = "responses"  # the Responses API: OpenAI, xAI with search
WIRE_ANTHROPIC = "anthropic"
WIRE_GOOGLE = "google"        # the google-genai SDK params
WIRE_VERTEX = "vertex"        # the Vertex request body (bytes)


def wire_reasoning(route: str, params) -> tuple[bool, str] | None:
    """``(sent, word)`` read from *params*, the request a bridge built for
    *route*: whether it carries a reasoning level at all, and the level word
    when the field is a word (``""`` for a thinking budget). Pure: reads only.
    ``None`` for a route it does not know (then nothing is said)."""
    if route == WIRE_CHAT:
        word = _word(params.get("reasoning_effort"))
        return bool(word), word
    if route == WIRE_RESPONSES:
        word = _word((params.get("reasoning") or {}).get("effort"))
        return bool(word), word
    if route == WIRE_ANTHROPIC:
        word = _word((params.get("output_config") or {}).get("effort"))
        thinking = params.get("thinking") or {}
        return bool(word) or thinking.get("type") in ("adaptive", "enabled"), word
    if route == WIRE_GOOGLE:
        return getattr(params.get("config"), "thinking_config", None) is not None, ""
    if route == WIRE_VERTEX:
        body = json.loads(params) if isinstance(params, (bytes, str)) else params
        return "thinkingConfig" in (body.get("generationConfig") or {}), ""
    return None


class WireTap:
    """One request's pending check: the level asked, where the told-once
    memory keeps it, and the text once the bridge's request was read."""

    __slots__ = ("asked", "scope", "model_id", "read", "text")

    def __init__(self, asked: str, scope: str, model_id: str) -> None:
        self.asked, self.scope, self.model_id = asked, scope, model_id
        self.read = False
        self.text = ""


def _asked(cfg) -> str:
    asked = cfg.effort_picked or (_word(cfg.effort_asked) if cfg.provider is Provider.OPENAI else "")
    return "" if asked in _NOT_A_PICK else asked


def _remember(key) -> None:
    """Record *key* in the bounded told-once table; the caller holds _LOCK."""
    while len(_NOTICE_TOLD) >= _NOTICE_TOLD_MAX:
        _NOTICE_TOLD.pop(next(iter(_NOTICE_TOLD)), None)
    _NOTICE_TOLD[key] = None


def arm_reasoning_notice(context) -> WireTap | None:
    """The tap for this request, or ``None`` when there is nothing to check:
    no level chosen, or this chat (or message) was already checked for this
    model and level. *context* is a ``turn_handler.TurnContext``."""
    cfg = context.model_config
    asked = _asked(cfg)
    if not asked:
        return None
    chat = str(getattr(context, "session_id", "") or "")
    scope = chat or ("request:" + cfg.notice_key if cfg.notice_key else "")
    if scope:
        with _LOCK:
            if ("asked", scope, cfg.model_id, asked) in _NOTICE_TOLD:
                return None
    return WireTap(asked, scope, cfg.model_id)


def tap_wire(context, route: str, params) -> None:
    """A bridge's call on the request it just built. A no-op unless the
    dispatch armed this request; reads the first build only (a retry sends
    the same request again). Never raises: a notice must never break the send."""
    tap = getattr(context, "wire_tap", None)
    if not isinstance(tap, WireTap) or tap.read:
        return
    tap.read = True
    try:
        wire = wire_reasoning(route, params)
    except Exception:
        _log.debug("reasoning notice: the %s request could not be read", route, exc_info=True)
        return
    if wire is None:
        return
    sent, word = wire
    if not sent:
        text = unsent_text()
    elif word and word != tap.asked:
        text = changed_text(tap.asked, word)
    else:
        text = ""
    if not tap.scope:
        tap.text = text          # nothing to remember it against: told this once
        return
    with _LOCK:
        _remember(("asked", tap.scope, tap.model_id, tap.asked))
        told = ("text", tap.scope, tap.model_id, text)
        if text and told not in _NOTICE_TOLD:
            _remember(told)
            tap.text = text


def take_reasoning_notice(tap: WireTap | None) -> str:
    """The text to show now, or ``""``; a text is handed out once."""
    if tap is None or not tap.text:
        return ""
    text, tap.text = tap.text, ""
    return text
