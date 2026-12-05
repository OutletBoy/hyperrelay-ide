"""
Stream Persistence
==================
Owns durable write-back of the assistant's response to the chat JSON file,
and resolution of the handoff-dispatch context (source slug, session,
agent manager) that the agent loop needs to evaluate ``[!slug]`` directives.

Both concerns sit between "agent loop finished" and "socket closed" and share
access to the same agent-manager and session-manager state, making them natural
module companions.

Extracted from ``engine_rebuild_stream.py`` as part of the SB-2.9 K2
decomposition to keep each module under the Section 9 anti-monolith ceiling.

Concurrency: ``_persist_assistant_response`` acquires the per-chat-file
lock from ``server.engine_rebuild.chat_file_lock`` around its read-load
+ append + atomic-rename critical section so a concurrent mid-stream
revert (chat truncation or ide-event append against the same chat file)
cannot race the rename and clobber the assistant's appended message.
"""

import logging
import os
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from server.core.chat_io import load_chat_messages, save_chat_messages
from server.engine_rebuild.agent_loop import AgentLoopConfig
from server.engine_rebuild.chat_file_lock import acquire as _acquire_chat_lock
from server.routes.shared_state import state
from server.routes.stream_request_parser import _resolve_agent_config

_log = logging.getLogger(__name__)


def _persist_assistant_response(
    data: dict, config: AgentLoopConfig, content_parts: list[dict],
) -> dict | None:
    """Append the assistant's response to the active chat JSON file.

    Reads the existing chat array, appends a typed message object with
    structured content parts (text + thinking), and writes back atomically
    (temp file + rename) to avoid partial-write corruption.

    Returns a metadata dict ``{"turn_id", "chat", "msg_id"}`` on successful
    durable write, or ``None`` when nothing was persisted (empty content,
    missing chat directory, or write failure).
    """
    if not content_parts:
        return None  # Nothing meaningful to persist

    chat_filename = data.get("chat", "default.json")
    chat_path = Path(state.chats_dir) / chat_filename
    if not chat_path.parent.exists():
        _log.warning("Chat directory does not exist: %s", chat_path.parent)
        return None

    # Serialize the read-modify-write cycle against any concurrent
    # writer for the same chat file (mid-stream chat truncation or
    # ide-event append). The acquire span covers load, append, and
    # atomic rename so a concurrent rename cannot clobber the
    # assistant's appended message.
    with _acquire_chat_lock(str(chat_path)):
        # Read existing history through the chat_io chokepoint: tolerates the
        # wrapped {chat_uuid, messages} envelope AND the legacy bare array and
        # never raises on a bad read (fail-safe -> (None, [])).
        chat_uuid, messages = load_chat_messages(chat_path)

        # Derive turn_id from the last message in the chat
        last_turn = 0
        for msg in reversed(messages):
            if "turn_id" in msg:
                last_turn = msg["turn_id"]
                break

        # Build assistant message in the standard content-part format
        agent_id = data.get("agent_id", "")
        agent_cfg = _resolve_agent_config(data)
        agent_name = (agent_cfg or {}).get("name", agent_id)

        assistant_msg = {
            "id": f"msg_{uuid4().hex[:12]}",
            "role": "assistant",
            "author": agent_name,
            "agent_id": agent_id,
            "content": content_parts,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "model": config.compilation_config.model,
            "turn_id": last_turn + 1,
        }
        messages.append(assistant_msg)

        # Persist through the chat_io chokepoint: format-preserving (keeps the
        # chat_uuid when the chat is wrapped) + atomic (temp file + os.replace,
        # owned by chat_io).
        try:
            save_chat_messages(chat_path, chat_uuid, messages)
        except OSError as exc:
            _log.error("Failed to persist assistant response: %s", exc)
            return None
        _log.info("Persisted assistant response to %s (%d parts)", chat_path.name, len(content_parts))
        return {
            "turn_id": assistant_msg["turn_id"],
            "chat": chat_filename,
            "msg_id": assistant_msg["id"],
        }


