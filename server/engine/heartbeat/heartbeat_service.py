from __future__ import annotations

import logging
import threading
from pathlib import Path
from typing import Any, Callable, Dict, Optional

from server.engine.stream_broker import StreamBroker
from .paths import resolve_workspace_heartbeat_md_path

logger = logging.getLogger(__name__)

from .config import HeartbeatV2Config
from .heartbeat import Heartbeat


RouteHandlerFactory = Callable[..., Any]

_SERVICE_CACHE: Dict[str, "HeartbeatService"] = {}
_SERVICE_LOCK = threading.RLock()


class HeartbeatService:
    def __init__(
        self,
        project_root: str,
        relay_dir: str,
        chats_dir: str,
        route_handler_factory: RouteHandlerFactory,
    ):
        self.project_root = str(Path(project_root).resolve())
        self.relay_dir = str(Path(relay_dir).resolve())
        self.chats_dir = str(Path(chats_dir).resolve())
        self.route_handler_factory = route_handler_factory
        self._heartbeats_v2: Dict[str, Heartbeat] = {}
        self._lock = threading.RLock()

    # ── V2 start / stop ──────────────────────────────────────────────

    def _start_v2(self, agent_id: str, config_data: Optional[Dict[str, Any]], chat_file: Optional[str]) -> Dict[str, Any]:
        """Start a V2 heartbeat instance."""
        normalized_chat = self._normalize_chat_file(chat_file)
        key = self._runtime_key(agent_id, normalized_chat)

        # Auto-create HEARTBEAT.md if it doesn't exist
        self._ensure_heartbeat_md()

        with self._lock:
            existing = self._heartbeats_v2.get(key)
            if existing is not None and existing.is_running():
                return existing.get_status()

            v2_config = HeartbeatV2Config.from_dict(
                agent_id,
                {**(config_data or {}), "chat_file": normalized_chat},
            )

            hb = Heartbeat(
                config=v2_config,
                project_root=self.project_root,
                relay_dir=self.relay_dir,
                chats_dir=self.chats_dir,
                route_handler_factory=self.route_handler_factory,
                event_callback=self._emit,
            )
            self._heartbeats_v2[key] = hb
            return hb.start()

    def _stop_v2(self, agent_id: str, chat_file: Optional[str]) -> Optional[Dict[str, Any]]:
        """Stop a V2 heartbeat instance.

        Exact-key lookup first (agent_id::chat_file). If no match, falls back
        to scanning all heartbeats for a chat_file match. This handles the case
        where the user switches agents in the UI before switching away from
        heartbeat mode — the stop call arrives with a different agent_id than
        the one that started the heartbeat.
        """
        normalized_chat = self._normalize_chat_file(chat_file)
        key = self._runtime_key(agent_id, normalized_chat)
        with self._lock:
            hb = self._heartbeats_v2.pop(key, None)
            # Fallback: scan for any heartbeat bound to this chat_file
            if hb is None and normalized_chat:
                for k, candidate in list(self._heartbeats_v2.items()):
                    if k.endswith(f"::{normalized_chat}"):
                        hb = self._heartbeats_v2.pop(k, None)
                        break
        if hb is None:
            return None
        return hb.stop()

    def _get_v2_heartbeat(self, agent_id: str, chat_file: Optional[str] = None) -> Optional[Heartbeat]:
        """Get a running V2 heartbeat instance.

        Exact-key lookup first, then agent_id prefix scan, then chat_file
        suffix scan. The chat_file fallback handles the agent-switch scenario.
        """
        normalized_chat = self._normalize_chat_file(chat_file) if chat_file else None
        if normalized_chat:
            exact = self._heartbeats_v2.get(self._runtime_key(agent_id, normalized_chat))
            if exact is not None:
                return exact
        # BUG-4 FIX: snapshot dict to avoid RuntimeError if concurrent stop modifies it
        for key, hb in list(self._heartbeats_v2.items()):
            if key.startswith(f"{agent_id}::"):
                return hb
        # Fallback: chat_file match (user may have switched agents in UI)
        if normalized_chat:
            for key, hb in list(self._heartbeats_v2.items()):
                if key.endswith(f"::{normalized_chat}"):
                    return hb
        return None

    # ── Public start / stop ────────────────────────────────────────────

    def start(
        self,
        agent_id: str,
        config_data: Optional[Dict[str, Any]] = None,
        *,
        chat_file: Optional[str] = None,
    ) -> Dict[str, Any]:
        return self._start_v2(agent_id, config_data, chat_file)

    def stop(self, agent_id: str, *, chat_file: Optional[str] = None) -> Optional[Dict[str, Any]]:
        return self._stop_v2(agent_id, chat_file)

    def get_status(self, agent_id: Optional[str] = None, *, chat_file: Optional[str] = None) -> Dict[str, Any]:
        if agent_id:
            v2 = self._get_v2_heartbeat(agent_id, chat_file)
            if v2 is not None and v2.is_running():
                v2_status = v2.get_status()
                return {
                    "heartbeat_enabled": True,
                    "heartbeat_v2": True,
                    "session": v2_status,
                    "sessions": [v2_status],
                    **v2_status,
                }
        return {
            "heartbeat_enabled": False,
            "heartbeat_v2": True,
            "sessions": [],
        }

    def record_staging_accept(
        self,
        session_id: str,
        chat_file: str,
        accepted_records: list,
    ) -> Dict[str, Any]:
        return {
            "ok": True,
            "linked": False,
            "recorded_count": 0,
            "task_id": "",
        }

    # ── Internal helpers ──────────────────────────────────────────────

    def _ensure_heartbeat_md(self) -> None:
        """Auto-create HEARTBEAT.md with a starter template if it doesn't exist."""
        path = resolve_workspace_heartbeat_md_path(self.project_root)
        if path.exists():
            return
        try:
            template = (
                "# HEARTBEAT.md\n"
                "\n"
                "This file drives the Heartbeat runtime. Every beat, the AI reads this\n"
                "file and follows its instructions. Edit the checklist below to tell the\n"
                "heartbeat what to work on.\n"
                "\n"
                "---\n"
                "\n"
                "## Current Tasks\n"
                "\n"
                "- [ ] (Add your first task here)\n"
                "\n"
                "## Notes\n"
                "\n"
                "- The heartbeat will execute tasks top-to-bottom.\n"
                "- Check off completed items; the AI skips checked lines.\n"
                "- If nothing needs attention, the AI replies `HEARTBEAT_OK`.\n"
            )
            path.write_text(template, encoding="utf-8")
            logger.info("[Heartbeat] Auto-created HEARTBEAT.md at %s", path)
        except Exception as e:
            logger.warning("[Heartbeat] Failed to auto-create HEARTBEAT.md: %s", e)

    def _normalize_chat_file(self, chat_file: Any) -> str:
        value = str(chat_file or "default.json").strip() or "default.json"
        return Path(value).name or "default.json"

    def _runtime_key(self, agent_id: str, chat_file: str) -> str:
        return f"{str(agent_id).strip()}::{self._normalize_chat_file(chat_file)}"

    def _emit(self, event_name: str, payload: Dict[str, Any]) -> None:
        StreamBroker.get_instance().broadcast_event(event_name, payload)


def get_heartbeat_service(
    project_root: str,
    relay_dir: str,
    chats_dir: str,
    route_handler_factory: RouteHandlerFactory,
) -> HeartbeatService:
    resolved_project_root = str(Path(project_root).resolve())
    resolved_relay_dir = str(Path(relay_dir).resolve())
    resolved_chats_dir = str(Path(chats_dir).resolve())
    cache_key = f"{resolved_project_root}::{resolved_relay_dir}::{resolved_chats_dir}"
    with _SERVICE_LOCK:
        service = _SERVICE_CACHE.get(cache_key)
        if service is None:
            service = HeartbeatService(
                project_root=resolved_project_root,
                relay_dir=resolved_relay_dir,
                chats_dir=resolved_chats_dir,
                route_handler_factory=route_handler_factory,
            )
            _SERVICE_CACHE[cache_key] = service
        else:
            service.route_handler_factory = route_handler_factory
        return service


def reset_heartbeat_service_cache() -> None:
    with _SERVICE_LOCK:
        for service in _SERVICE_CACHE.values():
            for key, hb in list(service._heartbeats_v2.items()):
                try:
                    hb.stop()
                except Exception:
                    pass
            service._heartbeats_v2.clear()
        _SERVICE_CACHE.clear()
