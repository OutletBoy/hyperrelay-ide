"""
persona part b1 -- Route Handlers: the person's personas, roles and personalities

    GET  /api/persona/places                      every folder's path (home, personas,
                                                  personalities, roles, prompts, built-in
                                                  roles, the project's .hyperrelay-shared,
                                                  its name, whether it has git)
    GET  /api/persona/personas                    the personas, each with its parts' paths,
                                                  sources, states and who uses it; ``lost``:
                                                  profiles bound to a persona the home lacks;
                                                  ?agent_id= adds ``bound``: that profile's persona
    GET  /api/persona/personas/<id>               one persona
    GET  /api/persona/<roles|personalities>       the library, each with path, source
                                                  (builtin | user | project), read_only;
                                                  a role switched off only with ?include_off=1
    GET  /api/persona/<roles|personalities>/<id>  one file with its text
    GET  /api/persona/roles/<id>/old              c2b fix2: a "Not moved yet" role's name and
                                                  words, from roles.json on disk (read only)
    GET  /api/persona/move                        the move of today's files: its journal, and
                                                  ``seen``: the move whose notice was dismissed
    GET  /api/persona/move/candidates             the person's roles, offered as personalities
    GET  /api/persona/dryrun                      the move's dry run: every file it would move
                                                  and where, each persona's name, the backup's
                                                  name, what it cannot read -- writes nothing
                                                  (POST answers the same, for the person only)
    GET  /api/persona/folders?start=&path=        the folder picker (never above start)
    POST /api/persona/home                        {"folder"}      set the home
    POST /api/persona/bind                        {"agent_id", "persona": id or null}
    POST /api/persona/personas                    {"name", "copy_from"?}   New
    POST /api/persona/personas/<id>/<verb>        duplicate {name?} | rename {name} |
                                                  delete | part {part, source, with?, on?} |
                                                  own {part} | usual {usual} | repair |
                                                  dreams {text, writer?} |
                                                  keep (b2 cont: into the open project's
                                                  .hyperrelay-shared) | unkeep (its Undo)
    POST /api/persona/<roles|personalities>       {"name", "text", "description"?}  New
    POST /api/persona/<roles|personalities>/<id>  save   (a built-in role: 403)
    POST /api/persona/<roles|personalities>/<id>/<duplicate|delete>
                                                  (a role's delete {"source": "old"}: a role not
                                                  moved yet, out of roles.json, with Undo)
    POST /api/persona/roles/<id>/bring            c2b fix2: "Move into your roles folder" (Undo)
    POST /api/persona/roles/<id>/switch           {"on"} c2b fix2: the Off switch
    POST /api/persona/move                        run or finish the move {"again"?}
    POST /api/persona/move/undo                   put everything back
    POST /api/persona/move/seen                   {"at"}  its notice dismissed (every device)
    POST /api/persona/move/candidates             {"ids": [...]}  move those roles
    POST /api/persona/undo                        {"undo": <the token an action returned>}
    POST /api/persona/open                        {"kind", "id", "part"?} -> the file's path
                                                  for the editor (an empty part is made)
    POST /api/persona/reveal                      {"path"}  Show in folder (persona places only)
    GET  /api/persona/file?path=[&meta=1]         (b2) a persona .md file's text and stamp for
                                                  the editor (a folder: its .md pages and its
                                                  folders, for the Files panel); meta=1:
                                                  only {exists, stamp}, the outside-change poll
    POST /api/persona/file                        {"path", "text", "base_mtime_ns"?: the stamp}
                                                  the editor's save; 409 with the stamp when it changed outside

Every refusal is ``{"ok": false, "error": "<one plain sentence>"}`` -- 400 for what the
request got wrong, 403 for a write to a built-in role or a request as the AI, 404 for
an unknown persona or file, 503 while the relay folder is not set up; never a
traceback. ``/api/persona/`` is person-only (confinement/person_only_routes.py): the
AI's terminal and web tools cannot reach it; the AI gets its own verbs in part c.
"""

from __future__ import annotations

