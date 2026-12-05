"""
persona part b1 -- the roles and the personalities, one .md file each
=====================================================================
Three layers, read fresh on every call (an outside edit or delete shows on the next
read), later ones winning by id:

1. ``builtin`` -- the four built-in roles (Supervisor, Worker, Helper, Reviewer) that
   ship inside the IDE (``persona/builtin_roles/``), ``read_only``: nothing is ever
   written there; Duplicate to edit makes "<Role> (my copy)" as the person's own.
2. ``user`` -- ``<home>/roles/<id>.md`` and ``<home>/personalities/<id>.md``.
3. ``project`` -- ``<project>/.hyperrelay-shared/roles/`` and ``personalities/`` (b2 cont;
   an old ``.hyperrelay/`` FOLDER is read below it): a project
   file with the same id wins inside that project.

Writes go to the user layer; persona c2a: a write may name the project's place instead
(``place="project"``, ``.hyperrelay-shared`` only, never through a link out of the project).

A file is Markdown with an optional front matter block (``---`` / ``name: ...`` /
``description: ...`` / ``---``) above its text; without one the name is the id. The
id is the file name and follows the roles' id pattern; the name is free text. A role's
front matter may also carry ``icon:`` and ``color:`` (persona-c2b fix1: the Settings > Roles
pickers, ROLE_ICONS / ROLE_COLORS) and ``enabled: false`` (persona-c2b fix2: switched off,
left out of the role pickers); every save keeps them unless it sets them.

persona-c2b fix2: a save of an existing file that leaves out ``text`` changes only the
front-matter lines it names (``_save_lines``): the words, every other line and the line
endings stay byte for byte (a CRLF file stays CRLF). ``old_role_md`` is an old-store role
as its file -- one rendering for the move and for "Move into your roles folder".
"""

from __future__ import annotations

import json
import logging
import os
import re
from pathlib import Path
from typing import Any

from server.engine_rebuild.makeup import store as _mstore
from server.engine_rebuild.makeup.store import MAX_PERSONALITY_TEXT_CHARS, valid_id
from server.engine_rebuild.persona import places as _places
from server.engine_rebuild.persona.places import (
    BUILTIN_ROLES_DIR, PERSONALITIES, ROLES, TRASH, PersonaRefused,
)
from server.engine_rebuild.persona.store import _stamp, check_name, numbered, slug_for

_log = logging.getLogger(__name__)

KINDS = {"roles": ROLES, "personalities": PERSONALITIES}
BUILTIN_ROLE_IDS = ("supervisor", "worker", "helper", "reviewer")
MAX_ENTRY_BYTES = 256 * 1024
_TRASH_NAME = re.compile(r"^\d{8}T\d{12}Z-[a-z0-9][a-z0-9_-]{0,63}\.md$")

BUILTIN_READ_ONLY = "Built-in role -- read only. Duplicate to edit."
KIND_UNKNOWN = "Pick roles or personalities."
NO_SUCH_ENTRY = "There is no file with that name."
TEXT_TOO_LONG = (f"The text is over the {MAX_PERSONALITY_TEXT_CHARS:,}-character limit; "
                 "shorten it and save again.")
WRITE_FAILED = "The file could not be saved because the disk refused the write. Nothing was changed."
UNDO_GONE = "There is nothing to undo there any more."
ENTRY_EXISTS = "A file with that id exists already; change it instead of adding it."
ENTRY_UNREADABLE = "That file could not be read just now, so nothing was changed. Try again."
FLAGS = ("enabled", "locked")   # a personality's switches, kept as front-matter lines
ROLES_MOVED_FILE = "roles-moved.json"

