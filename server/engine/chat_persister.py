"""
Chat Persister
==============
Handles saving AI responses and system events to chat JSON files.
Also handles tool event validation and canonicalization.

Extracted from server.engine.routes in Phase A2 Step 2.
AgentRouteHandler creates a ChatPersister in __init__ and delegates
_validate_tool_events, _canonicalize_tool_events,
_normalize_turn_buffer_to_content_parts, _save_ai_response_to_chat,
and _append_system_event_to_chat to it.

Public API:
    ChatPersister(relay_dir, chats_dir, project_root, feature_flags, workspace_dir=None)
        .workspace_dir          -- mutable; updated by AgentRouteHandler.set_workspace_dir()
        .validate_tool_events(content_parts, session_id, chat_file) -> List[str]
        .canonicalize_tool_events(content_parts, session_state, pending_tool_id,
                                   preserve_orphans) -> List[Dict]
        .normalize_turn_buffer(items) -> List[Dict]   (static)
        .save_ai_response_to_chat(chat_file, response, agent_id, agent_name,
                                   metadata, message_id) -> (str|None, list|None)
        .append_system_event_to_chat(chat_file, event_type, payload) -> Optional[str]
"""

from __future__ import annotations

import json
import os
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Union
from uuid import uuid4

from server.core.locks import FileLockManager
from server.engine.context_engine import get_latest_user_turn_id
from server.engine.context_engine.search_runtime import (
    index_saved_assistant_message,
    index_saved_system_event,
)


