"""
Stream Request Parser
=====================
Owns all request-deserialization and parameter-assembly logic for the
Rebuild engine's stream mode.  Reads an incoming HTTP request dict and
produces an ``AgentLoopConfig`` ready for dispatch, or an error dict when
validation fails.

Extracted from ``engine_rebuild_stream.py`` as part of the SB-2.9 K2
decomposition to keep each module under the Section 9 anti-monolith ceiling.

keypool-c1d: a request with ``continue_of: <entry_id>`` (and optionally
``continue_key: <the pool key's id>``) carries a paused reply on instead of
sending a new message. It needs no ``message``: the question is the one that
reply answers, no new user turn is added, and the reply itself is left out of
the history (its text is the kept text the pool continues from). The checks
here are read-only; the route claims the reply under the chat file's lock.
"""
# The pictures a turn carries live in stream_request_images (keypool-c1d, sec-9);
# a Continue's checks and turn in stream_request_continue (keypool-c1f-fix, sec-9).

import dataclasses
import json
import logging
import os
import re
from pathlib import Path

from server.engine_rebuild.agent_capabilities import (
    model_supports_tool_calling,
    model_supports_web_search,
)
from server.engine_rebuild.agent_loop import AgentLoopConfig
from server.engine_rebuild.assembler import PromptCompilationConfig
from server.engine_rebuild.makeup.resolve import chat_picks, makeup_owner, resolve_makeup, with_chat_params
from server.engine_rebuild.chat_history_loader import load_chat_history
from server.engine_rebuild.mention_expand import attach_mention_parts, expand_mentions
from server.engine_rebuild import mode_state
from server.engine_rebuild import model_notes
from server.engine_rebuild.model_notes import clock_note, ide_event_words, join_note
from server.engine_rebuild.model_router import Provider, get_model_config
from server.engine_rebuild.permission_engine import SessionPermConfig
from server.engine_rebuild.presentation import resolve_output_style
from server.engine_rebuild.sampling import sampling_for
from server.engine_rebuild.session_ids import sanitize_session_component
from server.engine_rebuild.thinking_config import resolve_thinking_config
from server.engine_rebuild.token_budget import TokenBudget, parse_token_target
from server.engine_rebuild.tool_base import BaseTool
from server.engine_rebuild.tool_registry import build_session_registry
from server.engine_rebuild.tool_schema_cache import ToolSchemaCache
from server.engine_rebuild.tool_turn_history import thinking_on
from server.engine_rebuild.web_search_gate import strip_disabled_web_search
from server.engine_rebuild.web_search_delegate import should_offer_web_search
from server.engine_rebuild.workload import classify_workload
from server.routes.shared_state import state
from server.routes.stream_request_continue import (
    continue_pictures, continue_request, continue_turn, with_picture_notes,
)
from server.routes.stream_request_effort import apply_effort_and_reply
from server.routes.stream_send_target import resolve_send_target, settle_vertex_project
from server.routes.stream_request_images import (  # noqa: F401 -- re-exported (keypool-c1d)
    _AT_FILE_RE, _IMAGE_EXTS, _MIME_MAP, _inject_content_parts, _inject_image_attachments,
    _resolve_at_image_refs,
)

_log = logging.getLogger(__name__)


# Provider classes that may stream WITHOUT an api_key (local endpoints).
# ARMED by B6-a1 with the three local classes -- the ONE keyless truth that
# every gate consults (this parser 400 at :594, the roster-save gate in
# agent_manager.add_agent, and the openai_stream entry guard). Data-driven on
# the RAW record provider string (spec Sec 5 "one keyless rule, every gate").
KEYLESS_PROVIDERS: frozenset[str] = frozenset({"ollama", "lmstudio", "openai_compat"})

# Provider classes whose SAVED model record needs no api_key: the keyless
# classes above, plus Claude Code, which signs in through its own SDK and
# never streams through this parser (keypool-b2b, b1 nit 3; ADR-072: the
# record checks in server/agent_record_validation.py read this set and name
# no provider themselves).
NO_SAVED_KEY_PROVIDERS: frozenset[str] = KEYLESS_PROVIDERS | frozenset({"claude_code"})