# persona-c2b fix1: a role's icon and colour, ``icon:`` / ``color:`` front-matter lines --
# the old Roles screen's choices (its P20_ROLE_ICONS / P20_ROLE_COLORS), in its order. A
# closed set: the pickers offer exactly these (GET /api/roles ``looks``) and
# tests/test_persona_c2b.py pins them to the old screen's. An icon a person wrote by hand
# is kept and shown when it is an icon name (ICON_NAME); a colour must be one of these.
ROLE_ICONS = tuple({"icon": "fa-" + i, "label": label} for i, label in (
    ("robot", "Robot"), ("user-astronaut", "Astronaut"), ("sitemap", "Sitemap"), ("cube", "Cube"),
    ("masks-theater", "Theater"), ("database", "Database"), ("code", "Code"), ("bug", "Bug"),
    ("shield-halved", "Shield"), ("palette", "Palette"), ("pen-nib", "Pen"), ("music", "Music"),
    ("magnifying-glass", "Search"), ("brain", "Brain"), ("flask", "Flask"), ("book", "Book"),
    ("gears", "Gears"), ("wand-magic-sparkles", "Wand"), ("bolt", "Bolt"), ("fire", "Fire"),
    ("graduation-cap", "Grad cap"), ("microchip", "Chip"), ("terminal", "Terminal"),
    ("network-wired", "Network"), ("user-secret", "Secret"), ("hammer", "Hammer"),
    ("rocket", "Rocket"), ("lightbulb", "Idea"), ("chart-line", "Chart"), ("spider", "Spider")))
ROLE_COLORS = tuple({"color": c, "hex": hx, "label": label} for c, hx, label in (
    ("text-gray-400", "#9ca3af", "Gray"), ("text-red-400", "#f87171", "Red"),
    ("text-orange-400", "#fb923c", "Orange"), ("text-amber-400", "#fbbf24", "Amber"),
    ("text-yellow-400", "#facc15", "Yellow"), ("text-lime-400", "#a3e635", "Lime"),
    ("text-green-400", "#4ade80", "Green"), ("text-emerald-400", "#34d399", "Emerald"),
    ("text-teal-400", "#2dd4bf", "Teal"), ("text-cyan-400", "#22d3ee", "Cyan"),
    ("text-sky-400", "#38bdf8", "Sky"), ("text-blue-400", "#60a5fa", "Blue"),
    ("text-blue-500", "#3b82f6", "Deep blue"), ("text-indigo-400", "#818cf8", "Indigo"),
    ("text-violet-400", "#a78bfa", "Violet"), ("text-purple-400", "#c084fc", "Purple"),
    ("text-fuchsia-400", "#e879f9", "Fuchsia"), ("text-pink-400", "#f472b6", "Pink"),
    ("text-rose-400", "#fb7185", "Rose"), ("text-gray-500", "#6b7280", "Dim gray")))
LOOKS = ("icon", "color")
ROLE_LINES = LOOKS + ("enabled",)   # fix2: a role's lines a save keeps unless it sets them
LINE_ONLY = {"roles": set(ROLE_LINES), "personalities": set(FLAGS)}   # a save of only these needs a file
ICON_NAME = re.compile(r"^fa-[a-z0-9]+(?:-[a-z0-9]+)*$")
ICON_UNKNOWN = "Pick an icon from the list."
COLOR_UNKNOWN = "Pick a colour from the list."
TORN_UNCHANGED = "Its header (---) never closes, so it was not changed. Open it and add the closing --- line first."


def look_value(key: str, value: Any) -> str:
    """A role's icon or colour as shown: the value when it is an icon name (``icon``) or one
    of ROLE_COLORS (``color``), else "" (the usual look)."""
    if not isinstance(value, str) or len(value) > 48:
        return ""
    if key == "icon":
        return value if ICON_NAME.fullmatch(value) else ""
    return value if any(c["color"] == value for c in ROLE_COLORS) else ""


def _check_looks(fields: dict) -> dict:
    """The icon / colour lines a save asks for ("" = back to the usual), refused in words
    when one is not on the list."""
    out = {}
    for key, refusal in (("icon", ICON_UNKNOWN), ("color", COLOR_UNKNOWN)):
        if key in fields:
            value = fields[key]
            if value != "" and (not isinstance(value, str) or look_value(key, value) != value):
                raise PersonaRefused(refusal)
            out[key] = value
    return out


def _kind(kind: Any) -> str:
    if kind not in KINDS:
        raise PersonaRefused(KIND_UNKNOWN)
    return KINDS[kind]


# ---------------------------------------------------------------------------
# The file format
# ---------------------------------------------------------------------------

def parse_md(text: str) -> tuple[dict, str]:
    """(front matter as a dict of simple ``key: value`` lines, the body)."""
    lines = text.replace("\r\n", "\n").split("\n")
    if not lines or lines[0].strip() != "---":
        return {}, text
    for end in range(1, min(len(lines), 50)):
        if lines[end].strip() == "---":
            meta = {}
            for line in lines[1:end]:
                key, sep, value = line.partition(":")
                if sep and re.fullmatch(r"[a-z_]{1,32}", key.strip()):
                    meta[key.strip()] = value.strip()
            return meta, "\n".join(lines[end + 1:]).lstrip("\n")
    return {}, text   # an opening line with no close: all of it is the text


