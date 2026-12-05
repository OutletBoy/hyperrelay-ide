"""
persona part c2a -- the role catalogue: every role there is to pick, read from the files
=========================================================================================
One list for the AI's prompt (``prompt_lines``, the AVAILABLE ROLES section of
dynamic_registry.py), the AI's ``use_role`` (``find``) and the Settings list
(routes/roles.py ``library``), built from the persona library's three layers
(persona/library.py): the four built-in roles (read only), the person's own
(``<home>/roles/<id>.md``) and this project's (``.hyperrelay-shared/roles/``; the
project's file wins on a shared id). A file whose header never closes is listed as
needing repair, never hidden.

``roles.json`` (the old store) is the move's backup. It is never written by the move, and
it is read for the list only for the roles no file has: all of them while the move of
today's files has not finished (persona/migrate.py ``status`` is not ``done``: never run
yet, undone, or stopped part way), and once it has, only the ids the move never saw
(persona c2b: made in the old Settings screen since; the next start brings them in,
``migrate.bring_new_roles``). So a role the person made never goes missing, and one the
move moved is read from its file only. The active role's words (``role_text``) read the
library first and roles.json only for an id no file has.

``chats_using`` (persona c2b) counts the chats that picked each persona and role, for
the panel's "Used by". ``looks`` (persona-c2b fix1) is the icon and colour choices; each entry
carries its ``icon`` and ``color`` ("" = the usual look).

persona-c2b fix2: each entry carries ``enabled`` -- a role switched off (``enabled: false`` in
its file, or in roles.json for one not moved yet) is left out of the list unless
``include_off`` (Settings > Roles lists it Off, with its switch; the pickers, the AI's list and
use_role never see it). A "Not moved yet" role has its own actions: ``bring_one`` ("Move into
your roles folder": that one role made a file now, the move's adopt rules, recorded in
``<relay>/persona/roles-brought.json`` for today's home so it is never listed or moved twice;
``undo_bring``), ``delete_old`` (out of roles.json through the old store's own delete, kept
in ``<home>/.trash/old-roles/``; ``undo_delete_old`` puts it and its models' picks back) and
``switch`` (its Off, in roles.json; a file's, in its front matter).

Guide: docs/Master-Project-Guide/rebuild/backend/prompt/persona-store.md
"""

from __future__ import annotations

import json
import logging
import os
import re
from pathlib import Path
from typing import Any

from server.engine_rebuild.makeup import store as _mstore
from server.engine_rebuild.persona import library as _lib
from server.engine_rebuild.persona import places as _places
from server.engine_rebuild.persona.places import ROLES, TRASH, PersonaRefused

_log = logging.getLogger(__name__)

__all__ = ["HEADER", "MAX_LISTED", "NO_ROLE", "BUILTIN_WORDS", "entries", "find", "prompt_lines",
           "role_text", "names_words", "chats_using", "looks", "brought", "bring_one", "undo_bring",
           "delete_old", "undo_delete_old", "switch"]

HEADER = ("AVAILABLE ROLES (already exist -- do NOT recreate with role_write; to answer as one "
          "in this chat, role_write action use_role)")
MAX_LISTED = 100
BUILTIN_WORDS = _lib.BUILTIN_READ_ONLY   # what a built-in role's row says (Settings > Roles)
NO_ROLE = "default"          # the IDE's "no role" (agent_manager.LOCKED_ROLES)
RAW_MODE = "raw_mode"        # raw mode: never listed, never the AI's to pick
MAX_OLD_STORE_BYTES = 8 * 1024 * 1024
_MARKS = {"builtin": " (built in, read only)", "project": " (this project's)"}
TORN_MARK = " (needs repair: its header (---) never closes)"


def _locked() -> frozenset:
    from server.agent_manager import LOCKED_ROLES
    return LOCKED_ROLES


def _old_store(relay_dir: Any) -> dict:
    """roles.json as a dict ({} when there is none, it is too big, or it is torn)."""
    if not isinstance(relay_dir, str) or not relay_dir:
        return {}
    path = Path(relay_dir) / "roles.json"
    try:
        if not path.is_file() or path.stat().st_size > MAX_OLD_STORE_BYTES:
            return {}
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _moved(relay_dir: Any) -> dict | None:
    """``{file id: old roles.json id}`` for the role files the finished move made (its
    journal's role items), or None while the move has not finished (never run, undone,
    stopped part way, another home's)."""
    from server.engine_rebuild.persona import migrate
    journal = migrate.status(relay_dir)
    if journal.get("state") != "done":
        return None
    out = {}
    for item in journal.get("items") or []:
        if isinstance(item, dict) and item.get("what") == "role" and isinstance(item.get("id"), str):
            dst = item.get("dst") if isinstance(item.get("dst"), str) else ""
            out[Path(dst).stem if dst else item["id"]] = item["id"]
    return out