# ===================================================================
# Session identity & tool schema helpers (Sprint 3L-delta)
# ===================================================================


def _resolve_session_id(data: dict) -> str:
    """Stable, storage-safe session id. Track-3 S2: key on the chat's minted
    chat_uuid (the durable spine) when available; fall back to the legacy
    name-derived synthetic ONLY for a pre-mint bare/absent chat (transitional --
    Track-1's sanitize defense covers that path until S2 fully retires it).

    An explicit caller-supplied session_id still wins (passed through, sanitized).
    """
    sid = data.get("session_id")
    if not sid:
        from server.engine_rebuild.edit_log import resolve_chat_uuid
        chat_file = data.get("chat", "default.json")
        chat_uuid = resolve_chat_uuid(chat_file)
        if chat_uuid:
            return chat_uuid                      # exact, opaque, collision-free
        agent_id = data.get("agent_id") or "default"
        sid = f"{chat_file.removesuffix('.json')}__{agent_id}"   # transitional fallback
    return sanitize_session_component(sid) or "default"


def _seed_session_mode(data: dict, preview: bool = False) -> str:
    """C2 Slice D: seed mode_state from the request's interaction_mode. Returns the canonical
    mode. Keyed on _resolve_session_id (the id the dispatcher + /set-mode + /stop share).
    ADR-065: this seed is LIVE-authoritative -- apply_yolo + the Stage-1.5 availability
    gate read mode_state at every dispatch (the former yolo force-stamp short-circuit
    that made this seed inert was eliminated). toolsfirst S5: a mode the AI set stands
    until the person changes the selector -- the request's `mode_change` counter
    (mode_state.seed_from_page). *preview* answers the same without seeding (the offer)."""
    d = data or {}
    args = (_resolve_session_id(d), d.get("interaction_mode"), d.get("mode_change"))
    return mode_state.seed_preview(*args) if preview else mode_state.seed_from_page(*args)


# Module-level singleton: shared across every chat turn in this worker process.
# Schemas are keyed by (tool_name, schema_version); version=1 corresponds to
# the current render format produced by _tool_to_schema below. Bump the
# version literal if BaseTool adds fields that change the wire shape.
_TOOL_SCHEMA_CACHE = ToolSchemaCache()


def _tool_to_schema(tool: BaseTool) -> dict:
    """Convert a BaseTool instance to an Anthropic-shape tool schema dict.

    Reads through _TOOL_SCHEMA_CACHE on every call. A cached entry is
    unwrapped from its MappingProxyType view into a mutable dict so callers
    downstream that mutate the result (e.g. provider-specific shaping
    passes) do not write into the cache's backing store.
    """
    cached = _TOOL_SCHEMA_CACHE.get(tool.name, 1)
    if cached is not None:
        return dict(cached)
    schema = {
        "name": tool.name,
        "description": tool.description(),
        "input_schema": tool.input_schema(),
    }
    _TOOL_SCHEMA_CACHE.put(tool.name, 1, schema)
    return schema


PARALLEL_FEATURE = "parallel_tool_execution"
_warned_unreadable_config = False


