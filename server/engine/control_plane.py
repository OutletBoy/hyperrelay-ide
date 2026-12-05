"""
HyperRelay Control Plane
========================
Canonical state mutation handlers shared across IDE, API, and Telegram entrypoints.

Phase 1 scope:
- chat.switch
- mode.set
- relay.set
- agent.set_active

Design goals:
- Single execution path for state writes
- Centralized validation
- Consistent session_state.json persistence
- Consistent Telegram bridge state synchronization
"""

from __future__ import annotations

from typing import Any, Dict, Optional

VALID_INTERACTION_MODES = ("strict_chat", "chat", "code", "heartbeat", "semiauto", "auto")


def _emit_state_delta(*, delta: Dict[str, Any], state: Dict[str, Any], source: str) -> None:
    """Best-effort broadcast of bridge state deltas to the shared SSE stream."""
    try:
        from server.engine.stream_broker import StreamBroker

        broker = StreamBroker.get_instance()
        broker.broadcast_state_delta(delta=delta, state=state, source=source)
    except Exception:
        # Never break command execution due to observability event failures.
        pass


def _emit_command_ack(
    *,
    command: str,
    ok: bool,
    source: str,
    details: Optional[Dict[str, Any]] = None,
    error: str = "",
) -> None:
    """Best-effort command acknowledgement broadcast."""
    try:
        from server.engine.stream_broker import StreamBroker

        broker = StreamBroker.get_instance()
        broker.broadcast_command_ack(
            command=command,
            ok=ok,
            source=source,
            details=details,
            error=error,
        )
    except Exception:
        # Never break command execution due to observability event failures.
        pass


