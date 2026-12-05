"""RoleWriteTool -- the AI's roles, as files (persona c2a).

A role is a file in the persona library (persona/library.py): the person's own at
``<home>/roles/<id>.md``, or this project's at ``<project>/.hyperrelay-shared/roles/<id>.md``
(``place: project``; an edit or delete with no place changes the one in force, the
project's over the person's). The four built-in roles are read only: a change is refused
with "Built-in role -- read only. Duplicate to edit." The old ``roles.json`` is never
written again (it stays as the move's backup).

``use_role`` switches THIS chat's role for the turn's seat (makeup/resolve.py
``switch_pick``), never the seat's or the profile's: asked for every chat, it is refused
naming the person's own button.

Every change is checked before the card (``checks_before_card``): the id is a file name of
the roles' pattern and never a device name, the text is under the cap, and the guard
(makeup/guard.py) refuses text that sets the safety rules aside, because a role enters
every later prompt that picks it (ADR-049). The turn's Undo restores the file (a file a
create made is removed, never left empty), or the chat's pick (``record_store_edit``).

Guide: docs/Master-Project-Guide/rebuild/backend/prompt/persona-store.md
"""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from server.engine_rebuild.edit_log_store_record import record_store_edit
from server.engine_rebuild.makeup import resolve as _resolve
from server.engine_rebuild.makeup import store as _mstore
from server.engine_rebuild.makeup.guard import refusal_for
from server.engine_rebuild.persona import library as _lib
from server.engine_rebuild.persona import role_catalogue as _cat
from server.engine_rebuild.persona.places import PersonaRefused
from server.engine_rebuild.persona.store import check_name
from server.engine_rebuild.tool_base import (
    BaseTool,
    ToolContext,
    ToolResult,
    ValidationResult,
)

__all__ = ["RoleWriteTool"]

logger = logging.getLogger(__name__)

_ACTIONS = ("create", "update", "delete", "use_role")
_PLACES = {"yours": "user", "project": "project"}
_TEXT_PARAMS = ("role_id", "name", "description", "system_instruction", "place", "scope", "reason")
_FIELDS = (("name", 120), ("description", 500), ("system_instruction", _mstore.MAX_PERSONALITY_TEXT_CHARS))
# Windows device names: a file named so is no file (the id becomes <id>.md).
_DEVICES = frozenset({"con", "prn", "aux", "nul", *(f"com{i}" for i in range(10)),
                      *(f"lpt{i}" for i in range(10))})

BAD_ID = ("The role_id {rid!r} is not a role id: use 1-64 lowercase letters, digits, '-' or "
          "'_', starting with a letter or digit.")
DEVICE_ID = "The role_id {rid!r} is a name Windows keeps for a device; pick another id."
BUILTIN = _lib.BUILTIN_READ_ONLY + (" To change it, create your own role under a new role_id "
                                    "with the words you want.")
LOCKED = "Role {rid!r} is the IDE's own (no role or raw mode) and cannot be changed by AI."
RAW_MODE = ("Raw mode sends the model no instructions at all, so only the person can turn it "
            "on, in the Persona panel.")
TORN = ("That role's file has a header (---) that never closes, so I left it as it is. It can "
        "be fixed in the editor first.")
OLD_ONLY = ("The role {rid!r} is still in the old roles list, not a file yet; the move of "
            "today's files makes it one, and then it can be changed.")


def _project(ctx: Any) -> str | None:
    root = getattr(ctx, "working_dir", "")
    return root if isinstance(root, str) and root else None


def _relay_dir() -> str:
    from server.routes.shared_state import state
    relay = getattr(state, "relay_dir", "")
    return relay if isinstance(relay, str) else ""


def _label(rid: str, entry: dict | None) -> tuple[str, str]:
    """(the summary's words, the card's name) for a role the chat switches to."""
    if rid == _cat.NO_ROLE:
        return "no role", "no role"
    name = entry["name"] if entry else rid
    return f"the role {name}", name