def looks() -> dict:
    """The pickers' choices (persona-c2b fix1): the old Roles screen's icons and colours."""
    return {"icons": [dict(i) for i in _lib.ROLE_ICONS], "colors": [dict(c) for c in _lib.ROLE_COLORS]}


def _old_looks(role: Any) -> dict:
    role = role if isinstance(role, dict) else {}
    return {key: _lib.look_value(key, role.get(key)) for key in _lib.LOOKS}


def entries(relay_dir: Any, project_root: Any = None, include_off: bool = False) -> list[dict]:
    """Every role to pick, sorted by name: the library's entries (``id, name,
    description, path, source, read_only, enabled``) each with ``torn``, then roles.json's
    roles no file has (source ``old``) -- all of them while the move has not finished;
    once it has, only the ids it never saw (persona c2b: made in the old Settings screen
    since; the next start brings them in, migrate.bring_new_roles), so a role the move
    did move -- deleted or renamed in its file since -- is never read from roles.json
    again; nor is one brought in on its own (fix2, ``brought``). A role switched off is
    left out unless *include_off* (fix2). Never raises: a list that cannot be read is empty
    (logged)."""
    try:
        found = []
        old_store = _old_store(relay_dir)
        moved = _moved(relay_dir)
        for entry in _lib.list_entries(relay_dir, "roles", project_root):
            text = _lib._read(Path(entry["path"]))
            entry = dict(entry, torn=bool(text is not None and _lib.is_torn(text)))
            if entry["source"] == "user" and moved and entry["id"] in moved:
                # fix1: the move wrote no icon line before fix2; the old screen's look shows until one is picked
                old = old_store.get(moved[entry["id"]])
                was = _old_looks(old)
                entry.update({key: entry.get(key) or was[key] for key in _lib.LOOKS})
                if (isinstance(old, dict) and old.get("enabled") is False
                        and "enabled" not in _lib.parse_md(text or "")[0]):
                    entry["enabled"] = False   # fix2: nor an Off line; roles.json's Off holds until switched
            found.append(entry)
        have = {e["id"] for e in found} | _locked() | set((moved or {}).values()) | set(brought(relay_dir))
        for rid, role in old_store.items():
            if rid in have or not _lib.valid_id(rid) or not isinstance(role, dict):
                continue
            name = role.get("name") if isinstance(role.get("name"), str) else rid
            found.append(dict({"id": rid, "name": " ".join(name.split())[:120] or rid,
                               "description": str(role.get("description") or "")[:500],
                               "path": "", "source": "old", "read_only": False, "torn": False,
                               "enabled": role.get("enabled", True) is not False},
                              **_old_looks(role)))
        found = [e for e in found if include_off or e.get("enabled", True)]
        return sorted(found, key=lambda e: (e["name"].casefold(), e["id"]))
    except Exception:
        _log.warning("roles: the role list could not be read", exc_info=True)
        return []


def find(relay_dir: Any, rid: Any, project_root: Any = None) -> dict | None:
    """The role *rid* in force (the project's over the person's over the built-in), or
    None. ``default`` (no role) and raw mode are not roles in this list."""
    if not _lib.valid_id(rid):
        return None
    return next((e for e in entries(relay_dir, project_root) if e["id"] == rid), None)


def names_words(relay_dir: Any, project_root: Any = None, limit: int = 40) -> str:
    """"The roles are: a, b, c." -- the ids, for a refusal that names what there is."""
    ids = [e["id"] for e in entries(relay_dir, project_root)]
    if not ids:
        return "There are no roles yet."
    more = f" and {len(ids) - limit} more" if len(ids) > limit else ""
    return "The roles are: " + ", ".join(ids[:limit]) + more + "."