def is_torn(text: str) -> bool:
    """A front matter that opens and never closes (a hand edit gone wrong): its file is
    listed as needing repair and never changed by the AI (persona c1, c2a)."""
    first = text.replace("\r\n", "\n").split("\n", 1)[0]
    return first.strip() == "---" and parse_md(text) == ({}, text)


def render_md(meta: dict, body: str) -> str:
    head = [f"{k}: {' '.join(str(v).split())}" for k, v in meta.items() if v not in ("", None)]
    if not head:
        return body if not body.startswith("---") else "\n" + body
    return "---\n" + "\n".join(head) + "\n---\n\n" + body


def _read(path: Path) -> str | None:
    try:
        if path.stat().st_size > MAX_ENTRY_BYTES:
            return None
        return path.read_bytes().decode("utf-8", errors="replace")
    except OSError:
        return None


def _entry(path: Path, source: str, *, with_text: bool = False) -> dict | None:
    text = _read(path)
    if text is None:
        return None
    meta, body = parse_md(text)
    out = {"id": path.stem, "name": (meta.get("name") or path.stem)[:120],
           "description": meta.get("description", "")[:500], "path": str(path),
           "source": source, "read_only": source == "builtin", "empty": not body.strip()}
    if path.parent.name == PERSONALITIES:
        out["locked"] = meta.get("locked") == "true"   # b2 cont2: the row says so; Delete refuses
    else:   # persona-c2b fix1: a role's icon and colour ("" = the usual look); fix2: its switch
        out.update({key: look_value(key, meta.get(key)) for key in LOOKS})
        out["enabled"] = meta.get("enabled") != "false"
    if with_text:
        out["text"] = body
    return out


# ---------------------------------------------------------------------------
# Reads
# ---------------------------------------------------------------------------

def _layer_dirs(relay_dir: Any, kind: str, project_root: Any) -> list[tuple[str, Path]]:
    sub = _kind(kind)
    dirs: list[tuple[str, Path]] = []
    if sub == ROLES:
        dirs.append(("builtin", BUILTIN_ROLES_DIR))
    dirs.append(("user", _places.home(relay_dir) / sub))
    # the old .hyperrelay FOLDER (when one was made) first, so .hyperrelay-shared wins
    for project in (_places.legacy_project_layer(project_root), _places.project_layer(project_root)):
        if project is not None and _places.is_inside(project_root, project / sub):
            dirs.append(("project", project / sub))   # a layer linked out of the project is not read
    return dirs


def _files(folder: Path) -> list[Path]:
    """The layer's .md files. A file that is a link leading out of its folder (a cloned
    project can carry one) is left out: never read, never shown, never in a prompt."""
    try:
        return [p for p in folder.iterdir()
                if p.suffix == ".md" and valid_id(p.stem) and p.is_file()
                and _places.is_inside(folder, p)]
    except OSError:
        return []


def list_entries(relay_dir: Any, kind: Any, project_root: Any = None) -> list[dict]:
    """Every role or personality with its path, source and read-only flag, sorted by name."""
    found: dict[str, dict] = {}
    for source, folder in _layer_dirs(relay_dir, kind, project_root):
        for path in _files(folder):
            entry = _entry(path, source)
            if entry is not None:
                found[entry["id"]] = entry
    return sorted(found.values(), key=lambda e: (e["name"].casefold(), e["id"]))


def get_entry(relay_dir: Any, kind: Any, eid: Any, project_root: Any = None) -> dict:
    """One entry with its text, the layer in force (project over user over built-in)."""
    if not valid_id(eid):
        raise PersonaRefused(NO_SUCH_ENTRY)
    for source, folder in reversed(_layer_dirs(relay_dir, kind, project_root)):
        path = folder / f"{eid}.md"
        if path.is_file() and _places.is_inside(folder, path):
            entry = _entry(path, source, with_text=True)
            if entry is not None:
                return entry
    raise PersonaRefused(NO_SUCH_ENTRY)