import logging
import subprocess
import sys
from urllib.parse import parse_qs, unquote, urlparse

from server import chat_model_choice as chat_choice
from server.engine_rebuild.makeup.store import AI_ROUTE_REFUSAL, NO_RELAY_ROUTE_REFUSAL
from server.engine_rebuild.persona import files, keep, library, migrate, parts, places, role_catalogue, store
from server.engine_rebuild.persona.library import BUILTIN_READ_ONLY
from server.engine_rebuild.persona.places import PersonaRefused
from server.routes.handler_utils import read_json_body, send_json_error, send_json_response
from server.routes.project_folders import REVEAL_AT_PC_ONLY, from_this_pc
from server.routes.shared_state import state

_log = logging.getLogger(__name__)

PREFIX = "/api/persona/"
# Every family this module answers; confinement/person_only_routes.py walls each one off
# from the AI's tools (tests/test_persona_b1.py holds the two lists equal). A path under
# any other head is not this module's (False: the server's own chain answers it).
ROUTE_HEADS = ("places", "personas", "roles", "personalities", "move", "folders", "home",
               "bind", "undo", "open", "reveal", "dryrun", "file")
_BROKEN = "Something went wrong reading or saving your personas. Nothing was changed."
_NOT_FOUND = {store.NO_SUCH_PERSONA, library.NO_SUCH_ENTRY, places.REVEAL_GONE}
_FORBIDDEN = {BUILTIN_READ_ONLY}
REVEAL_FAILED = "The file manager couldn't be opened. The file is at {path}."


def _project_root():
    getter = getattr(state, "get_active_project_root", None)
    try:
        return getter() if callable(getter) else None
    except Exception:
        return None


def _parts(route: str) -> list[str]:
    """The URL's parts after the prefix; [] when it is not one of ROUTE_HEADS."""
    if not route.startswith(PREFIX):
        return []
    found = [unquote(p) for p in route[len(PREFIX):].split("/")]
    return found if found[0] in ROUTE_HEADS else []


def _refuse(handler, message: str, status: int = 400) -> bool:
    send_json_error(handler, message, status=status)
    return True


def _guarded(handler, work) -> bool:
    try:
        return work()
    except files.Changed as changed:
        send_json_response(handler, {"ok": False, "error": str(changed), "changed": True,
                                     "mtime_ns": changed.mtime_ns, "stamp": str(changed.mtime_ns)}, status=409)
        return True
    except PersonaRefused as refused:
        text = str(refused)
        status = 404 if text in _NOT_FOUND else 403 if text in _FORBIDDEN else 400
        return _refuse(handler, text, status)
    except Exception:
        _log.exception("persona route failed")
        return _refuse(handler, _BROKEN, status=500)


def _ok(handler, **body) -> bool:
    send_json_response(handler, {"ok": True, **body})
    return True


# ---------------------------------------------------------------------------
# GET
# ---------------------------------------------------------------------------

def handle_get(handler, path, query):
    parts_ = _parts(urlparse(path).path)
    if not parts_ or not parts_[0]:
        return False
    if not state.relay_dir:
        return _refuse(handler, NO_RELAY_ROUTE_REFUSAL, status=503)
    return _guarded(handler, lambda: _get(handler, parts_, query))