def _resolve_handoff_context(data: dict, agent_cfg: dict | None):
    """Return ``(source_slug, session, agent_manager)`` for the agent loop.

    The dispatcher needs these three to evaluate any ``[!slug]`` directive
    the model emits.  Resolution is best-effort: any failure yields a tuple
    of ``None`` values, which disables the handoff hook without affecting
    the rest of the stream.
    """
    # Relay toggle gate: when the user has turned relay OFF in the UI, the
    # frontend stamps relayEnabled=false on the initial turn.  Returning
    # (None, None, None) here disables the dispatch hook for this request,
    # so [!slug] directives render as plain text and no HandoffEvent is
    # emitted.  Follow-up turns posted by the orchestrator inherit the same
    # gate via the frontend's handleRebuildHandoff guard.
    if data.get("relayEnabled") is False:
        _log.info("[Relay-Rebuild] relayEnabled=false -> dispatch disabled for this turn")
        return None, None, None
    # PII scrub (Cluster 8 V2): all HANDOFF_TRACE route diagnostics
    # demoted WARNING->DEBUG.  These emissions can carry filesystem
    # paths, agent_cfg identifiers, chat-file names, and exception
    # reprs (which may serialize wrapped user-data); ops channels must
    # not aggregate them.  DEBUG preserves the trace for in-IDE
    # diagnostics during handoff-flow regression triage.
    _log.debug(
        "[HANDOFF_TRACE route] _resolve_handoff_context entry: "
        "agent_cfg_is_none=%s agent_id_in_data=%r chat_in_data=%r",
        agent_cfg is None,
        data.get("agent_id"),
        data.get("chat"),
    )
    if not agent_cfg:
        _log.debug("[HANDOFF_TRACE route] bail: agent_cfg is None -> (None,None,None)")
        return None, None, None
    source_slug = agent_cfg.get("slug") or None
    _log.debug(
        "[HANDOFF_TRACE route] agent_cfg keys=%r resolved source_slug=%r",
        sorted(list(agent_cfg.keys())) if isinstance(agent_cfg, dict) else type(agent_cfg).__name__,
        source_slug,
    )
    if not source_slug:
        _log.debug("[HANDOFF_TRACE route] bail: no slug on agent_cfg -> (None,None,None)")
        return None, None, None
    try:
        from server.core import get_session_manager
        sm = get_session_manager(state.relay_dir or "./relay")
        chat_file = data.get("chat", "default.json")
        _get_root = state.get_active_project_root
        project_root = _get_root() if callable(_get_root) else (
            state.active_project_root or os.getcwd()
        )
        _log.debug(
            "[HANDOFF_TRACE route] session lookup: relay_dir=%r chat_file=%r project_root=%r",
            state.relay_dir, chat_file, project_root,
        )
        session = sm.get_or_create_session_for_chat(
            chat_file=chat_file,
            project_path=project_root,
            agent_id=data.get("agent_id"),
        )
        _log.debug(
            "[HANDOFF_TRACE route] session resolved: session_is_none=%s",
            session is None,
        )
    except Exception as _exc:
        _log.debug("[HANDOFF_TRACE route] session resolution FAILED: %r", _exc, exc_info=True)
        return source_slug, None, None
    try:
        agent_manager = state.get_agent_manager(state.relay_dir)
        _log.debug(
            "[HANDOFF_TRACE route] agent_manager resolved: is_none=%s",
            agent_manager is None,
        )
    except Exception as _exc:
        _log.debug("[HANDOFF_TRACE route] agent_manager resolution FAILED: %r", _exc)
        agent_manager = None
    _log.debug(
        "[HANDOFF_TRACE route] _resolve_handoff_context exit: "
        "source_slug=%r session_ok=%s agent_manager_ok=%s",
        source_slug, session is not None, agent_manager is not None,
    )
    return source_slug, session, agent_manager