class RoleWriteTool(BaseTool):
    """Create, change or delete a role file, or switch this chat's role."""

    checks_before_card = True   # the id, the cap and the guard refuse before the person is asked

    @property
    def name(self) -> str:
        return "role_write"

    def description(self) -> str:
        return (
            "Roles are jobs (what you do in a chat or a loop), kept as files the person can "
            "open: theirs in their library, or this project's (place: project, shared with "
            "the team through the project's .hyperrelay-shared folder). create (role_id, "
            "name, system_instruction: the role's words; optional description), update (any "
            "of name, description, system_instruction), delete (to the library's trash). "
            "With no place, update and delete change the role in force (the project's over "
            "the person's). The built-in roles (supervisor, worker, helper, reviewer) are "
            "read only: the person duplicates one to edit it, or you create a new role_id "
            "with the words. use_role (role_id; 'default' is no role) switches this chat's "
            "role, only when the person asks: it never changes other chats or the model's "
            "usual role -- that is the person's \"Make it <model>'s usual\" button. The "
            "roles that exist are listed under AVAILABLE ROLES; do not recreate one. Every "
            "change is shown to the person, who can undo it."
        )

    def input_schema(self) -> dict:
        def text(description: str) -> dict:
            return {"type": "string", "description": description}

        return {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": list(_ACTIONS),
                           "description": "What to do."},
                "role_id": text("The role's id (its file name): 1-64 lowercase letters, "
                                "digits, '-' or '_'."),
                "name": text("The role's display name."),
                "description": text("One line on what the role is for."),
                "system_instruction": text("The role's words: how to do this job."),
                "place": {"type": "string", "enum": sorted(_PLACES),
                          "description": "create: yours (the default) or project."},
                "scope": {"type": "string", "enum": ["this_chat"],
                          "description": "use_role: always this_chat."},
                "reason": text("Why this change is being made."),
            },
            "required": ["action", "role_id"],
        }

    def self_improvement_purpose(self) -> str:
        return "create or update a specialized persona (role) for a kind of task"

    def non_path_class(self) -> str:
        return (
            "role files addressed by role_id in the persona library (the person's, or this "
            "project's shared folder by place) and this chat's role pick; where they live "
            "is the library's own and is never caller-named"
        )

    def is_destructive(self, params: dict) -> bool:
        return True

    # -- validate ------------------------------------------------------------

    def validate(self, params: dict, ctx: ToolContext) -> ValidationResult:
        refusal = self._refusal(params, ctx)
        return ValidationResult.fail(refusal) if refusal else ValidationResult.ok()

    def _refusal(self, params: dict, ctx: ToolContext) -> str | None:
        action = params.get("action")
        if action not in _ACTIONS:
            return f"action must be one of {', '.join(_ACTIONS)}, got {action!r}."
        for key in _TEXT_PARAMS:
            if params.get(key) is not None and not isinstance(params[key], str):
                return f"The {key} must be text, not {type(params[key]).__name__}."
        rid = params.get("role_id")
        if not rid:
            return "role_id is required."
        if not _lib.valid_id(rid):
            return BAD_ID.format(rid=rid[:80])
        if rid in _DEVICES:
            return DEVICE_ID.format(rid=rid)
        relay = _relay_dir()
        if not relay:
            return _mstore.NO_RELAY_REFUSAL
        if action == "use_role":
            return self._use_refusal(params, ctx, relay, rid)
        return self._write_refusal(action, params, ctx, relay, rid)

    def _use_refusal(self, params: dict, ctx: Any, relay: str, rid: str) -> str | None:
        if rid == _cat.RAW_MODE:
            return RAW_MODE
        entry = None if rid == _cat.NO_ROLE else _cat.find(relay, rid, _project(ctx))
        if rid != _cat.NO_ROLE and entry is None:
            return (f"There is no role with the id '{rid}'. "
                    + _cat.names_words(relay, _project(ctx)))
        if params.get("scope") not in (None, "", "this_chat"):
            return _resolve.never_default_words(ctx, _label(rid, entry)[1])
        return None

    def _write_refusal(self, action: str, params: dict, ctx: Any, relay: str,
                       rid: str) -> str | None:
        from server.agent_manager import LOCKED_ROLES
        if rid in LOCKED_ROLES:
            return LOCKED.format(rid=rid)
        if rid in _lib.BUILTIN_ROLE_IDS:
            return BUILTIN
        place = params.get("place") or None
        if place is not None and place not in _PLACES:
            return _lib.PLACE_UNKNOWN
        for key, limit in _FIELDS:
            value = params.get(key)
            if isinstance(value, str) and len(value) > limit:
                return (f"The role's {key} is {len(value):,} characters; the limit is "
                        f"{limit:,}. Shorten it and try again.")
        for key, _limit in _FIELDS:
            sentence = refusal_for(params.get(key)) if action != "delete" else None
            if sentence:
                return f"The role was not saved. {sentence} Write it without that part."
        if action == "create":
            if not (params.get("name") or "").strip():
                return "A new role needs a name."
        elif action == "update" and not any(isinstance(params.get(k), str) for k, _l in _FIELDS):
            return "Send at least one of name, description or system_instruction to update the role."
        if params.get("name") is not None and action != "delete":
            try:
                check_name(params["name"])
            except PersonaRefused as exc:
                return f"The role's name: {exc}"
        try:
            target = self._target(action, params, ctx, relay, rid)
        except PersonaRefused as exc:
            return str(exc)
        return target[2]

    # -- where a write goes ----------------------------------------------------

    def _target(self, action: str, params: dict, ctx: Any, relay: str,
                rid: str) -> tuple[str, Path, str | None]:
        """(the library place, the file, the words refusing it or None)."""
        project = _project(ctx)
        place = _PLACES.get(params.get("place") or "")
        if action == "create":
            place = place or "user"
            path = _lib._place_path(relay, "roles", rid, place, project)
            if path.exists():   # an empty file is a role too (b1): fill it with update
                return place, path, (f"A role with the id '{rid}' already exists; use update "
                                     "to change it.")
            return place, path, None
        if place is None:   # the one in force: the project's over the person's
            project_path = _lib._place_path(relay, "roles", rid, "project", project) if project else None
            place = "project" if project_path is not None and project_path.is_file() else "user"
        path = _lib._place_path(relay, "roles", rid, place, project)
        if not path.is_file():
            old = _cat.find(relay, rid, project)
            if old is not None and old["source"] == "old":
                return place, path, OLD_ONLY.format(rid=rid)
            return place, path, (f"There is no role with the id '{rid}' to change. "
                                 + _cat.names_words(relay, project))
        text = _lib._read(path)
        if text is None:
            return place, path, _lib.ENTRY_UNREADABLE
        if _lib.is_torn(text):
            return place, path, TORN
        return place, path, None

    # -- execute ------------------------------------------------------------

    def execute(self, params: dict, ctx: ToolContext) -> ToolResult:
        refusal = self._refusal(params, ctx)   # the file can change after the card
        if refusal:
            return ToolResult(content=refusal, is_error=True)
        relay, action, rid = _relay_dir(), params["action"], params["role_id"]
        try:
            if action == "use_role":
                return self._use(ctx, relay, rid)
            place, path, _words = self._target(action, params, ctx, relay, rid)
            if action == "delete":
                return self._delete(ctx, relay, rid, place, path)
            return self._save(action, params, ctx, relay, rid, place, path)
        except (PersonaRefused, _resolve.PickRefused) as exc:
            return ToolResult(content=str(exc), is_error=True)

    def _save(self, action: str, params: dict, ctx: Any, relay: str, rid: str, place: str,
              path: Path) -> ToolResult:
        fields = {"name": "", "description": "", "text": ""}
        if action == "update":
            meta, body = _lib.parse_md(_lib._read(path) or "")
            fields = {"name": meta.get("name") or rid, "description": meta.get("description", ""),
                      "text": body}
        for key, field in (("name", "name"), ("description", "description"),
                           ("system_instruction", "text")):
            if isinstance(params.get(key), str):
                fields[field] = params[key]
        seen: dict = {}
        saved = _lib.save_entry(relay, "roles", fields, eid=rid, new=action == "create",
                                seen=seen, place=place, project_root=_project(ctx))
        # a create's Undo removes the file it made (engine_rebuild_revert_core.REMOVE_ON_UNDO;
        # the pair held by test_pc2f_undo_create_removes_file), never leaving an empty role file
        record_store_edit(ctx, seen["path"], seen["before"], post_content=seen["after"],
                          operation="create" if action == "create" else "edit")
        verb = "Created" if action == "create" else "Updated"
        where = " in this project's shared roles" if place == "project" else ""
        return self._result(f"{verb} the role {saved['name']}{where}.", ctx, {
            "action": action, "change": action, "role_id": rid, "name": saved["name"],
            "description": saved.get("description", ""), "place": place})

    def _delete(self, ctx: Any, relay: str, rid: str, place: str, path: Path) -> ToolResult:
        try:
            before = path.read_bytes().decode("utf-8")
        except (OSError, UnicodeDecodeError):
            raise PersonaRefused(_lib.ENTRY_UNREADABLE) from None
        name = _lib.parse_md(before)[0].get("name") or rid
        _lib.delete_entry(relay, "roles", rid, place=place, project_root=_project(ctx))
        record_store_edit(ctx, str(path), before, post_content="", operation="delete")
        return self._result(f"Moved the role {name} to the trash. The turn's Undo brings it back.",
                            ctx, {"action": "delete", "change": "delete", "role_id": rid,
                                  "name": name, "description": "", "place": place})

    def _use(self, ctx: Any, relay: str, rid: str) -> ToolResult:
        entry = None if rid == _cat.NO_ROLE else _cat.find(relay, rid, _project(ctx))
        label, name = _label(rid, entry)
        event, summary = _resolve.switch_pick(ctx, "role", rid, label, name)
        if event is None:
            return ToolResult(content=json.dumps({"summary": summary}, ensure_ascii=False),
                              is_error=False)
        return self._result(summary, ctx, {"action": "use_role", "change": "use_role",
                                           "role_id": rid, "name": name, "description": ""})

    @staticmethod
    def _result(summary: str, ctx: Any, event: dict) -> ToolResult:
        payload = {
            "summary": summary,
            # session_id is embedded so the frontend role-card enhancer can propagate it
            # onto the card as data-fdc-session-id: the turn's Undo finds this change's
            # EditLog record under it (role-only chats have no file-diff card to carry it).
            "session_id": ctx.session_id or "",
            "role_event": event,
        }
        return ToolResult(content=json.dumps(payload, ensure_ascii=False), is_error=False)