def _get(handler, p, query):
    relay = state.relay_dir
    head = p[0]
    if p == ["places"]:
        return _ok(handler, places=places.folder_paths(relay, _project_root()))
    if p == ["personas"]:
        body = {"personas": store.list_personas(relay), "lost": store.lost_bindings(relay)}
        agent = (query.get("agent_id") or [""])[0]
        if agent:
            body["bound"] = places.bound_persona(relay, agent)   # b2: the panel's persona
        return _ok(handler, **body)
    if head == "personas" and len(p) == 2:
        return _ok(handler, persona=store.get_persona(relay, p[1]))
    if head in library.KINDS and len(p) == 1:
        found = library.list_entries(relay, head, _project_root())
        if head == "roles" and (query.get("include_off") or [""])[0] != "1":   # c2b fix2: Off is not offered
            off = {e["id"] for e in role_catalogue.entries(relay, _project_root(), include_off=True)
                   if not e["enabled"]}
            found = [e for e in found if e["id"] not in off]
        return _ok(handler, entries=found)
    if head in library.KINDS and len(p) == 2:
        return _ok(handler, entry=library.get_entry(relay, head, p[1], _project_root()))
    if head == "roles" and len(p) == 3 and p[2] == "old":   # c2b fix2: Open on a "Not moved yet" row
        return _ok(handler, entry=role_catalogue.old_words(relay, p[1], _project_root()))
    if p == ["move"]:   # fix1 F7: ``seen`` -- the move whose notice was dismissed, on every device
        return _ok(handler, move=migrate.status(relay), seen=places.move_notice_seen(relay))
    if p == ["move", "candidates"]:
        return _ok(handler, candidates=library.move_candidates(relay))
    if p == ["dryrun"]:
        return _ok(handler, plan=migrate.plan(relay, migrate.profiles_from(_manager())))
    if p == ["file"]:
        where = (query.get("path") or [""])[0]
        if (query.get("meta") or [""])[0] == "1":
            return _ok(handler, **files.stat_file(relay, where, _project_root()))
        return _ok(handler, **files.read_file(relay, where, _project_root()))
    if p == ["folders"]:
        start = (query.get("start") or [""])[0]
        sub = (query.get("path") or [""])[0]
        return _ok(handler, **places.list_folders(start, sub, relay))
    return False


# ---------------------------------------------------------------------------
# POST
# ---------------------------------------------------------------------------

def handle_post(handler, path):
    parsed = urlparse(path)
    p = _parts(parsed.path)
    if not p or not p[0]:
        return False
    data = read_json_body(handler)
    if data is None:
        return True
    if not isinstance(data, dict):
        return _refuse(handler, "The request body must be a JSON object.")
    if parse_qs(parsed.query).get("actor", ["user"])[0] == "ai" or data.get("actor", "user") == "ai":
        return _refuse(handler, AI_ROUTE_REFUSAL, status=403)
    if not state.relay_dir:
        return _refuse(handler, NO_RELAY_ROUTE_REFUSAL, status=503)
    return _guarded(handler, lambda: _post(handler, p, data))


def _post(handler, p, data):
    relay = state.relay_dir
    head = p[0]
    if p == ["home"]:
        return _ok(handler, home=places.set_home(relay, data.get("folder")))
    if p == ["bind"]:
        persona = data.get("persona")
        if persona is not None:
            store.get_persona(relay, persona)   # an unknown persona is refused, never bound
        places.bind(relay, data.get("agent_id"), persona)
        return _ok(handler, agent_id=data.get("agent_id"), persona=persona)
    if p == ["personas"]:
        return _ok(handler, persona=store.create_persona(relay, data.get("name"), data.get("copy_from")))
    if head == "personas" and len(p) == 3:
        return _persona_verb(handler, relay, p[1], p[2], data)
    if head in library.KINDS:
        return _library(handler, relay, p, data)
    if p == ["move"]:
        journal = migrate.run(relay, migrate.profiles_from(_manager()), again=data.get("again") is True)
        return _ok(handler, move=journal)
    if p == ["dryrun"]:
        return _ok(handler, plan=migrate.plan(relay, migrate.profiles_from(_manager())))
    if p == ["move", "undo"]:
        return _ok(handler, move=migrate.undo(relay))
    if p == ["move", "seen"]:
        return _ok(handler, seen=places.see_move_notice(relay, data.get("at")))
    if p == ["move", "candidates"]:
        return _ok(handler, **library.move_roles_to_personalities(relay, data.get("ids")))
    if p == ["undo"]:
        return _ok(handler, **_undo(relay, data.get("undo")))
    if p == ["open"]:
        return _ok(handler, **_open(relay, data))
    if p == ["reveal"]:
        return _reveal(handler, relay, data.get("path"))
    if p == ["file"]:
        return _ok(handler, **files.write_file(relay, data.get("path"), data.get("text"),
                                               data.get("base_mtime_ns"), _project_root()))
    return False