def _load_feature_flags() -> frozenset[str]:
    """Return True-valued feature flag keys from relay/config.json, read per
    run (a Settings change takes effect on the next message).

    Missing config, malformed JSON, or missing feature_flags key resolve to
    no flags -- the chat turn must not 500 because a config file drifted.

    toolsfirst S1: calls the model sends together that only read run together
    (``parallel_tool_execution``) unless the person's ``tools.parallel_reads``
    setting is ``false`` -- absent, unreadable or not a bool reads as on, and
    the setting decides over the old flag either way.
    """
    global _warned_unreadable_config
    raw = {}
    try:
        cfg_path = Path(state.relay_dir or "./relay") / "config.json"
        raw = json.loads(cfg_path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        raw = {}
    except (json.JSONDecodeError, OSError, UnicodeDecodeError) as exc:
        if not _warned_unreadable_config:
            _warned_unreadable_config = True
            _log.warning("relay config.json could not be read (%s); feature flags off, "
                         "parallel reads on", exc)
    raw = raw if isinstance(raw, dict) else {}
    flags = raw.get("feature_flags")
    found = {k for k, v in flags.items() if v is True} if isinstance(flags, dict) else set()
    tools = raw.get("tools")
    if isinstance(tools, dict) and tools.get("parallel_reads") is False:
        found.discard(PARALLEL_FEATURE)
    else:
        found.add(PARALLEL_FEATURE)
    return frozenset(found)


def _load_yolo_mode() -> bool:
    """Read feature_flags.agentic_auto_approve from relay/config.json.

    Returns False when the flag is absent or the config cannot be read.
    The default is False: the engine asks for explicit approval before
    running dangerous tool invocations.  Operators opt the session into
    full auto-approval by either:

    - Selecting the "Auto" mode from the chat-mode dropdown at the top of
      the chat panel (the UI channel introduced by the SB-0.2 frontend
      slice).  This stamps ``auto_approve: true`` in the request payload,
      which the request-parsing path checks first and treats as authoritative
      over this config-file default.
    - Setting ``feature_flags.agentic_auto_approve: true`` explicitly in
      ``relay/config.json``.  This is the operator-level persistent override
      for automated or non-interactive sessions.

    Lead Architect 2026-04-23 adjudication axis 2.2: yolo NEVER defaults
    True.  User consent requires an explicit UI action or a deliberate
    operator config change.

    IOU RESOLVED (ADR-065, 2026-07-21): the frontend force-stamp and the
    apply_yolo yolo short-circuit are both eliminated -- approval follows the
    LIVE session mode only. This flag survives solely as the operator-level
    external_include consent gate; it no longer blanket-auto-approves anything.
    """
    try:
        relay_dir = state.relay_dir or "./relay"
        cfg_path = Path(relay_dir) / "config.json"
        raw = json.loads(cfg_path.read_text(encoding="utf-8"))
        return bool(raw.get("feature_flags", {}).get("agentic_auto_approve", False))
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return False


def _resolve_yolo(data: dict) -> bool:
    """Payload first: the UI toggle wins turn by turn (an explicit False beats
    a True in relay/config.json and the other way round); the config is the
    fallback (``_load_yolo_mode``)."""
    return bool(data.get("auto_approve")) if "auto_approve" in data else _load_yolo_mode()


# ===================================================================
# Chat history loading (Team Protocol attribution)
# ===================================================================

_THOUGHT_PATTERN = re.compile(
    r"<(?:thought|thinking)>.*?</(?:thought|thinking)>", re.DOTALL
)


def _team_label(author, msg: dict) -> str:
    """modelname: a teammate's attribution -- ``<author> (<model name>)`` when
    the saved turn names the model that wrote it, else the author alone (an
    old turn: never a guessed model). Built only from what the turn saved, so
    an old turn's bytes never change. Brackets and line breaks in the model
    name are dropped so it can never close the prefix early."""
    raw = msg.get("model_name")
    name = " ".join(raw.replace("[", "").replace("]", "").split()) if isinstance(raw, str) else ""
    if not name or name.lower() == str(author).strip().lower():
        return f"{author}"
    return f"{author} ({name})"


def _load_chat_history(
    chat_filename: str, target_agent_id: str, exclude_id: str = ""
) -> tuple[dict, ...]:
    """Load chat JSON and convert to attributed, alternation-safe messages.

    Applies the Team Protocol:
      - User messages -> role: "user"
      - Target agent's own responses -> role: "assistant"
      - Other agents' responses -> role: "user" with "[Team -- {name}]:" prefix
      - Consecutive same-role messages merged for API alternation compliance
      - Thought/thinking blocks stripped from all assistant content

    Sprint 12.7 Failure-Persistence: the raw read is delegated to
    ``chat_history_loader.load_chat_history`` with ``exclude_errors=True``
    so role='error' entries (persisted by ``_persist_error_entry``) are
    filtered out of LLM-context construction at the canonical
    single-point-of-filter. LA verbatim 2026-05-22: "user visual ONLY".

    keypool-c1d: ``exclude_id`` (a Continue's paused reply) is left out.

    toolsfirst S1: each of the person's messages starts with its clock note,
    rendered from the entry's own saved ``timestamp`` (``model_notes``), so
    the history replays byte for byte and ``system`` carries no clock.
    """
    return _history_and_last_words(chat_filename, target_agent_id, exclude_id)[0]


def _history_and_last_words(
    chat_filename: str, target_agent_id: str, exclude_id: str = ""
) -> tuple[tuple[dict, ...], dict | None]:
    """``_load_chat_history``'s messages, and -- when the LAST entry sent is
    the person's (else None) -- ``{"words": as typed, "note": its own clock
    note}``: how ``_conversation`` knows the send already saved the turn,
    and the note a picture turn keeps in front of its parts."""
    chat_path = Path(state.chats_dir) / chat_filename
    raw = load_chat_history(chat_path, exclude_errors=True)
    if not raw:
        return (), None

    classified: list[dict] = []
    for msg in raw:
        if not isinstance(msg, dict) or (exclude_id and msg.get("id") == exclude_id):
            continue
        # User message (``words``: as typed, read once below, never sent)
        if msg.get("sender") == "User":
            text = msg.get("message", "")
            if text:
                note = clock_note(msg.get("timestamp"))
                classified.append({"role": "user", "words": text, "note": note,
                                   "content": join_note(note, text)})
            continue
        # IDE runtime event -- appended by persist_ide_event on successful reverts
        # and other HyperRelay workspace lifecycle actions.  Classified as user-role
        # with a distinct voice prefix so the active LLM receives accurate state
        # context about actions that occurred outside its own tool calls.
        if msg.get("role") == "ide_event":
            parts = msg.get("content", [])
            if isinstance(parts, list):
                text = " ".join(
                    p.get("text", "") for p in parts
                    if isinstance(p, dict) and p.get("type") == "text"
                )
            else:
                text = str(parts)
            text = text.strip()
            if not text:
                continue
            # model_notes delivers its notes live with these same words.
            classified.append({"role": "user", "content": ide_event_words(text)})
            continue
        # Assistant message
        if msg.get("role") == "assistant":
            parts = msg.get("content", [])
            if isinstance(parts, list):
                text = " ".join(
                    p.get("text", "") for p in parts
                    if isinstance(p, dict) and p.get("type") == "text"
                )
            else:
                text = str(parts)
            text = _THOUGHT_PATTERN.sub("", text).strip()
            if not text:
                continue
            if msg.get("agent_id") == target_agent_id:
                classified.append({"role": "assistant", "content": text})
            else:
                author = msg.get("author", "Agent")
                classified.append(
                    {"role": "user", "content": f"[Team -- {_team_label(author, msg)}]:\n{text}"}
                )

    last = classified[-1] if classified and "words" in classified[-1] else None
    last_words = {"words": last["words"], "note": last["note"]} if last else None
    # Merge consecutive same-role messages for strict alternation
    merged: list[dict] = []
    for entry in classified:
        if merged and merged[-1]["role"] == entry["role"]:
            merged[-1]["content"] += "\n\n" + entry["content"]
        else:
            merged.append({"role": entry["role"], "content": entry["content"]})

    return tuple(merged), last_words


# ===================================================================
# Request parsing
# ===================================================================

def _resolve_agent_config(data: dict) -> dict | None:
    """Look up the agent config from the agent manager.

    Uses ``agent_id`` from the request if present, otherwise falls back
    to the currently active agent -- mirroring the Stable engine's
    resolution pattern in ``agents_chat.py``.
    """
    try:
        agent_manager = state.get_agent_manager(state.relay_dir)
        agent_manager.reload()
        agent_id = data.get("agent_id")
        if agent_id:
            return agent_manager.get_agent(agent_id)
        return agent_manager.get_active_agent()
    except Exception:
        return None


def _accepted_provider_names() -> tuple[str, ...]:
    """Provider names a request may name, derived from the Provider enum."""
    return tuple(p.value for p in Provider if p is not Provider.UNKNOWN)


def _unknown_provider_error(provider) -> dict:
    """providerguard D1: a plain 400 body for a provider name we do not know."""
    choices = ", ".join(_accepted_provider_names())
    return {
        "error": "unknown_provider",
        "field": "provider",
        "message": f"Unknown provider '{provider}'. Choose one of: {choices}.",
    }


def _conversation(chat_filename: str, agent_id: str, message: str,
                  continue_of) -> tuple[tuple[dict, ...], str]:
    """The attributed history and the turn being sent. A Continue
    (keypool-c1d) adds no user turn and leaves its paused reply out: that
    reply is the kept text the pool carries on.

    toolsfirst S1: the page saves the person's words (``/api/send``) before it
    asks for the answer, so when the chat's last entry is those words they
    ARE the turn -- with their clock note -- and are not added a second time
    (they used to reach the model twice, and the next request rewrote that
    message, so its history never read from the cache). Words not saved
    first (the orchestra panel, a failed save) are never replayed, so they
    carry a note from the request's own clock, read once here; a saved entry
    never takes "now". Returns ``(messages, the turn's clock note)`` -- the
    note taken from the newest saved entry itself, never searched for in the
    merged text -- for ``_turn_pictures``."""
    if continue_of is not None:
        history, last = _history_and_last_words(chat_filename, agent_id, continue_of)
        return history, (last or {}).get("note", "")
    history, last = _history_and_last_words(chat_filename, agent_id)
    if last is not None and last.get("words") == message:
        return history, last.get("note", "")
    note = clock_note(model_notes.request_timestamp())   # unsaved: never replayed
    words = join_note(note, message)
    if history and history[-1]["role"] == "user":
        merged_last = history[-1]["content"] + "\n\n" + words
        return history[:-1] + ({"role": "user", "content": merged_last},), note
    return history + ({"role": "user", "content": words},), note


def _keep_clock_note(note: str, after: tuple) -> tuple:
    """toolsfirst S1: the composer's inline parts (a send's, or a Continue's
    saved ones) replace the turn's text; the turn's clock note -- the newest
    saved entry's own, or the request clock's for unsaved words, handed over
    by ``_conversation`` and never searched for in the merged text (the
    person's words may hold a look-alike line) -- stays in front, once."""
    if not note or not after:
        return after
    last = after[-1]
    if (last.get("role") != "user" or not isinstance(last.get("content"), list)
            or any(note in str(p.get("text", "")) for p in last["content"] if isinstance(p, dict))):
        return after
    return after[:-1] + ({**last, "content": [{"type": "text", "text": note}] + last["content"]},)


def _turn_pictures(messages: tuple, data: dict, paused: dict | None,
                   turn_note: str = "") -> tuple[tuple, list[str]]:
    """The pictures the turn carries: a Continue's are the question's saved
    ones (``stream_request_continue.continue_pictures``); a send's come with
    it -- inline ``content_parts`` first, else ``image_attachments``.
    *turn_note*: ``_conversation``'s second value."""
    if paused is not None:
        carried, notes = continue_pictures(messages, paused.get("question_entry") or {})
        return _keep_clock_note(turn_note, carried), notes
    content_parts = data.get("content_parts")
    if content_parts and isinstance(content_parts, list):
        print(f"[ImageInject] Using content_parts ({len(content_parts)} parts) for inline image ordering")
        return _keep_clock_note(turn_note, _inject_content_parts(messages, content_parts)), []
    raw_attachments = data.get("image_attachments", [])
    if raw_attachments:
        print(f"[ImageInject] Fallback: {len(raw_attachments)} image_attachments (non-inline)")
        messages = _inject_image_attachments(messages, raw_attachments)
    return messages, []


def _offered_tool_names(data: dict, registry: dict, model: str, agent_cfg) -> tuple[tuple, bool]:
    """The tool names offered this turn and whether the model searches the web
    natively. An omitted ``enabled_tools`` offers every registered name; an
    explicit ``[]`` offers none. webfinish H3: every seat but a ``claude_code``
    one is offered web_search whatever its source -- native, the delegate, or
    none, when the tool answers one line naming where to set one up -- so the
    AI always sees the tool (``should_offer_web_search``) -- when it can call a
    tool at all: a natively capable model, or one that can emit a tool CALL
    (DEFECT-2: a model that cannot call tools is never offered one). The
    capability bool still feeds the prompt (never model_web_search_capable: the
    Slice-1b landmine); nothing here reads the disk."""
    names = tuple(data["enabled_tools"]) if "enabled_tools" in data else tuple(registry.keys())
    _web_search_capable = model_supports_web_search(model, agent_cfg)
    record = agent_cfg if isinstance(agent_cfg, dict) else None   # fix2 G3: as the model card
    offer = should_offer_web_search(
        agent_cfg, _web_search_capable or model_supports_tool_calling(model, record))
    return strip_disabled_web_search(names, offer), _web_search_capable


def _resolve_model(data: dict, agent_cfg, model: str, provider: str, base_url):
    """The model as this send runs it: ``((model_config, vertex_project,
    thinking_spec, effort_level), None)`` or ``(None, error)``. Moved out of
    ``parse_stream_request`` unchanged (keypool-c1f-fix fold 3, sec-9).

    Record-provider-wins for local (keyless) classes, custom endpoints and
    Vertex: get_model_config is record-LESS and resolves by SHAPE (a local
    id or an Azure deployment name detects UNKNOWN; a bare Gemini id detects
    GOOGLE, which sent a Vertex key to AI Studio -- argonglobal fault 12).
    The record's base_url rides AgentLoopConfig; capabilities stay the
    shape's, only the provider field is corrected."""
    model_config = get_model_config(model)
    if (provider in KEYLESS_PROVIDERS or (base_url or "").strip()
            or provider == Provider.VERTEX.value):
        if provider not in {p.value for p in Provider}:
            return None, _unknown_provider_error(provider)
        model_config = dataclasses.replace(model_config, provider=Provider(provider))
    vertex_project, vertex_err = settle_vertex_project(data, agent_cfg, base_url, model_config)
    if vertex_err is not None:
        return None, vertex_err
    thinking_spec = resolve_thinking_config(model, provider)

    effort_level, model_config, reasoning_err = apply_effort_and_reply(
        data, agent_cfg, model_config, base_url)
    if reasoning_err is not None:
        return None, reasoning_err
    return (model_config, vertex_project, thinking_spec, effort_level), None


def _tools_and_prompt(data: dict, message: str, target, agent_cfg, ctx: dict,
                      project_root: str) -> tuple[PromptCompilationConfig, tuple]:
    """The prompt compilation config and the tools offered this turn, as
    schema dicts. Moved out of ``parse_stream_request`` unchanged
    (keypool-c1f-fix fold 3, sec-9)."""
    provider, model = target[0], target[1]
    # -- Extract role/identity fields from agent config
    role_id = "default"
    agent_display_name = ""
    if agent_cfg:
        role_id = agent_cfg.get("current_role_id") or agent_cfg.get("role_id") or "default"
        agent_display_name = agent_cfg.get("name", "")
    style_name = data.get("output_style_name")
    output_style = resolve_output_style(style_name) if style_name else None

    # -- Build per-session tool registry up front so an omitted enabled_tools
    # field can default to every registered name.  Explicit [] means "no
    # tools this turn" and is respected; a present list filters as supplied.
    session_perm_config = SessionPermConfig(
        working_dir=project_root,
        yolo_mode=_resolve_yolo(data),
        user_turn_text=message or "",   # a Continue's: the question it answers (c1d fold 8)
    )
    # C2 Slice E2b go-live: thread the request's normalized mode into the offered-side
    # registry so AXIS-1 availability gates the wire tool list by the user's mode. The seed
    # (engine_rebuild_stream) applies the rule this previews (mode_state.seed_preview), so
    # offered_mode == seeded_mode for the same request -> offered and executable sets agree.
    offered_mode = _seed_session_mode(data, preview=True)
    registry = build_session_registry(
        session_perm_config,
        output_schema=None,
        is_noninteractive=False,
        mode=offered_mode,
    )

    # The soul, dreams and diary belong to the profile whose make-up this is.
    _record_id = agent_cfg.get("id") if isinstance(agent_cfg, dict) else None
    _owner = _record_id if isinstance(_record_id, str) and _record_id else data.get("agent_id", "")
    # aimakeup b1: a per-profile tool (the diary) says whether this profile gets it.
    for _name in [n for n, t in registry.items()
                  if callable(getattr(t, "offered_for", None)) and not t.offered_for(_owner)]:
        registry.pop(_name)
    enabled_tool_names, _web_search_capable = _offered_tool_names(data, registry, model, agent_cfg)

    # aimakeup b1: chat > seat (override on) > profile > default, one call (makeup/resolve.py).
    makeup = resolve_makeup(agent_cfg, state.relay_dir, state.chats_dir, data.get("chat"), _owner)
    picks = chat_picks(agent_cfg, state.relay_dir, state.chats_dir, data.get("chat"), _owner, data.get("project_root", project_root))  # persona c2a: chat > seat > profile

    compilation_config = PromptCompilationConfig(
        agent_name=data.get("agent_name", "default"),
        agent_id=data.get("agent_id", ""),
        provider=provider,
        model=model,
        project_root=data.get("project_root", project_root),
        relay_dir=state.relay_dir or data.get("relay_dir", ""),
        enabled_tools=enabled_tool_names,
        session_context=ctx,
        output_style=output_style,
        language_preference=data.get("language_preference"),
        role_id=picks["role"] if picks["from"].get("role") != "profile" else role_id,
        agent_display_name=agent_display_name,
        # CAPA-1: thread the normalized interaction mode (offered_mode, above) so
        # the PERSONA half of mode-awareness matches the TOOLS half -- the live
        # strict_chat/web_chat/chat fix.  And the web-search-capability bool computed
        # above (the ADR-026 model_supports_web_search axis: Anthropic/Google/OpenAI/xAI
        # capable, DeepSeek + keyless classes not) -- the assembler reads it as DATA and
        # never re-derives capability (never model_web_search_capable: that returns
        # False for Anthropic/Google, the documented Slice-1b landmine).
        interaction_mode=offered_mode,
        web_search_capable=_web_search_capable,
        session_registry=registry,  # skills-product-a: self_improvement lists only these
        makeup=makeup,
        makeup_agent_id=makeup_owner(_record_id, _owner, picks),
    )

    # -- Filter to resolved names and produce Anthropic schema dicts
    requested = set(enabled_tool_names)
    filtered_tools = [tool for name, tool in registry.items() if name in requested]
    return compilation_config, tuple(_tool_to_schema(t) for t in filtered_tools)


def parse_stream_request(data: dict) -> tuple[AgentLoopConfig | None, str | None, dict | None]:
    """Validate and transform a stream-mode request into an AgentLoopConfig.

    Returns ``(config, api_key, None)`` on success or
    ``(None, None, error_dict)`` on validation failure.

    When ``provider``, ``model``, or ``api_key`` are absent from the
    request body, they are resolved from the agent roster via agent_id
    (or the active agent).  This matches the Stable engine's pattern
    where the frontend sends ``agent_id`` and the server looks up the
    rest. A Continue's checks and turn: ``stream_request_continue``.
    """
    message = data.get("message")
    continue_of = data.get("continue_of")
    if not message and continue_of is None:
        return None, None, {"error": "missing_field", "field": "message"}

    # -- Resolve agent config unconditionally (needed for role + provider fields);
    # body fields win; a refusal "try again" is checked first (refusalnotice F2)
    agent_cfg = with_chat_params(_resolve_agent_config(data), state.chats_dir, data)  # persona d1: chat first
    target, target_err = resolve_send_target(data, agent_cfg)
    if target_err is not None:
        return None, None, target_err
    provider, model, api_key, base_url = target
    paused = None
    if continue_of is not None:                      # keypool-c1d: a Continue
        paused, continue_err = continue_turn(data, target)
        if continue_err is not None:
            return None, None, continue_err
        message = paused["question"]

    if not provider:
        return None, None, {"error": "missing_field", "field": "provider"}
    if not model:
        return None, None, {"error": "missing_field", "field": "model"}
    if not api_key and provider not in KEYLESS_PROVIDERS:
        return None, None, {"error": "missing_field", "field": "api_key"}

    # -- Model capabilities, the thinking spec and the effort level
    resolved, resolve_err = _resolve_model(data, agent_cfg, model, provider, base_url)
    if resolve_err is not None:
        return None, None, resolve_err
    model_config, vertex_project, thinking_spec, effort_level = resolved

    # -- Workload classification from session_context
    ctx = dict(data.get("session_context", {}))
    # Thread the UI relay toggle into the section-builder context so the
    # relay protocol block is suppressed at prompt-compile time when the
    # user has disabled relay.  Without this, the model still sees the
    # handoff directory and attempts [!slug] emissions even though the
    # server and frontend gates would later refuse them.
    if "relayEnabled" in data:
        ctx["relay_enabled"] = bool(data.get("relayEnabled"))
    workload = classify_workload(
        is_interactive=ctx.get("is_interactive", True),
        is_background=ctx.get("is_background", False),
    )

    # -- Token budget from message text
    budget_target = parse_token_target(message)
    token_budget = TokenBudget(target_tokens=budget_target) if budget_target else None

    # -- Conversation: load attributed chat history + current message
    messages, turn_note = _conversation(data.get("chat", "default.json"), data.get("agent_id", ""),
                                        message, continue_of)

    # Resolve project root from the server's active state.  Using os.getcwd()
    # here would hash to a different session key than the canonical active
    # project root, desynchronising the dispatcher's session ledger from the
    # session the rest of the stack observes.
    _get_root = state.get_active_project_root
    resolved_project_root = _get_root() if callable(_get_root) else (state.active_project_root or os.getcwd())

    # -- Prompt compilation config and the tools offered this turn
    compilation_config, tool_schemas = _tools_and_prompt(data, message, target, agent_cfg, ctx,
                                                         resolved_project_root)

    # -- Resolve session identity (stable across turns for staging + storage)
    session_id = _resolve_session_id(data)

    messages, picture_notes = _turn_pictures(messages, data, paused, turn_note)
    messages = _resolve_at_image_refs(messages, resolved_project_root)
    # mentionexpand: the person's @-mentions become typed parts on this turn,
    # here and nowhere else, so every provider gets the same files.
    mentions = with_picture_notes(
        expand_mentions(message, resolved_project_root, model_config.context_window), picture_notes)
    messages = attach_mention_parts(messages, mentions)
    messages, continue_err = continue_request(
        messages, paused, model_config, tool_schemas,
        thinking=thinking_on(thinking_spec, effort_level, model_config))
    if continue_err is not None:
        return None, None, continue_err

    loop_config = AgentLoopConfig(
        compilation_config=compilation_config,
        model_config=model_config,
        thinking_spec=thinking_spec,
        effort_level=effort_level,
        workload_kind=workload,
        messages=messages,
        enabled_tools=tool_schemas,
        token_budget=token_budget,
        session_id=session_id,
        max_turns=data.get("max_turns", 10),
        base_url=(base_url or "").strip(),
        vertex_project=vertex_project, key_pool=target.pool,  # keypool-a2: None = single key
        mention_notes=mentions.notes,
        # aimakeup-d: the person's temperature and top-p, against this model's profile
        sampling=sampling_for(agent_cfg.get("parameters") if isinstance(agent_cfg, dict) else None,
                              model_config),
    )

    return loop_config, api_key, None