def prompt_lines(relay_dir: Any, project_root: Any = None) -> str | None:
    """The AVAILABLE ROLES section: the header, then one line per role (the first
    ``MAX_LISTED``; the rest counted), built-in and project roles marked, a torn file
    marked as needing repair. None when there is no relay folder or no role."""
    if not relay_dir:
        return None
    found = entries(relay_dir, project_root)
    if not found:
        return None
    lines = []
    for entry in found[:MAX_LISTED]:
        mark = TORN_MARK if entry["torn"] else _MARKS.get(entry["source"], "")
        lines.append(f"- {entry['id']}: {entry['name']}{mark}")
    if len(found) > MAX_LISTED:
        lines.append(f"...and {len(found) - MAX_LISTED} more ({len(found)} roles in all).")
    return HEADER + "\n" + "\n".join(lines)


def role_text(relay_dir: Any, role_id: Any, project_root: Any = None) -> str | None:
    """The active role's words for the prompt: the library's file (project, then the
    person's, then the built-in) first, so an edit of the file -- the person's or the
    AI's -- is what the next turn reads; roles.json only for an id no file has (``default``
    and raw mode are only ever there). None when there are none (logged). Never raises."""
    try:
        if role_id not in _locked():
            found = _lib.prompt_entry(relay_dir, "roles", role_id, project_root, builtin=True)
            if found is not None:
                return found["text"].strip() or None
        role = _old_store(relay_dir).get(role_id)
        if not isinstance(role, dict):
            if role_id not in _locked():
                # a picked role that is in neither the role library nor roles.json is
                # dropped from the prompt -- say so, never silently
                _log.warning("agent_role: role %r is in neither the role library nor "
                             "roles.json; no role text is sent", role_id)
            return None
        prompt_file = role.get("prompt_file")
        if isinstance(prompt_file, str) and prompt_file:
            prompts = Path(relay_dir) / "prompts"
            path = prompts / prompt_file
            if not _places.is_inside(prompts, path):
                _log.warning("agent_role: role %r names a prompt file outside prompts/", role_id)
                return None
            return path.read_text(encoding="utf-8").strip() or None
        inline = role.get("system_instruction")
        return inline.strip() or None if isinstance(inline, str) else None
    except Exception:
        _log.warning("_build_agent_role: failed to load role %r -- skipping role block",
                     role_id, exc_info=True)
        return None


MAX_CHATS_COUNTED = 5000


def chats_using(chats_dir: Any) -> dict:
    """``{"persona": {id: n}, "role": {id: n}}``: how many chats picked each persona and
    role -- the chat's own pick, or a seat override's while it is on; a chat counts once
    per id whichever seats picked it. Read through server/chat_model_choice.py, so a
    deleted chat, or one made again under the same name, never counts its old picks; a
    choice file naming no pick is skipped unparsed (the first ``MAX_CHATS_COUNTED`` chat
    files). Never raises (logged)."""
    counts: dict = {"persona": {}, "role": {}}
    if not isinstance(chats_dir, str) or not chats_dir or not Path(chats_dir).is_dir():
        return counts
    try:
        from server import chat_model_choice as cmc
        names = sorted(p.name for p in Path(chats_dir).iterdir()
                       if p.suffix == ".json" and p.is_file())[:MAX_CHATS_COUNTED]
        for name in names:
            try:
                raw = cmc.choice_file_path(chats_dir, name).read_text(encoding="utf-8-sig")
            except OSError:
                continue
            if '"persona"' not in raw and '"role"' not in raw:
                continue
            picked: dict = {"persona": set(), "role": set()}
            for entry in cmc.read_choices(chats_dir, name).get("choices", {}).values():
                seat = entry.get("seat") if isinstance(entry.get("seat"), dict) else {}
                for kind in picked:
                    for pick in (entry.get(kind), seat.get(kind) if seat.get("on") is True else None):
                        if isinstance(pick, str) and pick:
                            picked[kind].add(pick)
            for kind, ids in picked.items():
                for pick in ids:
                    counts[kind][pick] = counts[kind].get(pick, 0) + 1
    except Exception:
        _log.warning("roles: the chats' picks could not be counted", exc_info=True)
    return counts


# ---------------------------------------------------------------------------
# persona-c2b fix2: a "Not moved yet" role's own actions, and the Off switch
# ---------------------------------------------------------------------------

BROUGHT_FILE = "roles-brought.json"
OLD_TRASH = "old-roles"
_OLD_TRASH_NAME = re.compile(r"^\d{8}T\d{12}Z-[a-z0-9][a-z0-9_-]{0,63}\.json$")
OLD_GONE = "That role is not in the old roles store any more, so nothing was changed."
HAS_FILE = "That role has a file already, so nothing was moved."
OLD_BACK_TAKEN = "A role with that id is in the old roles store again, so nothing was put back."
NO_MANAGER = "The old roles store could not be reached just now. Nothing was changed; try again."


