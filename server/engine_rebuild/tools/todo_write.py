"""TodoWriteTool -- the chat's todo list (toolsfirst S3: stored beside the chat by
work_store; guide docs/Master-Project-Guide/rebuild/backend/bg-tasks.md)."""
from __future__ import annotations

import json
import os
import re
import tempfile
from pathlib import Path

from server.engine_rebuild import bg_tasks, work_store
from server.engine_rebuild.tool_base import (
    BaseTool,
    ToolContext,
    ToolResult,
    ValidationResult,
)

__all__ = ["TodoWriteTool"]


_TODO_ROOT_ENV = "HYPERRELAY_TODO_ROOT"
_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9_-]+$")
_ALLOWED_STATUS = frozenset({"pending", "in_progress", "completed"})


def _resolve_root() -> Path:
    override = os.environ.get(_TODO_ROOT_ENV)
    if override:
        root = Path(override)
    else:
        root = Path(tempfile.gettempdir()) / "hyperrelay_todos"
    root.mkdir(parents=True, exist_ok=True)
    return root


def _sanitize_id(raw: str) -> str:
    if not raw or not _SAFE_ID_RE.match(raw):
        raise ValueError(f"invalid session id for todo storage: {raw!r}")
    return raw


class TodoWriteTool(BaseTool):
    """Persist a per-session todo list to disk atomically."""

    @property
    def name(self) -> str:
        return "todo_write"

    def description(self) -> str:
        return (
            "Replace the session's todo list with the supplied entries. Each "
            "entry carries an id, content, and status (pending | in_progress | "
            "completed). The full list is rewritten on every call so callers "
            "must include entries they wish to retain. Use it when the work has "
            "three or more steps, or when the person asks for several things in "
            "one message, because a written list keeps a step from being "
            "forgotten. Mark an item in progress before you start it and done as "
            "soon as it is finished, so the list always shows where the work "
            "stands. When something blocks an item, leave it open and add the "
            "blocker as an item of its own. Skip the list for a question or a "
            "one-step change, where it only costs a call."
        )

    def input_schema(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "todos": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "id": {"type": "string"},
                            "content": {"type": "string"},
                            "status": {
                                "type": "string",
                                "enum": sorted(_ALLOWED_STATUS),
                            },
                        },
                        "required": ["id", "content", "status"],
                    },
                },
            },
            "required": ["todos"],
        }

    def non_path_class(self) -> str:
        return (
            "todos is a list of structured items held in session state"
        )

    def validate(self, params: dict, ctx: ToolContext) -> ValidationResult:
        todos = params.get("todos")
        if not isinstance(todos, list):
            return ValidationResult.fail("parameter 'todos' must be a list")
        for entry in todos:
            if not isinstance(entry, dict):
                return ValidationResult.fail("every todo entry must be an object")
            for key in ("id", "content", "status"):
                val = entry.get(key)
                if not isinstance(val, str) or not val:
                    return ValidationResult.fail(
                        f"todo entry missing required string field {key!r}"
                    )
            if entry["status"] not in _ALLOWED_STATUS:
                return ValidationResult.fail(
                    f"todo entry status must be one of {sorted(_ALLOWED_STATUS)}"
                )
        return ValidationResult.ok()

    def is_destructive(self, params: dict) -> bool:
        return False

    def execute(self, params: dict, ctx: ToolContext) -> ToolResult:
        # toolsfirst S3: the list is the CHAT's, kept beside it (work_store), so it
        # survives a reload and a restart, reaches the work panel, and is deleted
        # with the chat. With no chat bound, the old per-session file is kept.
        bound = bg_tasks.chat_of_session(ctx.session_id)
        if bound is not None:
            chat, chats_dir = bound.name, bound.chats_dir
            try:
                work_store.save_todos(chats_dir, chat, params["todos"])
            except OSError as exc:
                return ToolResult(content=f"todo persist failed: {exc}", is_error=True)
            return ToolResult(
                content=f"todo list persisted ({len(params['todos'])} entries) for this chat"
            )
        try:
            safe_id = _sanitize_id(ctx.session_id)
        except ValueError as exc:
            return ToolResult(content=str(exc), is_error=True)
        try:
            root = _resolve_root()
        except OSError as exc:
            return ToolResult(content=f"todo root unavailable: {exc}", is_error=True)

        target = root / f"{safe_id}.json"
        payload = json.dumps({"todos": params["todos"]}, ensure_ascii=False)
        # A-12: a unique temp name per write -- two writers never share one.
        fd, tmp = tempfile.mkstemp(dir=str(root), prefix=f".{safe_id}_", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(payload)
            os.replace(tmp, target)
        except OSError as exc:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            return ToolResult(content=f"todo persist failed: {exc}", is_error=True)

        return ToolResult(
            content=f"todo list persisted ({len(params['todos'])} entries) for session {safe_id}"
        )
