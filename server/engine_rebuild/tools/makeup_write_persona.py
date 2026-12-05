"""makeup_write's library half (persona c1): personality FILES, and a new persona.

Personalities are the persona library's files (``<home>/personalities/<id>.md``, through
persona/library.py), the ones the prompt reads first (makeup/sections.py ``_personality``);
the old ``personalities.json`` is never written again. A starter the old store still holds
(never moved) becomes a library file on its first edit, so the edit reaches the prompt.
A locked one, a project's one (``.hyperrelay-shared``) and a read-only one are refused in
words; a delete goes to the library's trash and the turn's Undo writes the file back.

``create_persona`` makes a persona through b1's store (blank, or Copy from another); a
name taken -- even one taken a moment ago by the person -- gets the next free "(2)". The
AI never binds it to a profile or a chat: the person's next pick decides where it is used.

Guide: docs/Master-Project-Guide/rebuild/backend/prompt/makeup.md
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from server.engine_rebuild.edit_log_store_record import record_store_edit
from server.engine_rebuild.makeup import store as _store
from server.engine_rebuild.makeup.guard import refusal_for
from server.engine_rebuild.persona import library as _lib
from server.engine_rebuild.persona import places as _places
from server.engine_rebuild.persona import store as _pstore
from server.engine_rebuild.persona.places import PersonaRefused

PERSONALITY_ACTIONS = ("add_personality", "edit_personality", "delete_personality")
LEGACY_PERSONALITY_ACTIONS = {"update_personality": "edit_personality"}   # before c1
TEXT_PARAMS = ("personality_id", "name", "description", "copy_from")
FIELDS = (("name", _store.MAX_NAME_CHARS), ("description", _store.MAX_DESCRIPTION_CHARS),
          ("text", _store.MAX_PERSONALITY_TEXT_CHARS))
# The result card's own verbs (js/components/role-card-enhancer.js).
CARD_ACTION = {"add_personality": "add_personality", "edit_personality": "update_personality",
               "delete_personality": "delete_personality"}
KIND = "personalities"
LOCKED = "That personality is locked. Unlock it in the Persona panel to change it."
PROJECT = ("That personality belongs to this project (its .hyperrelay-shared folder), so I "
           "can't change it here; it is changed in the project's own files.")
READ_ONLY = "That personality is read only."
TORN = ("That personality's file has a header (---) that never closes, so I left it as it "
        "is. It can be fixed in the editor first.")
_CREATE_TRIES = 20
_TAKEN = _pstore.name_taken("\0").split("\0")[0]   # "That name is taken -- try "


def canonical(action: str) -> str:
    return LEGACY_PERSONALITY_ACTIONS.get(action, action)


def _given(params: dict) -> dict:
    return {key: params[key] for key, _ in FIELDS if isinstance(params.get(key), str)}


def _view(entry: dict) -> str:
    """One personality as the card shows it: name, what it is for, then its words."""
    lines = [f"Name: {entry.get('name') or ''}"]
    if entry.get("description"):
        lines.append(f"About: {entry['description']}")
    return "\n".join(lines) + "\n\n" + (entry.get("text") or "")


def _guard(values) -> str | None:
    for value in values:
        sentence = refusal_for(value) if isinstance(value, str) else None
        if sentence:
            return f"The personality was not saved. {sentence} Write it without that part."
    return None


def _torn(path: Path) -> bool:
    try:
        text = path.read_bytes().decode("utf-8", errors="replace")
    except OSError:
        return False
    return _lib.is_torn(text)   # one rule for personalities and roles (persona c2a)


def current(relay: str, pid: str, project_root: Any) -> tuple[dict | None, str | None]:
    """(the personality in force for *pid*, or the words refusing a change to it). The
    entry's ``source`` is user, project or "starter" (the old store's, not a file yet)."""
    try:
        entry = _lib.get_entry(relay, KIND, pid, project_root)
    except PersonaRefused:
        entry = None
        if _lib.valid_id(pid) and any((folder / f"{pid}.md").is_file() for _source, folder
                                      in _lib._layer_dirs(relay, KIND, project_root)):
            return None, _lib.ENTRY_UNREADABLE   # a file that will not read is not a starter
    if entry is not None:
        if entry["source"] == "project":
            return None, PROJECT
        if entry.get("read_only"):
            return None, READ_ONLY
        if _torn(Path(entry["path"])):
            return None, TORN
        if entry.get("locked"):
            return None, LOCKED
        return entry, None
    old = _store.PersonalityStore(relay)
    starter = old.get(pid)
    if old.unreadable:
        return None, _store.LIBRARY_UNREADABLE_REFUSAL
    if starter is None:
        return None, f"There is no personality with the id '{pid}'."
    if starter.get("locked"):
        return None, LOCKED
    return dict(starter, source="starter"), None


def refusal(action: str, params: dict, ctx: Any, relay: str) -> str | None:
    action = canonical(action)
    pid = params.get("personality_id")
    if not pid:
        return "The personality_id is required for " + action + "."
    if not _store.valid_id(pid):
        return _store.BAD_PERSONALITY_ID_REFUSAL
    given = _given(params)
    for key, limit in FIELDS:
        if key in given and len(given[key]) > limit:
            return (f"The personality's {key} is {len(given[key]):,} characters; the "
                    f"limit is {limit:,}. Shorten it and try again.")
    if action == "add_personality":
        if not given.get("name", "").strip():
            return "A new personality needs a name."
        if not given.get("text", "").strip():
            return "A new personality needs its text: the words on tone and style."
    elif action == "edit_personality" and not given:
        return "Send at least one of name, description or text to update the personality."
    refused = _guard(given.values()) if action != "delete_personality" else None
    if refused:
        return refused
    if "name" in given:
        try:
            _pstore.check_name(given["name"])
        except PersonaRefused as exc:
            return str(exc)
    entry, words = current(relay, pid, ctx.working_dir or None)
    if action == "add_personality":
        if entry is not None or words in (LOCKED, PROJECT, READ_ONLY, TORN, _lib.ENTRY_UNREADABLE):
            return (f"A personality with the id '{pid}' already exists; use "
                    "edit_personality to change it.")
        return _store.LIBRARY_UNREADABLE_REFUSAL if words == _store.LIBRARY_UNREADABLE_REFUSAL else None
    if words:
        return words
    if action == "delete_personality" and entry["source"] == "starter":
        return (f"The personality '{entry['name']}' is one of the starters, not a file in the "
                "library yet, so there is nothing to delete. It can be switched off in the "
                "Persona panel.")
    return None


def card(action: str, params: dict, ctx: Any, relay: str) -> dict | None:
    action_c, given = canonical(action), _given(params)
    if action_c == "add_personality":
        return {"kind": "personality", "action": action, "name": given.get("name", ""),
                "before": None, "after": _view(given)}
    entry, words = current(relay, params.get("personality_id"), ctx.working_dir or None)
    if entry is None:
        return None
    if action_c == "delete_personality":
        return {"kind": "personality", "action": action, "name": entry["name"],
                "before": _view(entry),
                "after": "(Moved to the library's trash; reverting the turn brings it back.)"}
    after = {**entry, **given}
    return {"kind": "personality", "action": action, "name": after["name"],
            "before": _view(entry), "after": _view(after)}


def write(action: str, params: dict, ctx: Any, relay: str) -> tuple[dict, str]:
    """Raises ``MakeupRefused`` with the words (the lock can change after the card)."""
    action, pid, given = canonical(action), params["personality_id"], _given(params)
    try:
        if action == "delete_personality":
            return _delete(ctx, relay, pid)
        seen: dict = {}
        if action == "add_personality":
            fields = {"name": given["name"], "description": given.get("description", ""),
                      "text": given["text"]}
            saved = _lib.save_entry(relay, KIND, fields, eid=pid, new=True, seen=seen)
            verb = "Added"
        else:
            entry, words = current(relay, pid, ctx.working_dir or None)
            if words:
                raise _store.MakeupRefused(words)
            fields = {"name": entry["name"], "description": entry.get("description", ""),
                      "text": entry.get("text", ""), **given}
            if entry["source"] == "starter" and entry.get("enabled") is False:
                fields["enabled"] = False
            saved = _lib.save_entry(relay, KIND, fields, eid=pid, seen=seen)
            verb = "Updated"
    except PersonaRefused as exc:
        raise _store.MakeupRefused(str(exc)) from None
    record_store_edit(ctx, saved["path"], seen["before"], post_content=seen["after"])
    event = {"action": CARD_ACTION[action], "change": action, "kind": "personality",
             "id": pid, "name": saved["name"]}
    return event, f"{verb} the personality {saved['name']}."


def _delete(ctx: Any, relay: str, pid: str) -> tuple[dict, str]:
    entry, words = current(relay, pid, ctx.working_dir or None)
    if words:
        raise _store.MakeupRefused(words)
    if entry["source"] != "user":
        raise _store.MakeupRefused(refusal("delete_personality", {"personality_id": pid},
                                           ctx, relay) or _lib.NO_SUCH_ENTRY)
    path = Path(entry["path"])
    try:
        before = path.read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError):
        raise _store.MakeupRefused(_lib.ENTRY_UNREADABLE) from None
    _lib.delete_entry(relay, KIND, pid)
    record_store_edit(ctx, str(path), before, post_content="", operation="delete")
    event = {"action": CARD_ACTION["delete_personality"], "change": "delete_personality",
             "kind": "personality", "id": pid, "name": entry["name"]}
    back = " Revert the turn to bring it back." if before else ""
    return event, f"Moved the personality {entry['name']} to the trash.{back}"


# -- create_persona -------------------------------------------------------------

def _resolve(relay: str, ref: str) -> str | None:
    """A persona's id from its id or its display name (any case); None when there is none."""
    if _store.valid_id(ref):
        try:
            if _pstore.persona_folder(relay, ref).is_dir():
                return ref
        except PersonaRefused:
            pass
    want = " ".join(ref.split()).casefold()
    for view in _pstore.list_personas(relay):
        if view["name"].casefold() == want:
            return view["id"]
    return None