def prompt_entry(relay_dir: Any, kind: Any, eid: Any, project_root: Any = None, *,
                 builtin: bool = False) -> dict | None:
    """What the system prompt reads for a role or personality id (b2): ``{id, name, text,
    enabled, source}`` from the project's or the person's file (the built-in layer only
    when *builtin*), or None when there is none. Never raises: a prompt build must not
    fail on a file -- the reader falls back to its old store."""
    try:
        if not valid_id(eid):
            return None
        for source, folder in reversed(_layer_dirs(relay_dir, kind, project_root)):
            if source == "builtin" and not builtin:
                continue
            path = folder / f"{eid}.md"
            if not (path.is_file() and _places.is_inside(folder, path)):
                continue
            text = _read(path)
            if text is None:
                continue
            meta, body = parse_md(text)
            return {"id": eid, "name": (meta.get("name") or eid)[:120], "text": body,
                    "enabled": meta.get("enabled") != "false", "source": source}
    except Exception:
        _log.warning("persona: could not read the %s %r for the prompt", kind, eid, exc_info=True)
    return None


# ---------------------------------------------------------------------------
# Writes (the user layer only; a built-in is never written)
# ---------------------------------------------------------------------------

def _user_path(relay_dir: Any, kind: Any, eid: Any) -> Path:
    if not valid_id(eid):
        raise PersonaRefused(NO_SUCH_ENTRY)
    sub = _kind(kind)
    if sub == ROLES and eid in BUILTIN_ROLE_IDS:
        raise PersonaRefused(BUILTIN_READ_ONLY)
    return _places.ensure_home(relay_dir) / sub / f"{eid}.md"


PLACE_UNKNOWN = "The place must be yours (the person's library) or project (this project's)."
PROJECT_PLACE_UNSAFE = ("This project's shared folder (.hyperrelay-shared) leads out of the "
                        "project, so nothing was written there.")
NO_PROJECT = "There is no project open, so there is no project place to write to."


def _project_path(project_root: Any, kind: Any, eid: Any) -> Path:
    """persona c2a: ``<project>/.hyperrelay-shared/<kind>/<id>.md`` -- the project's place
    (the old ``.hyperrelay`` folder is read, never written). A shared folder or kind folder
    that leads out of the project (a link a cloned repo can carry) is refused."""
    if not valid_id(eid):
        raise PersonaRefused(NO_SUCH_ENTRY)
    sub = _kind(kind)
    if sub == ROLES and eid in BUILTIN_ROLE_IDS:
        raise PersonaRefused(BUILTIN_READ_ONLY)
    layer = _places.project_layer(project_root)
    if layer is None:
        raise PersonaRefused(NO_PROJECT)
    path = layer / sub / f"{eid}.md"
    for step in (layer, layer / sub, path):
        if os.path.lexists(step) and not _places.is_inside(project_root, step):
            raise PersonaRefused(PROJECT_PLACE_UNSAFE)
    return path


def _place_path(relay_dir: Any, kind: Any, eid: Any, place: str, project_root: Any) -> Path:
    return (_project_path(project_root, kind, eid) if place == "project"
            else _user_path(relay_dir, kind, eid))


def _taken(relay_dir: Any, kind: Any) -> tuple[set[str], set[str]]:
    entries = list_entries(relay_dir, kind)
    return {e["name"].casefold() for e in entries}, {e["id"] for e in entries}


