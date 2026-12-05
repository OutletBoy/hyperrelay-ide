import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

import server.core.session_manager as session_manager_module
import server.engine.staging as staging_module
from server.checkpoint_engine import get_checkpoint_manager
from server.core import ToolCall
from server.core.session_manager import get_session_manager
from server.engine.routes import AgentRouteHandler
from server.engine.staging import get_staging_area, remove_staging_area
from server.engine.tool_boundary_persistence import persist_partial_turn_draft
from server.engine.tools import create_tool_executor


async def _stage_write(project_root: str, session_id: str):
    staging = get_staging_area(
        session_id=session_id,
        project_root=Path(project_root),
        checkpoint_manager=get_checkpoint_manager(project_root),
    )
    executor = create_tool_executor(
        project_root=project_root,
        chat_file="tool-boundary.json",
        staging_area=staging,
    )
    return await executor.execute(
        ToolCall(
            id="call_stage_boundary_1",
            tool="write_file",
            params={
                "path": "src/demo.txt",
                "content": "staged content that must survive reload\n",
            },
        ),
        message_id="msg_stage_boundary",
        session_id=session_id,
    )


def test_staged_change_survives_reset_before_tool_result_delivery():
    session_manager_module._session_manager = None
    staging_module._staging_areas.clear()

    with tempfile.TemporaryDirectory() as temp_dir:
        project_root = os.path.join(temp_dir, "project")
        relay_dir = os.path.join(temp_dir, "relay")
        os.makedirs(project_root, exist_ok=True)
        os.makedirs(os.path.join(project_root, "src"), exist_ok=True)

        manager = get_session_manager(relay_dir)
        session = manager.get_or_create_session_for_chat(
            chat_file="tool-boundary.json",
            project_path=project_root,
            agent_id="demo-agent",
        )

        result = asyncio.run(_stage_write(project_root, str(session.session_id)))
        assert result.success is True
        assert result.metadata and result.metadata.get("staged") is True

        live_session = manager.get_session(session.session_id)
        live_meta = dict(getattr(live_session, "metadata", None) or {})
        assert "staging" in live_meta
        assert live_meta["staging"]["changes"]

        remove_staging_area(str(session.session_id))
        manager._sessions.pop(session.session_id, None)

        restored_session = manager.get_session(session.session_id)
        restored_meta = dict(getattr(restored_session, "metadata", None) or {})
        restored_staging = get_staging_area(
            session_id=str(session.session_id),
            project_root=Path(project_root),
            checkpoint_manager=get_checkpoint_manager(project_root),
            session_metadata=restored_meta,
        )

        pending = restored_staging.get_pending_changes()
        assert len(pending) == 1
        assert pending[0].filepath == "src/demo.txt"
        assert pending[0].tool_call_id == "call_stage_boundary_1"


def test_persist_partial_turn_draft_writes_staged_tool_artifact_to_chat():
    session_manager_module._session_manager = None

    with tempfile.TemporaryDirectory() as temp_dir:
        project_root = os.path.join(temp_dir, "project")
        relay_dir = os.path.join(temp_dir, "relay")
        relay_chats_dir = os.path.join(relay_dir, "chats")
        workspace_dir = os.path.join(temp_dir, "workspace")
        workspace_chats_dir = os.path.join(workspace_dir, "chats")
        chat_file = "tool-boundary.json"
        chat_path = os.path.join(workspace_chats_dir, chat_file)

        os.makedirs(project_root, exist_ok=True)
        os.makedirs(relay_chats_dir, exist_ok=True)
        os.makedirs(workspace_chats_dir, exist_ok=True)

        with open(chat_path, "w", encoding="utf-8") as handle:
            json.dump([
                {
                    "id": "msg_user_1",
                    "role": "user",
                    "sender": "User",
                    "message": "Apply the change.",
                    "timestamp": "2026-03-08T00:00:00",
                }
            ], handle, indent=2)

        manager = get_session_manager(relay_dir)
        session = manager.get_or_create_session_for_chat(
            chat_file=chat_file,
            project_path=project_root,
            agent_id="demo-agent",
        )
        updated = session.model_copy(update={
            "metadata": {
                **dict(getattr(session, "metadata", None) or {}),
                "turn_message_id": "msg_tool_boundary_partial",
                "agent_id": "demo-agent",
            }
        })
        manager.save_session(updated)

        handler = AgentRouteHandler(
            project_root=project_root,
            relay_dir=relay_dir,
            chats_dir=relay_chats_dir,
        )
        handler.set_workspace_dir(workspace_dir)

        response_parts = [
            {"type": "tool_use", "id": "call_write_1", "tool": "write_file", "params": {"path": "src/demo.txt"}},
            {
                "type": "tool_result",
                "tool_use_id": "call_write_1",
                "content": "Staged change to src/demo.txt",
                "is_error": False,
                "artifacts": [str(Path(project_root) / "src" / "demo.txt")],
                "staged": True,
                "staged_filepath": "src/demo.txt",
                "change_type": "create",
                "pending_count": 1,
                "diff_data": {
                    "filepath": "src/demo.txt",
                    "diff_type": "create",
                    "stats": {"additions": 1, "deletions": 0},
                    "hunks": [],
                },
            },
        ]

        message_id, _ = persist_partial_turn_draft(
            handler,
            str(session.session_id),
            chat_file,
            response_parts,
            agent_id="demo-agent",
            agent_name="Demo Agent",
        )

        assert message_id == "msg_tool_boundary_partial"

        with open(chat_path, "r", encoding="utf-8") as handle:
            history = json.load(handle)

        assistant_messages = [msg for msg in history if isinstance(msg, dict) and msg.get("role") == "assistant"]
        assert len(assistant_messages) == 1
        assert assistant_messages[0]["content"] == response_parts
        assert assistant_messages[0]["partial"] is True
        assert assistant_messages[0]["partial_reason"] == "tool_boundary"