def _gone_words(relay: str, ref: str) -> str:
    names = [v["name"] for v in _pstore.list_personas(relay)]
    there = ("The personas are: " + ", ".join(names) + ".") if names else "There are no personas yet."
    return f"There is no persona called '{ref}' to copy from. {there}"


def create_refusal(params: dict, relay: str) -> str | None:
    try:
        name = _pstore.check_name(params.get("name"))
    except PersonaRefused as exc:
        return str(exc)
    sentence = refusal_for(name)
    if sentence:
        return f"The persona was not made. {sentence} Pick another name."
    ref = params.get("copy_from")
    if ref and _resolve(relay, ref) is None:
        return _gone_words(relay, ref)
    return None


def create(params: dict, ctx: Any, relay: str) -> str:
    """Make the persona; returns the result's JSON. Raises ``MakeupRefused``."""
    try:
        name = _pstore.check_name(params.get("name"))
        ref = params.get("copy_from") or None
        source = _resolve(relay, ref) if ref else None
        if ref and source is None:
            raise PersonaRefused(_gone_words(relay, ref))
        home = _places.ensure_home(relay)
        candidate = name
        for _ in range(_CREATE_TRIES):
            try:
                view = _pstore.create_persona(relay, candidate, copy_from=source)
                break
            except PersonaRefused as exc:
                if not str(exc).startswith(_TAKEN):
                    raise
                candidate = _pstore.free_name(home, name, start=2)
        else:
            raise PersonaRefused(_pstore.WRITE_FAILED)
    except PersonaRefused as exc:
        raise _store.MakeupRefused(str(exc)) from None
    return json.dumps({"summary": f"Made the persona {view['name']}. Pick it in the Persona "
                                  "panel to use it.",
                       "session_id": getattr(ctx, "session_id", "") or "",
                       "persona": {"id": view["id"], "name": view["name"]},
                       # the result card's sentence (persona c1 fix1, R1)
                       "makeup_event": {"action": "create_persona", "change": "create_persona",
                                        "kind": "persona", "id": view["id"],
                                        "name": view["name"]}},
                      ensure_ascii=False)