def save_entry(relay_dir: Any, kind: Any, fields: Any, eid: Any = None, *,
               new: bool = False, seen: dict | None = None, place: str = "user",
               project_root: Any = None) -> dict:
    """Create (no *eid*: the id comes from the name) or save the person's own file.

    persona c1 (the AI's makeup_write): *new* refuses, under the file's lock, an *eid*
    whose file exists (``ENTRY_EXISTS``); *seen*, when given, gets ``before`` (the file's
    text read under the same lock, "" when there was none) and ``after`` (what was
    written), so the turn's Undo record is the true before and after. persona c2a:
    *place* ``"project"`` writes the project's file (``_project_path``) instead, and
    *seen* also gets the ``path`` written."""
    if place not in ("user", "project"):
        raise PersonaRefused(PLACE_UNKNOWN)
    if not isinstance(fields, dict):
        raise PersonaRefused("Send the file as an object with a name and a text.")
    looks = _check_looks(fields) if kind == "roles" else {}
    if (eid is not None and not new and fields and "text" not in fields
            and (set(fields) <= LINE_ONLY.get(kind, set())
                 or _place_path(relay_dir, kind, eid, place, project_root).is_file())):
        # fix2: no text sent -- the words are kept; only the lines it names change
        return _save_lines(relay_dir, kind, eid, fields, place, project_root, seen)
    text = fields.get("text", "")
    if not isinstance(text, str):
        raise PersonaRefused("The text must be text.")
    if len(text) > MAX_PERSONALITY_TEXT_CHARS:
        raise PersonaRefused(TEXT_TOO_LONG)
    description = _description(fields.get("description", ""))
    if eid is None:
        name = check_name(fields.get("name"))
        names, ids = _taken(relay_dir, kind)
        eid = slug_for(name)
        if name.casefold() in names or eid in ids or (kind == "roles" and eid in BUILTIN_ROLE_IDS):
            n = 2
            while numbered(name, n).casefold() in names or slug_for(numbered(name, n)) in ids:
                n += 1
            raise PersonaRefused(f"That name is taken -- try {numbered(name, n)}.")
    else:
        current = _place_path(relay_dir, kind, eid, place, project_root)
        old = _read(current)
        name = check_name(fields.get("name") or (parse_md(old)[0].get("name") if old else "") or eid)
    flags = {}
    for key in FLAGS:
        if key in fields and not isinstance(fields[key], bool):
            raise PersonaRefused(f"The {key} switch must be on (true) or off (false).")
    path = _place_path(relay_dir, kind, eid, place, project_root)
    try:
        with _mstore.lock_for(path):
            old = _read(path)
            if new and path.exists():
                raise PersonaRefused(ENTRY_EXISTS)   # an empty file is an entry too (b1)
            if seen is not None and old is None and path.exists():
                raise PersonaRefused(ENTRY_UNREADABLE)   # an Undo of "" would delete it
            if kind == "personalities":
                flags = _kept_flags(old, fields, name, description, text)
            elif kind == "roles":   # fix1/fix2: a save keeps the icon, colour and Off lines unless it sets them
                kept = parse_md(old)[0] if old is not None else {}
                flags = dict({key: kept.get(key, "") for key in ROLE_LINES}, **looks)
                if "enabled" in fields:
                    flags["enabled"] = "true" if fields["enabled"] else "false"
            rendered = render_md({"name": name, "description": description, **flags}, text)
            _mstore.atomic_write_text(path, rendered)
            if seen is not None:
                seen.update(before=old or "", after=rendered, path=str(path))
    except OSError:
        raise PersonaRefused(WRITE_FAILED) from None
    return get_entry(relay_dir, kind, eid, project_root if place == "project" else None)


def _description(value: Any) -> str:
    if not isinstance(value, str) or len(value) > 500:
        raise PersonaRefused("The description must be a short text.")
    return value


def _save_lines(relay_dir: Any, kind: Any, eid: Any, fields: dict, place: str = "user",
                project_root: Any = None, seen: dict | None = None) -> dict:
    """fix2 (fix1 F2 and c2b fix1 before it): a save of an existing file that sends no
    ``text`` -- a name, a description, the icon or colour, a switch (a personality's lock
    and on switch, a role's Off) -- changes only the front-matter lines it names; the words,
    every other line and the line endings stay byte for byte. A file there is not is
    refused, never made; a torn one is never changed; a locked personality changes only
    its lock."""
    lines: dict = {}
    if fields.get("name"):   # "" keeps the name (the full save's rule)
        lines["name"] = check_name(fields["name"])
    if "description" in fields:
        lines["description"] = _description(fields["description"])
    if kind == "roles":
        lines.update(_check_looks(fields))
    for key in (("enabled",) if kind == "roles" else FLAGS):
        if key in fields:
            if not isinstance(fields[key], bool):
                raise PersonaRefused(f"The {key} switch must be on (true) or off (false).")
            on = fields[key]
            if kind == "roles":   # a role's switch is said both ways: its On holds over roles.json's Off
                lines[key] = "true" if on else "false"
            elif key == "enabled":
                lines[key] = "" if on else "false"
            else:
                lines[key] = "true" if on else ""
    path = _place_path(relay_dir, kind, eid, place, project_root)
    try:
        with _mstore.lock_for(path):
            old = _read(path)
            if old is None:
                raise PersonaRefused(NO_SUCH_ENTRY)
            if is_torn(old):
                raise PersonaRefused(TORN_UNCHANGED)
            meta = parse_md(old)[0]
            was = {"name": meta.get("name") or eid, "description": meta.get("description", ""),
                   "enabled": "false" if meta.get("enabled") == "false" else ""}
            if kind == "personalities" and meta.get("locked") == "true" and fields.get("locked", True) and any(
                    key in lines and lines[key] != was[key] for key in was):
                raise PersonaRefused(_mstore.personality_locked(meta.get("name") or eid))
            new = with_lines(old, lines)
            if new != old:
                _mstore.atomic_write_text(path, new)
            if seen is not None:
                seen.update(before=old, after=new, path=str(path))
    except OSError:
        raise PersonaRefused(WRITE_FAILED) from None
    return get_entry(relay_dir, kind, eid, project_root if place == "project" else None)