def _manager():
    getter = getattr(state, "get_agent_manager", None)
    try:
        return getter(state.relay_dir) if callable(getter) else None
    except Exception:
        return None


def _persona_verb(handler, relay, pid, verb, data):
    if verb == "duplicate":
        return _ok(handler, persona=store.duplicate_persona(relay, pid, data.get("name")))
    if verb == "rename":   # persona d1: the chats that picked it follow the new id
        renamed = store.rename_persona(relay, pid, data.get("name"))
        if renamed["id"] != pid:
            chat_choice.repoint_picks(state.chats_dir, "persona", pid, renamed["id"])
        return _ok(handler, persona=renamed)
    if verb == "delete":
        in_use = _in_use(relay, pid)
        if (in_use["models"] or in_use["chats"]) and data.get("confirm") is not True:
            send_json_response(handler, {"ok": False, "in_use": in_use,
                                         "error": _in_use_words(relay, pid, in_use)}, status=409)
            return True
        return _ok(handler, undo=store.delete_persona(relay, pid))
    if verb == "part" and data.get("source") == "copy":
        token = parts.copy_part(relay, pid, data.get("part"), data.get("with"), data.get("on"))
        return _ok(handler, persona=store.get_persona(relay, pid), undo=token, words=token["words"])
    if verb == "part":
        return _ok(handler, persona=parts.set_part(relay, pid, data.get("part"), data.get("source"),
                                                   data.get("with"), data.get("on")))
    if verb == "own":
        return _ok(handler, undo=parts.make_own(relay, pid, data.get("part")),
                   persona=store.get_persona(relay, pid))
    if verb == "usual":
        return _ok(handler, persona=parts.set_usual(relay, pid, data.get("usual")))
    if verb == "repair":
        return _ok(handler, persona=parts.repair_persona(relay, pid))
    if verb == "dreams":
        return _ok(handler, path=parts.append_dreams(relay, pid, data.get("text"), data.get("writer")))
    if verb == "keep":     # b2 cont: always the open project, never a path from the request
        return _ok(handler, **keep.keep(relay, pid, _project_root()))
    if verb == "unkeep":
        return _ok(handler, **keep.unkeep(relay, pid))
    return False


def _in_use(relay, pid) -> dict:
    """persona d1: the models bound to persona *pid* (their names) and the chats that
    picked it (their file names), so a Delete can ask first and name them."""
    manager = _manager()
    keys = [k for k, v in places.read_settings(relay)["profiles"].items() if v == pid]
    models = []
    for agent in (manager.list_agents(include_disabled=True) if manager else []):
        if places.profile_key(agent.get("id")) in keys:
            models.append(agent.get("name") or agent.get("id"))
    return {"models": models, "chats": chat_choice.chats_picking(state.chats_dir, "persona", pid)}


def _in_use_words(relay, pid, in_use) -> str:
    name = store.get_persona(relay, pid)["name"]
    bits = list(in_use["models"])
    n = len(in_use["chats"])
    if n:
        bits.append(f"{n} chat" + ("" if n == 1 else "s"))
    return (f"{name} is in use by {', '.join(bits)}. Delete it anyway? It goes to the trash in "
            "your HyperRelay folder, and they use no persona until you pick another. Undo brings it back.")