def _brought_path(relay_dir: str) -> Path:
    return Path(relay_dir) / _places.SETTINGS_DIR / BROUGHT_FILE


def _brought_all(relay_dir: Any) -> dict:
    """The record: ``{old id: {"file", "home", "made"}}``. Never raises."""
    if not isinstance(relay_dir, str) or not relay_dir:
        return {}
    try:
        data = json.loads(_brought_path(relay_dir).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {rid: v for rid, v in data.items() if _lib.valid_id(rid) and isinstance(v, dict)
            and _lib.valid_id(v.get("file")) and isinstance(v.get("home"), str)} if isinstance(data, dict) else {}


def _here(relay_dir: Any, home: str) -> bool:
    try:
        return os.path.normcase(os.path.abspath(home)) == os.path.normcase(os.path.abspath(_places.home(relay_dir)))
    except (OSError, ValueError, TypeError):
        return False


def brought(relay_dir: Any) -> dict:
    """``{old id: file id}`` of the roles brought in one at a time into today's persona
    home ("Move into your roles folder"); another home's are not (the move brings them)."""
    return {rid: v["file"] for rid, v in _brought_all(relay_dir).items() if _here(relay_dir, v["home"])}


def _change_brought(relay_dir: str, change) -> None:
    path = _brought_path(relay_dir)
    with _mstore.lock_for(path):
        _mstore.atomic_write_text(path, json.dumps(change(_brought_all(relay_dir)), indent=1) + "\n")


def _old_row(relay_dir: Any, rid: Any, project_root: Any = None) -> dict:
    """The old-store role *rid* that the list shows as "Not moved yet", or refused."""
    role = _old_store(relay_dir).get(rid) if _lib.valid_id(rid) and rid not in _locked() else None
    if not isinstance(role, dict):
        raise PersonaRefused(OLD_GONE)
    row = next((e for e in entries(relay_dir, project_root, include_off=True) if e["id"] == rid), None)
    if row is None or row["source"] != "old":
        raise PersonaRefused(HAS_FILE)
    return role


def bring_one(relay_dir: Any, rid: Any, project_root: Any = None) -> dict:
    """"Move into your roles folder": the old-store role *rid* made a file in ``roles/`` now,
    by the move's rules -- its name ("<name> (mine)" for a built-in's), words, icon, colour
    and Off; a file already holding exactly that is reused, the person's own file at that
    name is never written over (the next free "-2"); recorded, so it is listed once and
    the move never makes it again. roles.json is not changed. Returns the file's entry."""
    from server.engine_rebuild.persona import migrate
    with migrate._RUN_LOCK:   # never beside the move of today's files
        role = _old_row(relay_dir, rid, project_root)
        name, stem = _lib.old_role_name(rid, role)
        wants = tuple(_lib.old_role_md(role, name, Path(relay_dir), bare=bare) for bare in (False, True))
        home = _places.ensure_home(relay_dir)
        folder, candidate, n = home / ROLES, stem, 1
        while (folder / f"{candidate}.md").exists() and _lib._read(folder / f"{candidate}.md") not in wants:
            n += 1
            candidate = f"{stem[:60]}-{n}"
        path = folder / f"{candidate}.md"
        made = not path.exists()
        try:
            if made:
                _mstore.atomic_write_text(path, wants[0])
            _change_brought(relay_dir, lambda d: dict(d, **{rid: {"file": candidate, "home": str(home), "made": made}}))
        except OSError:
            raise PersonaRefused(_lib.WRITE_FAILED) from None
    return _lib.get_entry(relay_dir, "roles", candidate)


def old_words(relay_dir: Any, rid: Any, project_root: Any = None) -> dict:
    """Open on a "Not moved yet" row: the role's name and words, read from roles.json on
    disk the way the move would write them (never the old store's in-memory copy)."""
    role = _old_row(relay_dir, rid, project_root)
    return {"id": rid, "name": _lib.old_role_name(rid, role)[0], "text": _lib.old_role_words(role, Path(relay_dir))}


def undo_bring(relay_dir: Any, rid: Any) -> dict:
    """The Undo of ``bring_one``: the file it made goes to the trash (kept; one it reused
    stays), and the role is "Not moved yet" again."""
    held = _brought_all(relay_dir).get(rid) if _lib.valid_id(rid) else None
    if not held:
        raise PersonaRefused(_lib.UNDO_GONE)
    if held.get("made") is True and _here(relay_dir, held["home"]):
        try:
            _lib.delete_entry(relay_dir, "roles", held["file"])
        except PersonaRefused:
            pass   # gone already: the record goes all the same
    try:
        _change_brought(relay_dir, lambda d: {k: v for k, v in d.items() if k != rid})
    except OSError:
        raise PersonaRefused(_lib.WRITE_FAILED) from None
    return {"back": rid}


def _fresh(manager: Any) -> Any:
    """The old store's manager, re-read from disk first (a hand edit, or another tab's,
    is never written over by a stale copy)."""
    if manager is None:
        raise PersonaRefused(NO_MANAGER)
    manager._load_roles()
    return manager


def delete_old(relay_dir: Any, manager: Any, rid: Any, project_root: Any = None) -> dict:
    """Delete a "Not moved yet" role: out of roles.json through the old store's own delete
    (its change history records it; the models that used it answer with no role), the role
    and those models kept in ``<home>/.trash/old-roles/`` for the Undo token returned."""
    role = _old_row(relay_dir, rid, project_root)
    manager = _fresh(manager)
    users = [a["id"] for a in manager.list_agents(redact_keys=True, include_disabled=True)
             if isinstance(a, dict) and a.get("role_id") == rid]
    from server.engine_rebuild.persona.store import _stamp
    bin_name = f"{_stamp()}-{rid}.json"
    held = _places.home(relay_dir) / TRASH / OLD_TRASH / bin_name
    try:
        _mstore.atomic_write_text(held, json.dumps({"id": rid, "role": role, "agents": users}, indent=1) + "\n")
    except OSError:
        raise PersonaRefused(_lib.WRITE_FAILED) from None
    ok, words = manager.delete_role(rid, actor="user")
    if not ok:
        held.unlink(missing_ok=True)
        raise PersonaRefused(words)
    return {"kind": "delete_old_role", "trash": bin_name}


def undo_delete_old(relay_dir: Any, manager: Any, bin_name: Any) -> dict:
    """The Undo of ``delete_old``: the role back in roles.json, whole, and each model that
    used it (and still has no role) given it again."""
    if not isinstance(bin_name, str) or not _OLD_TRASH_NAME.fullmatch(bin_name):
        raise PersonaRefused(_lib.UNDO_GONE)
    held = _places.home(relay_dir) / TRASH / OLD_TRASH / bin_name
    try:
        kept = json.loads(held.read_text(encoding="utf-8"))
        rid, role, users = kept["id"], kept["role"], kept.get("agents") or []
    except (OSError, ValueError, KeyError, TypeError):
        raise PersonaRefused(_lib.UNDO_GONE) from None
    manager = _fresh(manager)
    if rid in _old_store(relay_dir):
        raise PersonaRefused(OLD_BACK_TAKEN)
    ok, words = manager.add_role(rid, dict(role))
    if not ok:
        raise PersonaRefused(words)
    for agent in manager.list_agents(redact_keys=True, include_disabled=True):
        if agent.get("id") in users and agent.get("role_id") in (None, "", NO_ROLE):
            manager.update_agent_role(agent["id"], rid)
    held.unlink(missing_ok=True)
    return {"back": rid}


SWITCH_NOT_BOOL = "Switch it on (true) or off (false)."
SWITCH_READ_ONLY = "Only your own roles have a switch here; open a project role's file to change it."


def switch(relay_dir: Any, manager: Any, rid: Any, on: Any, project_root: Any = None) -> dict:
    """The Off switch: a role of the person's own, in its file (``enabled: true|false``,
    nothing else changed); a "Not moved yet" one, in roles.json (the old store's update).
    A built-in is read only; a project's role is the team's file."""
    if not isinstance(on, bool):
        raise PersonaRefused(SWITCH_NOT_BOOL)
    if rid in _lib.BUILTIN_ROLE_IDS:
        raise PersonaRefused(_lib.BUILTIN_READ_ONLY)
    row = next((e for e in entries(relay_dir, project_root, include_off=True) if e["id"] == rid), None)
    if row is None:
        raise PersonaRefused(_lib.NO_SUCH_ENTRY)
    if row["source"] == "user":
        return _lib.save_entry(relay_dir, "roles", {"enabled": on}, eid=rid)
    if row["source"] != "old":
        raise PersonaRefused(SWITCH_READ_ONLY)
    ok, words = _fresh(manager).update_role(rid, {"enabled": on})
    if not ok:
        raise PersonaRefused(words)
    return dict(row, enabled=on)