def with_lines(old: str, lines: dict) -> str:
    """*old* with only the named front-matter lines set ("" = the line removed; a second
    line for a key goes too): every other line, the words and the line endings stay byte
    for byte. A file with no front matter gets one above its words, in its own endings."""
    lines = {k: " ".join(str(v).split()) for k, v in lines.items()}
    rows = re.split(r"(?<=\n)", old)
    end = None
    if rows[0].strip() == "---":
        end = next((i for i in range(1, min(len(rows), 50)) if rows[i].strip() == "---"), None)
    first = old.find("\n")
    nl = "\r\n" if first > 0 and old[first - 1] == "\r" else "\n"
    if end is None:
        head = [f"{k}: {v}{nl}" for k, v in lines.items() if v]
        return "---" + nl + "".join(head) + "---" + nl + nl + old if head else old
    out, done = [], set()
    for row in rows[1:end]:
        key, sep, value = row.partition(":")
        key = key.strip()
        if not (sep and key in lines):
            out.append(row)
            continue
        if key not in done and lines[key]:
            ending = row[len(row.rstrip("\r\n")):] or nl
            out.append(row if value.strip() == lines[key] else f"{key}: {lines[key]}{ending}")
        done.add(key)
    out += [f"{k}: {v}{nl}" for k, v in lines.items() if v and k not in done]
    return rows[0] + "".join(out) + "".join(rows[end:])


def _kept_flags(old: str | None, fields: dict, name: str, description: str, text: str) -> dict:
    """A personality's ``enabled`` and ``locked`` lines survive a save (fix1 F7); a field
    sent as a boolean changes its line. A locked personality changes only its lock: any
    other change is refused in words, the file untouched."""
    meta, body = parse_md(old) if old is not None else ({}, "")
    was = {"enabled": meta.get("enabled") != "false", "locked": meta.get("locked") == "true"}
    now = {key: fields[key] if key in fields else was[key] for key in FLAGS}
    if was["locked"] and now["locked"] and (
            name != meta.get("name", name) or description != meta.get("description", "")
            or text != body or now["enabled"] != was["enabled"]):
        raise PersonaRefused(_mstore.personality_locked(meta.get("name") or name))
    return {"enabled": "" if now["enabled"] else "false", "locked": "true" if now["locked"] else ""}


def old_role_name(rid: str, role: dict) -> tuple[str, str]:
    """(name, file id) of an old-store role as the move names it: one named like a built-in
    role (or with its id) is "<name> (mine)" in "<id>-mine"."""
    name = role.get("name") if isinstance(role.get("name"), str) and role["name"].strip() else rid
    if rid in BUILTIN_ROLE_IDS or name.strip().casefold() in BUILTIN_ROLE_IDS:
        return f"{name.strip()} (mine)", f"{rid[:58]}-mine"
    return name, rid


def old_role_words(role: dict, folder: Path) -> str:
    """An old-store role's words: its prompt file's (``<folder>/prompts/``, a bare name
    only) when it has one there, else its inline words."""
    text = role.get("system_instruction") if isinstance(role.get("system_instruction"), str) else ""
    pf = role.get("prompt_file")
    if (isinstance(pf, str) and pf and os.path.basename(pf) == pf and pf not in (".", "..")
            and (folder / "prompts" / pf).is_file()):
        text = (folder / "prompts" / pf).read_bytes().decode("utf-8", errors="replace")
    return text