def _library(handler, relay, p, data):
    kind = p[0]
    if len(p) == 1:
        return _ok(handler, entry=library.save_entry(relay, kind, data))
    if len(p) == 2:
        return _ok(handler, entry=library.save_entry(relay, kind, data, eid=p[1]))
    if len(p) == 3 and p[2] == "duplicate":
        # c2b fix2: a role the move wrote before its look lines keeps the look the list shows
        shown = next((e for e in role_catalogue.entries(relay, _project_root(), include_off=True)
                      if e["id"] == p[1]), {}) if kind == "roles" else {}
        return _ok(handler, entry=library.duplicate_entry(relay, kind, p[1], _project_root(), looks=shown))
    if len(p) == 3 and p[2] == "rename" and kind == "personalities":   # persona d1
        return _ok(handler, entry=library.rename_entry(relay, kind, p[1], data.get("name")))
    if len(p) == 3 and p[2] == "delete" and kind == "roles" and data.get("source") == "old":
        return _ok(handler, undo=role_catalogue.delete_old(relay, _manager(), p[1], _project_root()))
    if len(p) == 3 and p[2] == "delete":
        return _ok(handler, undo=library.delete_entry(relay, kind, p[1]))
    if len(p) == 3 and kind == "roles" and p[2] == "bring":   # c2b fix2: "Move into your roles folder"
        return _ok(handler, entry=role_catalogue.bring_one(relay, p[1], _project_root()),
                   undo={"kind": "bring_role", "id": p[1]})
    if len(p) == 3 and kind == "roles" and p[2] == "switch":   # c2b fix2: the Off switch
        return _ok(handler, entry=role_catalogue.switch(relay, _manager(), p[1], data.get("on"), _project_root()))
    return False


def _undo(relay, token):
    """One Undo for every undoable action; the token is what the action returned."""
    if not isinstance(token, dict):
        raise PersonaRefused(store.UNDO_GONE)
    kind = token.get("kind")
    if kind == "delete":
        return {"persona": store.undo_delete(relay, token.get("trash"))}
    if kind in ("make_own", "copy_part"):
        return {"persona": parts.undo_copy(relay, token)}
    if kind == "delete_entry":
        return {"entry": library.undo_delete_entry(relay, token.get("of"), token.get("trash"))}
    if kind == "move_roles":
        return library.undo_move_roles(relay, token.get("moved"))
    if kind == "bring_role":   # c2b fix2
        return role_catalogue.undo_bring(relay, token.get("id"))
    if kind == "delete_old_role":
        return role_catalogue.undo_delete_old(relay, _manager(), token.get("trash"))
    raise PersonaRefused(store.UNDO_GONE)


def _open(relay, data):
    """The file the editor opens (b2), made empty when the part has none yet."""
    kind = data.get("kind")
    if kind in library.KINDS:
        entry = library.get_entry(relay, kind, data.get("id"), _project_root())
        return {"path": entry["path"], "read_only": entry["read_only"],
                "notice": BUILTIN_READ_ONLY if entry["read_only"] else ""}
    if kind != "persona":
        raise PersonaRefused("Pick a persona, a role or a personality to open.")
    return parts.open_part(relay, data.get("id"), data.get("part"))


def reveal_command(path: str, platform: str):
    """What Show in folder runs, never through a shell. Windows: one command line,
    because Explorer reads ``/select,"<path>"`` itself and not by the C runtime's rules
    -- a list would quote the whole argument and Explorer, given a path with a space
    or a comma, opens the wrong folder (fix1 F10). A Windows path cannot hold a ``"``;
    one that does is refused, so the quote can never be closed early."""
    if platform == "win32":
        if '"' in path:
            raise PersonaRefused(places.REVEAL_OUTSIDE)
        return f'explorer /select,"{path}"'
    if platform == "darwin":
        return ["open", "-R", path]
    import os
    return ["xdg-open", os.path.dirname(path)]


def _launch(path: str) -> None:
    """Show *path* in the system file manager."""
    subprocess.Popen(reveal_command(path, sys.platform))


def _reveal(handler, relay, raw):
    if not from_this_pc(handler):     # a window on an unattended PC helps nobody (phonefolder)
        return _refuse(handler, REVEAL_AT_PC_ONLY, 409)
    target = places.reveal_target(raw, relay, _project_root())
    try:
        _launch(target)
    except Exception:
        _log.warning("persona: the file manager would not open", exc_info=True)
        send_json_response(handler, {"ok": False, "error": REVEAL_FAILED.format(path=target),
                                     "path": target}, status=500)
        return True
    return _ok(handler, path=target)
