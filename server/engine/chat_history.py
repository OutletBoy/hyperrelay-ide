"""
Chat History Loader
====================
Loads and resolves chat history files from workspace or relay chats directories.

Extracted from server.engine.routes in Phase A2 Step 1.
AgentRouteHandler creates a ChatHistoryLoader in __init__ and delegates
_resolve_chat_path, _load_chat_history, _build_tiered_chat_history, and
_load_chat_history_legacy to it.

Public API:
    ChatHistoryLoader(relay_dir, chats_dir, project_root, workspace_dir=None)
        .workspace_dir          -- mutable; updated by AgentRouteHandler.set_workspace_dir()
        .resolve_chat_path(chat_file) -> Path
        .load_chat_history(chat_file) -> list
        .build_tiered_chat_history(chat_file, *, agent_model, ...) -> list
        .load_chat_history_legacy(chat_file) -> list
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional

from server.engine.context_engine import build_runtime_history
from server.engine.context_stats import get_baseline_overhead
from server.core import SessionSnapshot
from server.core.chat_io import load_chat_messages


class ChatHistoryLoader:
    """
    Resolves and loads chat history files.

    workspace_dir is a mutable attribute — AgentRouteHandler.set_workspace_dir()
    updates it directly so the loader always reflects the active workspace.
    """

    def __init__(
        self,
        relay_dir: str,
        chats_dir: str,
        project_root: str,
        workspace_dir: Optional[str] = None,
    ) -> None:
        self.relay_dir = Path(relay_dir)
        self.chats_dir = Path(chats_dir)
        self.project_root = Path(project_root)
        self.workspace_dir: Optional[str] = workspace_dir

    # ─────────────────────────────────────────────────────────────────────────
    # Path resolution
    # ─────────────────────────────────────────────────────────────────────────

    def resolve_chat_path(self, chat_file: str) -> Path:
        """
        Resolve a chat file name to its absolute path.
        Checks workspace chats first, then falls back to relay chats.
        """
        if self.workspace_dir:
            workspace_chats = Path(self.workspace_dir) / "chats"
            if workspace_chats.exists():
                workspace_chat_path = workspace_chats / chat_file
                if workspace_chat_path.exists():
                    return workspace_chat_path
        return self.chats_dir / chat_file

    # ─────────────────────────────────────────────────────────────────────────
    # History loading
    # ─────────────────────────────────────────────────────────────────────────

    def load_chat_history(self, chat_file: str) -> list:
        return self.load_chat_history_legacy(chat_file)

    def build_tiered_chat_history(
        self,
        chat_file: str,
        *,
        agent_model: Optional[str] = None,
        active_file: Optional[str] = None,
        session: Optional[SessionSnapshot] = None,
        raw_messages: Optional[List[Dict[str, Any]]] = None,
    ):
        return build_runtime_history(
            chat_file=chat_file or "default.json",
            project_root=str(self.project_root),
            relay_dir=str(self.relay_dir),
            model_name=agent_model or "gpt-5.1",
            system_prompt_tokens=get_baseline_overhead(str(self.project_root), str(self.relay_dir)),
            chats_dir=str(self.chats_dir),
            workspace_dir=self.workspace_dir,
            active_file=active_file,
            session=session,
            raw_messages=raw_messages,
        )

    def load_chat_history_legacy(self, chat_file: str) -> list:
        """
        Load chat history from JSON file and convert to LLM message format.

        Args:
            chat_file: Name of the chat file (e.g., "default.json")

        Returns:
            List of messages in format [{"role": "user"/"assistant", "content": "..."}]
        """
        try:
            # Try workspace chats first, then fall back to relay chats
            chat_path = None

            if self.workspace_dir:
                workspace_chats = Path(self.workspace_dir) / "chats"
                if workspace_chats.exists():
                    workspace_chat_path = workspace_chats / chat_file
                    if workspace_chat_path.exists():
                        chat_path = workspace_chat_path

            # Fall back to relay/chats if not found in workspace
            if not chat_path:
                chat_path = self.chats_dir / chat_file

            if not chat_path or not chat_path.exists():
                return []

            # Route through the chat_io chokepoint (tolerates bare + wrapped).
            _uuid, raw_history = load_chat_messages(chat_path)

            # Convert from chat JSON format to LLM message format
            # Chat format: {sender: "User"/"AgentName", message: "..."}
            # AI format: {role: "assistant", content: [...parts...]}
            # LLM format: {role: "user"/"assistant", content: "..."}
            messages = []
            for msg in raw_history:
                # UI-only system events (e.g. relay chips) must NOT enter the LLM prompt history.
                if msg.get('role') == 'system' and msg.get('system_event') == 'relay':
                    continue
                # ================================================================
                # FIX #1: Handle BOTH user messages AND AI responses
                # User messages have: sender="User", message="..."
                # AI responses have: role="assistant", content=[{type, text}...]
                # ================================================================
                sender = msg.get('sender', '').lower()

                # Determine role first
                if sender == 'user':
                    role = 'user'
                elif msg.get('role') == 'system':
                    role = 'system'
                elif msg.get('role') == 'assistant':
                    role = 'assistant'
                else:
                    role = 'assistant'  # Default to assistant for AI agents

                # Extract content from EITHER 'message' OR 'content' field
                content = msg.get('message', '')

                if not content:
                    # Try AI response format: 'content' field (may be array or string)
                    raw_content = msg.get('content', '')

                    if isinstance(raw_content, list):
                        # Content-Part array: extract text parts only (skip thoughts)
                        text_parts = []
                        for part in raw_content:
                            if isinstance(part, dict) and part.get('type') == 'text':
                                text_parts.append(part.get('text', ''))
                        content = '\n'.join(text_parts)
                    elif isinstance(raw_content, str):
                        content = raw_content

                if not content:
                    continue  # Skip if still no content

                # Phase 36 FIX: Preserve attachments for image visibility
                # ALWAYS preserve sender for cross-model identity attribution
                # Routes engine saves AI responses with 'author' field, legacy uses 'sender'
                resolved_sender = msg.get('sender', '') or msg.get('author', '')
                msg_dict = {"role": role, "content": content, "sender": resolved_sender}
                if msg.get('id'):
                    msg_dict['id'] = msg['id']
                if msg.get('timestamp'):
                    msg_dict['timestamp'] = msg['timestamp']
                if msg.get('attachments'):
                    msg_dict['attachments'] = msg.get('attachments')
                messages.append(msg_dict)

            print(f"📜 [Routes] Loaded {len(messages)} messages from chat history")
            return messages

        except Exception as e:
            print(f"⚠️ [Routes] Failed to load chat history: {e}")
            return []