def old_role_md(role: dict, name: str, folder: Path, *, bare: bool = False) -> str:
    """An old-store role as its file (the move's and "Move into your roles folder"'s one
    rendering): name, description, then -- fix2 -- its icon and colour (when on the list)
    and ``enabled: false`` when it was switched off; its words are its prompt file's
    (``<folder>/prompts/``) when it has one there, else its inline words. *bare*: as the
    move wrote it before fix2 (no look or Off line), so such a file is still known."""
    text = old_role_words(role, folder)
    meta = {"name": name, "description": role.get("description") if isinstance(role.get("description"), str) else ""}
    if not bare:
        meta.update({key: look_value(key, role.get(key)) for key in LOOKS})
        meta["enabled"] = "false" if role.get("enabled") is False else ""
    return render_md(meta, text)


def duplicate_entry(relay_dir: Any, kind: Any, eid: Any, project_root: Any = None,
                    looks: dict | None = None) -> dict:
    """Duplicate to edit: "<Name> (my copy)", then "(my copy 2)" ... as the person's own.
    fix2: *looks* -- the icon and colour the list shows (a role the move wrote before its
    look lines) -- fill a line the file does not have."""
    source = get_entry(relay_dir, kind, eid, project_root)
    source.update({key: source.get(key) or (looks or {}).get(key, "") for key in LOOKS if kind == "roles"})
    names, ids = _taken(relay_dir, kind)
    n = 1
    while True:
        name = numbered(source["name"], n, word="my copy")
        new_id = slug_for(name)
        if name.casefold() not in names and new_id not in ids and new_id not in BUILTIN_ROLE_IDS:
            break
        n += 1
    looks = {key: source[key] for key in LOOKS if source.get(key)}   # fix1: the copy looks the same
    return save_entry(relay_dir, kind, {"name": name, "description": source["description"],
                                        "text": source["text"], **looks}, eid=new_id)


def rename_entry(relay_dir: Any, kind: Any, eid: Any, name: Any) -> dict:
    """persona d1: a new display name for the person's own file. The file and its id stay
    (every pick of it keeps working) and so do its words and lines, byte for byte; the
    name rule is the personas' (``check_name``); a name another file has is refused with a
    free one offered, never overwritten; a torn, locked or missing file is refused by
    ``_save_lines``."""
    kind = _kind(kind)
    name = check_name(name)
    if not _user_path(relay_dir, kind, eid).is_file():
        raise PersonaRefused(NO_SUCH_ENTRY)
    others = [e for e in list_entries(relay_dir, kind) if e["id"] != eid]
    names = {e["name"].casefold() for e in others}
    if name.casefold() in names:
        n = 2
        while numbered(name, n).casefold() in names:
            n += 1
        raise PersonaRefused(f"That name is taken -- try {numbered(name, n)}.")
    return _save_lines(relay_dir, kind, eid, {"name": name})


def delete_entry(relay_dir: Any, kind: Any, eid: Any, *, place: str = "user",
                 project_root: Any = None) -> dict:
    """Move the person's own file (persona c2a: or, with *place* ``"project"``, the
    project's) to ``<home>/.trash/<kind>/``; returns the Undo token."""
    if place not in ("user", "project"):
        raise PersonaRefused(PLACE_UNKNOWN)
    path = _place_path(relay_dir, kind, eid, place, project_root)
    if not path.is_file():
        raise PersonaRefused(NO_SUCH_ENTRY)
    if _kind(kind) == PERSONALITIES:   # b2 cont2: the old panel's rule -- locked, so no delete
        meta = parse_md(_read(path) or "")[0]
        if meta.get("locked") == "true":
            raise PersonaRefused(_mstore.personality_locked(meta.get("name") or eid))
    trash = _places.home(relay_dir) / TRASH / _kind(kind)
    bin_name = f"{_stamp()}-{eid}.md"
    try:
        trash.mkdir(parents=True, exist_ok=True)
        _mstore.replace_with_retry(path, trash / bin_name)
    except OSError:
        raise PersonaRefused(WRITE_FAILED) from None
    return {"kind": "delete_entry", "of": kind, "trash": bin_name}