def normalize_state_patch(raw_patch: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Validate and normalize a state patch payload.

    Accepted keys:
    - chat: str
    - mode: one of VALID_INTERACTION_MODES
    - agent: str
    - relay: bool

    Returns a sanitized dict containing only valid keys.
    """
    if not isinstance(raw_patch, dict):
        return {}

    patch: Dict[str, Any] = {}

    if "chat" in raw_patch and isinstance(raw_patch["chat"], str):
        patch["chat"] = raw_patch["chat"]

    mode = raw_patch.get("mode")
    if mode in VALID_INTERACTION_MODES:
        patch["mode"] = mode

    if "agent" in raw_patch and isinstance(raw_patch["agent"], str):
        patch["agent"] = raw_patch["agent"]

    if "relay" in raw_patch and isinstance(raw_patch["relay"], bool):
        patch["relay"] = raw_patch["relay"]

    # Sprint 12.7 HOTFIX-context-toggle-persist (LA verbatim 2026-05-22:
    # "all options within the chat window should remain as they were upon
    # refresh or server restart/crash").  Two context-injection toggles
    # from relay-orchestrator.js (includeFileTree / includeActiveFile) now
    # round-trip through session_state.json so they survive server restart
    # the same way agent / mode / relay / chat already do.  Frontend
    # mirrors them to localStorage for refresh survival; this patch
    # accepts them server-side for restart survival.
    if "include_file_tree" in raw_patch and isinstance(raw_patch["include_file_tree"], bool):
        patch["include_file_tree"] = raw_patch["include_file_tree"]

    if "include_active_file" in raw_patch and isinstance(raw_patch["include_active_file"], bool):
        patch["include_active_file"] = raw_patch["include_active_file"]

    return patch


def apply_state_patch(
    relay_dir: str,
    server_port: int,
    raw_patch: Optional[Dict[str, Any]],
    *,
    require_bridge_running: bool = False,
    sync_relay_runtime: bool = False,
    project_root: Optional[str] = None,
    command_label: str = "state.patch",
) -> Dict[str, Any]:
    """Apply a normalized state patch to canonical persistence + bridge state.

    Behavior:
    1) Validate/normalize patch
    2) Optionally enforce running bridge (for bridge-gated callers)
    3) Optionally sync live relay runtime state
    4) Persist to relay/session_state.json
    5) Mirror to TelegramBridgeState

    Returns the applied sanitized patch.
    """
    patch = normalize_state_patch(raw_patch)

    # Lazy imports avoid heavy module dependencies during startup.
    from server.engine.telegram_bridge import get_bridge_manager, write_session_state

    mgr = get_bridge_manager(relay_dir, server_port)
    if require_bridge_running and not mgr.is_running:
        error_msg = "Telegram bridge is not running"
        _emit_command_ack(
            command=command_label,
            ok=False,
            source="control_plane.apply_state_patch",
            error=error_msg,
        )
        raise ValueError(error_msg)

    if not patch:
        return {}

    if sync_relay_runtime and "relay" in patch:
        if not project_root:
            raise ValueError("project_root is required when sync_relay_runtime=True")
        from server.engine.relay_state import set_relay_enabled
        set_relay_enabled(project_root, patch["relay"])

    write_session_state(relay_dir, **patch)

    # Mirror into bridge state using guarded public properties.
    state = mgr.state
    if "chat" in patch:
        state.current_chat = patch["chat"]
    if "mode" in patch:
        state.interaction_mode = patch["mode"]
    if "agent" in patch:
        state.current_agent_id = patch["agent"]
    if "relay" in patch:
        state.relay_enabled = patch["relay"]

    # Sprint 12.7 HOTFIX-state-delta-scope (LA-prescribed 2026-05-22):
    # Broadcast ONLY the fields this patch mutated.  Prior behavior
    # passed the full snapshot which caused this race:
    #
    #   T0   : user selects new agent -> setActiveAgent POSTs
    #          /api/agents/active (in flight)
    #   T0+d : user clicks relay toggle -> /api/relay/state POST
    #          arrives at server FIRST
    #   T0+d': /api/relay/state apply_state_patch({"relay": ...})
    #          runs.  state.current_agent_id is STILL stale (the
    #          /api/agents/active POST hasn't been processed).
    #          Full-snapshot broadcast carried the stale agent.
    #   T0+d'': Frontend _handleDeltaEvent saw payload.state (full
    #          snapshot), applied it -- including the stale agent --
    #          overriding the user's just-clicked dropdown value.
    #
    # LA console paste 2026-05-22 confirmed: broadcast carried
    # state_agent=gemini-3-flash-0pmo (stale) while user had just
    # selected claude-sonnet.  The delta side-channel `state` should
    # mirror what the patch CHANGED -- full-snapshot consumers belong
    # on broadcast_state_snapshot, not on a delta side-channel.
    snapshot = state.snapshot()
    partial_state = {k: snapshot[k] for k in patch if k in snapshot}
    _emit_state_delta(
        delta=patch,
        state=partial_state,
        source="control_plane.apply_state_patch",
    )
    _emit_command_ack(
        command=command_label,
        ok=True,
        source="control_plane.apply_state_patch",
        details={"applied": patch},
    )

    return patch


def set_chat_state(
    relay_dir: str,
    server_port: int,
    chat: str,
    *,
    require_bridge_running: bool = False,
) -> Dict[str, Any]:
    """Canonical handler: chat.switch"""
    if not isinstance(chat, str):
        _emit_command_ack(
            command="chat.switch",
            ok=False,
            source="control_plane.set_chat_state",
            error="chat must be a string",
        )
        raise ValueError("chat must be a string")
    return apply_state_patch(
        relay_dir,
        server_port,
        {"chat": chat},
        require_bridge_running=require_bridge_running,
        command_label="chat.switch",
    )


def set_mode_state(
    relay_dir: str,
    server_port: int,
    mode: str,
    *,
    require_bridge_running: bool = False,
) -> Dict[str, Any]:
    """Canonical handler: mode.set"""
    if mode not in VALID_INTERACTION_MODES:
        _emit_command_ack(
            command="mode.set",
            ok=False,
            source="control_plane.set_mode_state",
            error="Invalid interaction mode",
        )
        raise ValueError("Invalid interaction mode")
    return apply_state_patch(
        relay_dir,
        server_port,
        {"mode": mode},
        require_bridge_running=require_bridge_running,
        command_label="mode.set",
    )


def set_relay_state(
    relay_dir: str,
    server_port: int,
    enabled: bool,
    *,
    project_root: str,
    require_bridge_running: bool = False,
) -> Dict[str, Any]:
    """Canonical handler: relay.set"""
    if not isinstance(enabled, bool):
        _emit_command_ack(
            command="relay.set",
            ok=False,
            source="control_plane.set_relay_state",
            error="enabled must be a boolean",
        )
        raise ValueError("enabled must be a boolean")
    return apply_state_patch(
        relay_dir,
        server_port,
        {"relay": enabled},
        require_bridge_running=require_bridge_running,
        sync_relay_runtime=True,
        project_root=project_root,
        command_label="relay.set",
    )


def set_active_agent_state(
    relay_dir: str,
    server_port: int,
    agent_id: str,
    *,
    require_bridge_running: bool = False,
) -> Dict[str, Any]:
    """Canonical handler: agent.set_active

    Returns:
        {
            "ok": bool,
            "status_code": int,
            "error": str (on failure),
            "active_agent_id": str (on success),
            "applied": dict (on success)
        }
    """
    # Sprint 12.7 HOTFIX-no-model-server-sync 2026-05-22: agent_id="" is
    # a deliberate "clear active agent" request (frontend posts it when
    # user selects "-- No Model Selected --" sentinel).  Only reject
    # None / non-string payloads as malformed.  agent_manager.set_active
    # _agent now handles the empty-string case as an explicit clear.
    if agent_id is None or not isinstance(agent_id, str):
        _emit_command_ack(
            command="agent.set_active",
            ok=False,
            source="control_plane.set_active_agent_state",
            error="Missing agent_id",
        )
        return {
            "ok": False,
            "status_code": 400,
            "error": "Missing agent_id",
        }

    normalized_agent_id = agent_id.strip()

    from server.agent_manager import get_agent_manager

    agent_manager = get_agent_manager(relay_dir)
    success, msg = agent_manager.set_active_agent(normalized_agent_id)
    if not success:
        status_code = 403 if "Summarizer" in msg else 404
        _emit_command_ack(
            command="agent.set_active",
            ok=False,
            source="control_plane.set_active_agent_state",
            error=msg,
        )
        return {
            "ok": False,
            "status_code": status_code,
            "error": msg,
        }

    applied = apply_state_patch(
        relay_dir,
        server_port,
        {"agent": normalized_agent_id},
        require_bridge_running=require_bridge_running,
        command_label="agent.set_active",
    )

    return {
        "ok": True,
        "status_code": 200,
        "active_agent_id": normalized_agent_id,
        "applied": applied,
    }