class ChatPersister:
    """
    Handles saving AI responses and system events to chat JSON files,
    plus tool event validation and canonicalization.

    workspace_dir is a mutable attribute — AgentRouteHandler.set_workspace_dir()
    updates it directly so the persister always reflects the active workspace.
    """

    def __init__(
        self,
        relay_dir: str,
        chats_dir: str,
        project_root: str,
        feature_flags,
        workspace_dir: Optional[str] = None,
    ) -> None:
        self.relay_dir = Path(relay_dir)
        self.chats_dir = Path(chats_dir)
        self.project_root = Path(project_root)
        self.feature_flags = feature_flags
        self.workspace_dir: Optional[str] = workspace_dir

    # ─────────────────────────────────────────────────────────────────────────
    # Tool event validation / canonicalization
    # ─────────────────────────────────────────────────────────────────────────

    def validate_tool_events(
        self, content_parts: List[Dict], session_id: str, chat_file: str
    ) -> List[str]:
        """
        PHASE 03.01.C: Validate tool_use/tool_result pairing in content parts.

        Returns list of warning messages (empty if valid).
        Only active when p3_01_tool_event_validation flag is enabled.
        """
        if not self.feature_flags.get("p3_01_tool_event_validation"):
            return []

        warnings = []
        tool_use_ids = set()
        tool_result_refs = set()

        for part in content_parts:
            if not isinstance(part, dict):
                continue

            part_type = part.get('type', '')

            if part_type == 'tool_use':
                tool_id = part.get('id')
                if tool_id:
                    if tool_id in tool_use_ids:
                        warnings.append(f"Duplicate tool_use id: {tool_id}")
                    tool_use_ids.add(tool_id)
                else:
                    warnings.append(f"tool_use missing id: {part.get('tool', 'unknown')}")

            elif part_type == 'tool_result':
                ref_id = part.get('tool_use_id')
                if ref_id:
                    tool_result_refs.add(ref_id)
                else:
                    warnings.append(f"tool_result missing tool_use_id")

        # Check for orphaned tool_results (reference non-existent tool_use)
        orphaned_refs = tool_result_refs - tool_use_ids
        for ref in orphaned_refs:
            warnings.append(f"tool_result references non-existent tool_use: {ref}")

        # Log warnings if any
        if warnings:
            print(f"[Tool Event Validation] Warnings for session {session_id}:")
            for w in warnings:
                print(f"  - {w}")
            # Log to debug file for later analysis
            try:
                from datetime import datetime
                debug_path = self.relay_dir / "debug_logs" / "tool_event_warnings.jsonl"
                debug_path.parent.mkdir(parents=True, exist_ok=True)
                with open(debug_path, 'a', encoding='utf-8') as f:
                    f.write(json.dumps({
                        "timestamp": datetime.now().isoformat(),
                        "session_id": session_id,
                        "chat_file": chat_file,
                        "warnings": warnings
                    }) + "\n")
            except Exception as e:
                print(f"[Tool Event Validation] Failed to log warnings: {e}")

        return warnings

    def canonicalize_tool_events(
        self,
        content_parts: List[Dict],
        session_state: str = "",
        pending_tool_id: Optional[str] = None,
        preserve_orphans: bool = False
    ) -> List[Dict]:
        """
        PHASE 03.01.D: Canonicalize tool events before persistence.

        Drops orphan/duplicate tool_use blocks that have no matching tool_result.
        Preserves tool_use in TOOL_APPROVAL state (Invariant E).

        Args:
            content_parts: List of content parts to canonicalize
            session_state: Current session state (e.g., "TOOL_APPROVAL")
            pending_tool_id: ID of pending tool awaiting approval (exempt from pruning)

        Returns:
            Canonicalized list of content parts
        """
        if not self.feature_flags.get("p3_01_tool_event_canonicalization"):
            return content_parts

        if not content_parts or not isinstance(content_parts, list):
            return content_parts

        # PHASE 39 FIX: Preserve original interleaved order.
        # Previous code moved all tool_use to front, destroying temporal order
        # (think→tool→result→text became tool→think→result→text).
        # New approach: single pass, filter out only orphan tool_use blocks.

        # First pass: collect tool_result refs to know which tool_use are paired
        tool_result_ids = set()
        for part in content_parts:
            if isinstance(part, dict) and part.get('type') == 'tool_result':
                ref_id = part.get('tool_use_id')
                if ref_id:
                    tool_result_ids.add(ref_id)

        # Second pass: iterate in ORIGINAL ORDER, dropping only orphan tool_use
        canonicalized = []
        dropped_ids = []
        seen_tool_ids = set()

        for part in content_parts:
            if not isinstance(part, dict):
                canonicalized.append(part)
                continue

            part_type = part.get('type', '')

            if part_type == 'tool_use':
                tool_id = part.get('id')

                # Skip duplicate tool_use with same id
                if tool_id and tool_id in seen_tool_ids:
                    continue
                if tool_id:
                    seen_tool_ids.add(tool_id)

                should_keep = False

                if preserve_orphans:
                    should_keep = True

                # Keep if has matching result
                if tool_id and tool_id in tool_result_ids:
                    should_keep = True

                # Keep if pending approval (Invariant E)
                if session_state == "TOOL_APPROVAL" and tool_id == pending_tool_id:
                    should_keep = True

                if should_keep:
                    canonicalized.append(part)
                else:
                    dropped_ids.append(tool_id)
            else:
                canonicalized.append(part)

        if dropped_ids:
            print(f"🔧 [Canonicalizer] Dropped {len(dropped_ids)} orphan tool_use(s): {dropped_ids}")

        return canonicalized

    @staticmethod
    def normalize_turn_buffer(items) -> List[Dict]:
        """
        Convert turn context buffer items to content-part format for persistence.

        Turn buffer uses: {role: "assistant", content: "...", is_turn_local: True}
        Content-part uses: {type: "text", text: "..."}

        The frontend SequentialRenderer only understands the content-part format.
        Passing turn buffer items directly causes blank chat rendering.
        """
        normalized = []
        for item in items:
            if not isinstance(item, dict):
                continue
            # Already in content-part format (has 'type' key)
            if 'type' in item:
                normalized.append(item)
            # Turn buffer format: {role, content, is_turn_local}
            elif 'content' in item and isinstance(item.get('content'), str):
                text = item['content'].strip()
                if text:
                    normalized.append({"type": "text", "text": text})
            # Unknown format — pass through as-is (safety)
            else:
                normalized.append(item)
        return normalized

    # ─────────────────────────────────────────────────────────────────────────
    # Chat file persistence
    # ─────────────────────────────────────────────────────────────────────────

    def save_ai_response_to_chat(
        self,
        chat_file: str,
        response: Union[str, List[Dict[str, Any]]],
        agent_id: str,
        agent_name: str = "AI",
        metadata: Optional[Dict[str, Any]] = None,
        message_id: Optional[str] = None
    ):
        """
        Save AI response to the chat JSON file.

        Args:
            chat_file: Name of the chat file (e.g., "test.json")
            response: The AI response text or structured content blocks
            agent_id: The agent ID that generated the response
            agent_name: Display name for the agent
            metadata: Optional metadata to merge into the message object (e.g. relay_source)

        Returns:
            The generated message ID (str) if saved successfully, None otherwise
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

            if not chat_path.exists():
                print(f" [Routes] Chat file not found: {chat_path}")
                return None

            # Lock the chat file for the entire read-modify-write cycle
            with FileLockManager.lock(str(chat_path)):
                # Load existing history
                history = []
                try:
                    with open(chat_path, 'r', encoding='utf-8') as f:
                        history = json.load(f)
                except Exception:
                    history = []

                assistant_turn_id = get_latest_user_turn_id(history if isinstance(history, list) else [])

                # Format the new message
                existing_idx = None
                if isinstance(message_id, str) and message_id:
                    try:
                        for i, m in enumerate(history):
                            if isinstance(m, dict) and m.get('id') == message_id:
                                existing_idx = i
                                break
                    except Exception:
                        existing_idx = None

                msg_id = message_id if (isinstance(message_id, str) and message_id) else f"msg_{uuid4().hex[:12]}"
                timestamp = datetime.now().isoformat()
                if existing_idx is not None:
                    try:
                        existing_ts = history[existing_idx].get('timestamp')
                        if isinstance(existing_ts, str) and existing_ts:
                            timestamp = existing_ts
                    except Exception:
                        pass
                new_message = {
                    "id": msg_id,
                    "role": "assistant",
                    "author": agent_name,  # Unified author name
                    "agent_id": agent_id,
                    "content": response if isinstance(response, list) else [{"type": "text", "text": str(response)}],   # Phase 8.1: ENFORCE Content-Part Array
                    "timestamp": timestamp,
                    "model": agent_id,      # Legacy field compatibility
                    "turn_id": assistant_turn_id
                }

                # Merge metadata if provided (e.g. relay_source)
                if metadata:
                    new_message.update(metadata)

                # ═══════════════════════════════════════════════════════════════
                # PHASE 2.7 DIAGNOSTIC - DISABLED FOR CLEAN LOGS
                # ═══════════════════════════════════════════════════════════════
                # content_preview = ""
                # if isinstance(response, list):
                #     for part in response:
                #         if part.get("type") == "text":
                #             content_preview = part.get("text", "")[:100]
                #             break
                # elif isinstance(response, str):
                #     content_preview = response[:100]
                #
                # print(f"═══════════════════════════════════════════════════════════════")
                # print(f"💾 [DIAGNOSTIC] SAVING MESSAGE")
                # print(f"   Agent: {agent_name} ({agent_id})")
                # print(f"   Message ID: {msg_id}")
                # print(f"   Content Preview: {content_preview}...")
                # print(f"   History Length: {len(history)} messages (before append)")
                #
                # # Check for duplicate agent in last 2 messages
                # if len(history) >= 2:
                #     last_author = history[-1].get("author", "")
                #     second_last_author = history[-2].get("author", "") if len(history) >= 2 else ""
                #     if last_author == agent_name or second_last_author == agent_name:
                #         print(f"   ⚠️ WARNING: {agent_name} appears in recent history!")
                #         print(f"      Last: {last_author}")
                #         print(f"      2nd Last: {second_last_author}")
                #
                # # Check for duplicate content
                # for i, prev_msg in enumerate(history[-3:]):
                #     prev_content = ""
                #     if isinstance(prev_msg.get("content"), list):
                #         for part in prev_msg.get("content", []):
                #             if part.get("type") == "text":
                #                 prev_content = part.get("text", "")[:100]
                #                 break
                #     if content_preview and content_preview in prev_content:
                #         print(f"   ⚠️ DUPLICATE CONTENT DETECTED in message {len(history) - 3 + i}!")
                #
                # print(f"═══════════════════════════════════════════════════════════════")
                # ═══════════════════════════════════════════════════════════════

                # Append and save
                if existing_idx is not None:
                    # Defensive guard: never overwrite structured content (tool calls,
                    # patches) with a text-only blob. This prevents the turn-completion
                    # hydration from _answer_fragments from erasing mid-turn tool data.
                    existing_content = history[existing_idx].get('content', [])
                    new_content = new_message.get('content', [])
                    if isinstance(existing_content, list) and isinstance(new_content, list):
                        existing_has_tools = any(
                            p.get('type') in ('tool_use', 'native_tool_call', 'tool_result')
                            for p in existing_content if isinstance(p, dict)
                        )
                        new_has_tools = any(
                            p.get('type') in ('tool_use', 'native_tool_call', 'tool_result')
                            for p in new_content if isinstance(p, dict)
                        )
                        if existing_has_tools and not new_has_tools:
                            print(f"🛡️ [Routes] BLOCKED overwrite of structured content (tools) with text-only blob for {msg_id}")
                            return msg_id, existing_content
                    history[existing_idx] = new_message
                else:
                    history.append(new_message)

                # Phase 4.8 Atomic Write: Prevent partial reads by frontend
                temp_path = chat_path.with_suffix('.tmp')
                with open(temp_path, 'w', encoding='utf-8') as f:
                    json.dump(history, f, indent=2)
                    f.flush()
                    try:
                        os.fsync(f.fileno())
                    except OSError:
                        pass

                # Atomic rename (replace target)
                if chat_path.exists():
                    try:
                        chat_path.unlink()
                    except PermissionError:
                        time.sleep(0.1)
                        if chat_path.exists():
                             chat_path.unlink()
                temp_path.rename(chat_path)

            print(f"💾 [Routes] Saved AI response to {chat_file} (ID: {msg_id})")
            try:
                index_saved_assistant_message(
                    project_root=str(self.project_root),
                    relay_dir=str(self.relay_dir),
                    chat_file=chat_file,
                    message=new_message,
                    workspace_dir=self.workspace_dir,
                    chats_dir=str(self.chats_dir),
                )
            except Exception as index_err:
                print(f"⚠️ [Routes] Session index save failed for assistant message {msg_id}: {index_err}")
            return msg_id, new_message["content"]

        except Exception as e:
            print(f"❌ [Routes] Failed to save AI response: {e}")
            import traceback
            traceback.print_exc()
            return None, None

    def append_system_event_to_chat(
        self,
        chat_file: str,
        event_type: str,
        payload: Dict[str, Any]
    ) -> Optional[str]:
        """Append a UI-only system event to the chat history.

        This is intended for transparency/debugging chips in the UI (e.g. relay events),
        and should not be injected into LLM prompt history.
        """
        try:
            chat_path = None

            if self.workspace_dir:
                workspace_chats = Path(self.workspace_dir) / "chats"
                if workspace_chats.exists():
                    workspace_chat_path = workspace_chats / chat_file
                    if workspace_chat_path.exists():
                        chat_path = workspace_chat_path

            if not chat_path:
                chat_path = self.chats_dir / chat_file

            if not chat_path.exists():
                print(f"⚠️ [Routes] Chat file not found (system event): {chat_path}")
                return None

            msg_id = f"sys_{uuid4().hex[:12]}"
            system_message = {
                "id": msg_id,
                "role": "system",
                "system_event": event_type,
                "timestamp": datetime.now().isoformat(),
            }
            if isinstance(payload, dict):
                system_message.update(payload)

            with FileLockManager.lock(str(chat_path)):
                try:
                    with open(chat_path, 'r', encoding='utf-8') as f:
                        history = json.load(f)
                except Exception:
                    history = []

                history.append(system_message)

                temp_path = chat_path.with_suffix('.tmp')
                with open(temp_path, 'w', encoding='utf-8') as f:
                    json.dump(history, f, indent=2)
                    f.flush()
                    try:
                        os.fsync(f.fileno())
                    except OSError:
                        pass

                if chat_path.exists():
                    try:
                        chat_path.unlink()
                    except PermissionError:
                        time.sleep(0.1)
                        if chat_path.exists():
                            chat_path.unlink()
                temp_path.rename(chat_path)

            print(f"💾 [Routes] Appended system event '{event_type}' to {chat_file} (ID: {msg_id})")
            try:
                index_saved_system_event(
                    project_root=str(self.project_root),
                    relay_dir=str(self.relay_dir),
                    chat_file=chat_file,
                    message=system_message,
                    workspace_dir=self.workspace_dir,
                    chats_dir=str(self.chats_dir),
                )
            except Exception as index_err:
                print(f"⚠️ [Routes] Session index save failed for system event {msg_id}: {index_err}")
            return msg_id
        except Exception as e:
            print(f"⚠️ [Routes] Failed to append system event '{event_type}': {e}")
            return None