def undo_delete_entry(relay_dir: Any, kind: Any, bin_name: Any) -> dict:
    if not isinstance(bin_name, str) or not _TRASH_NAME.fullmatch(bin_name):
        raise PersonaRefused(UNDO_GONE)
    held = _places.home(relay_dir) / TRASH / _kind(kind) / bin_name
    if not held.is_file():
        raise PersonaRefused(UNDO_GONE)
    eid = bin_name.split("-", 1)[1][:-3]
    target = _user_path(relay_dir, kind, eid)
    if target.exists():
        raise PersonaRefused("A file with that name exists again; rename it first.")
    try:
        _mstore.replace_with_retry(held, target)
    except OSError:
        raise PersonaRefused(WRITE_FAILED) from None
    return get_entry(relay_dir, kind, eid)


# ---------------------------------------------------------------------------
# "These read like personalities -- move them?" (b2 draws the screen)
# ---------------------------------------------------------------------------

def move_candidates(relay_dir: Any) -> list[dict]:
    """The person's own roles, each offered as a personality, all ticked."""
    return [dict(e, ticked=True) for e in list_entries(relay_dir, "roles") if e["source"] == "user"]


def move_roles_to_personalities(relay_dir: Any, ids: Any) -> dict:
    """Move the named roles to personality files (a free id when one is taken); returns
    what moved and the Undo token. A name that is not one of the person's roles is
    named in ``skipped``, never guessed."""
    if not isinstance(ids, list):
        raise PersonaRefused("Send the roles to move as a list.")
    home = _places.ensure_home(relay_dir)
    moved, skipped = [], []
    for rid in ids:
        src = home / ROLES / f"{rid}.md" if valid_id(rid) else None
        if src is None or not src.is_file() or rid in BUILTIN_ROLE_IDS:
            skipped.append(rid if isinstance(rid, str) else "")
            continue
        dst_id, n = rid, 1
        while (home / PERSONALITIES / f"{dst_id}.md").exists():
            n += 1
            dst_id = f"{rid}-{n}"[:64]
        try:
            _mstore.replace_with_retry(src, home / PERSONALITIES / f"{dst_id}.md")
        except OSError:
            skipped.append(rid)
            continue
        moved.append({"from": rid, "to": dst_id})
    _note_roles_moved(relay_dir, moved)
    return {"moved": moved, "skipped": skipped,
            "undo": {"kind": "move_roles", "moved": moved}}


# The roles moved to personalities are noted in the relay folder, so the Undo of the
# move of today's files (migrate.undo) undoes a roles-to-personalities move made after
# it as well (fix1 F8).

def _roles_moved_path(relay_dir: Any) -> Path:
    return Path(relay_dir) / _places.SETTINGS_DIR / ROLES_MOVED_FILE


def roles_moved(relay_dir: Any) -> list[dict]:
    """Every roles-to-personalities move not undone yet. Never raises."""
    try:
        data = json.loads(_roles_moved_path(relay_dir).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [e for e in data if isinstance(e, dict) and valid_id(e.get("from"))
            and valid_id(e.get("to"))] if isinstance(data, list) else []


def _change_roles_moved(relay_dir: Any, change) -> None:
    path = _roles_moved_path(relay_dir)
    try:
        with _mstore.lock_for(path):
            _mstore.atomic_write_text(path, json.dumps(change(roles_moved(relay_dir))) + "\n")
    except OSError:
        _log.warning("persona: could not note the roles moved to personalities", exc_info=True)


def _note_roles_moved(relay_dir: Any, moved: list[dict]) -> None:
    if moved:
        _change_roles_moved(relay_dir, lambda old: old + [dict(m) for m in moved])


def forget_roles_moved(relay_dir: Any, entries: list[dict]) -> None:
    if entries:
        gone = [(e["from"], e["to"]) for e in entries]
        _change_roles_moved(relay_dir, lambda old: [e for e in old if (e["from"], e["to"]) not in gone])


def undo_move_roles(relay_dir: Any, moved: Any) -> dict:
    home = _places.home(relay_dir)
    back = []
    for item in moved if isinstance(moved, list) else []:
        if not isinstance(item, dict) or not valid_id(item.get("from")) or not valid_id(item.get("to")):
            continue
        src = home / PERSONALITIES / f"{item['to']}.md"
        dst = home / ROLES / f"{item['from']}.md"
        if src.is_file() and not dst.exists():
            _mstore.replace_with_retry(src, dst)
            back.append(item["from"])
    if not back:
        raise PersonaRefused(UNDO_GONE)
    forget_roles_moved(relay_dir, [i for i in moved if isinstance(i, dict) and i.get("from") in back])
    return {"back": back}
