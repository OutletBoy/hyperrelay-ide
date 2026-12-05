"""
persona part b2 cont -- "Keep this persona with <project>"
==========================================================
A persona lives in the person's own folder (``~/HyperRelay/personas/<id>/``) by
default: its soul, dreams and diary are personal. Kept with a project, on purpose, it
moves into ``<project>/.hyperrelay-shared/personas/<id>/``, so its files -- the diary
too -- go with the project's git. The store finds it there from any project
(places' ``kept`` record); Undo (``unkeep``) moves it back.

* Keep copies the folder into a hidden folder beside its place first and renames it
  into place only when the whole copy is made, so a copy stopped part way leaves
  nothing half-written in the project and the home's folder as it was. The home's
  folder then goes to ``personas/.trash/`` (never erased), so it can come back.
* A project that already has a persona folder of that id keeps it: the project's one
  is used ("This project"), nothing is copied over it, the home's stays untouched;
  Undo only stops using it.
* Refused, nothing changed: no project open; a FILE named ``.hyperrelay-shared`` (or
  ``personas``) where the folder belongs; a persona already kept; a part shared with
  another persona, either way (a share would point across two folders); a torn
  ``persona.json``.

The ``.hyperrelay`` marker FILE beside it (server/workspace.py) is never read or
written here.
"""

from __future__ import annotations

import logging
import os
import shutil
from pathlib import Path
from typing import Any

from server.engine_rebuild.persona import places as _places
from server.engine_rebuild.persona import store as _store
from server.engine_rebuild.persona.places import PERSONAS, PROJECT_LAYER, TRASH, PersonaRefused
from server.engine_rebuild.makeup import store as _mstore

_log = logging.getLogger(__name__)

NO_PROJECT = "Open a project first: a persona is kept with the project that is open."
PROJECT_GONE = "That project's folder cannot be found, so nothing was moved."
NOT_KEPT = "That persona is not kept with a project."
COPY_FAILED = ("{name} could not be copied into {project}, so nothing was moved. Its files in your "
               "HyperRelay folder are as they were.")
BACK_FAILED = ("{name} could not be copied back to your HyperRelay folder, so it stays in {project}. "
               "Nothing was lost.")


def _project_name(project: str) -> str:
    return os.path.basename(os.path.normpath(project)) or project


def blocked_words(project: str, what: str) -> str:
    return (f"{_project_name(project)} has a file named {what} where the folder belongs, so nothing "
            "was moved. Rename or remove that file, then try again.")


def already_words(name: str, project: str) -> str:
    return f"{name} is already kept with {_project_name(project)}. Nothing was copied again."


def kept_elsewhere_words(name: str, project: str) -> str:
    return (f"{name} is kept with {_project_name(project)}. Move it back to your HyperRelay folder "
            "first, then keep it with this project.")


def shares_words(name: str, part: str, other: str) -> str:
    are, it = ("are", "them") if part == "dreams" else ("is", "it")
    return (f"{name}'s {part} {are} shared with {other}. Make {it} its own first, so all of {name} goes "
            "with the project.")


def shared_by_words(other: str, part: str, name: str) -> str:
    return (f"{other} shares {name}'s {part}. Make {other}'s {part} its own first, then keep {name} "
            "with the project.")


def kept_words(name: str, project: str, git: bool) -> str:
    where = _project_name(project)
    if git:
        return (f"{name} now lives in {where}. Its diary goes with {where}'s git: anyone who gets "
                "the project can read it.")
    return (f"{name} now lives in {where}. {where} has no git, so its diary is not versioned: it is "
            "only in that folder.")


def taken_words(name: str, project: str) -> str:
    where = _project_name(project)
    return (f"{where} already has its own {name}, so that one is used now, marked This project. "
            "Yours stays in your HyperRelay folder, untouched.")


def has_git(project: str) -> bool:
    return os.path.lexists(os.path.join(project, ".git"))


def _project(project_root: Any) -> str:
    if not isinstance(project_root, str) or not project_root.strip():
        raise PersonaRefused(NO_PROJECT)
    if not os.path.isdir(project_root):
        raise PersonaRefused(PROJECT_GONE)
    return project_root


def _name_of(relay_dir: Any, pid: str) -> str:
    """A persona's display name: its own when it is there, else the trash's, else its id."""
    if not _store.valid_id(pid):
        return "another persona"
    home = _store._home(relay_dir)
    folder = home / PERSONAS / pid
    return _store._read_doc(folder)[0]["name"] if folder.is_dir() else _store.gone_name(home, pid)


def _check_shares(relay_dir: Any, pid: str, name: str, doc: dict) -> None:
    for part in ("soul", "dreams", "diary"):
        rec = doc["parts"].get(part, {})
        if rec.get("source") == "shared":
            raise PersonaRefused(shares_words(name, part, _name_of(relay_dir, rec.get("with") or "")))
    for other in _store._folders(_store._home(relay_dir)):
        if other.name == pid:
            continue
        odoc = _store._read_doc(other)[0]
        for part in ("soul", "dreams", "diary"):
            rec = odoc["parts"].get(part, {})
            if rec.get("source") == "shared" and rec.get("with") == pid:
                raise PersonaRefused(shared_by_words(odoc["name"], part, name))


def _place(project: str) -> Path:
    """``<project>/.hyperrelay-shared/personas``, made; refused when a file is in the way."""
    layer = Path(project) / PROJECT_LAYER
    for path, what in ((layer, PROJECT_LAYER), (layer / PERSONAS, f"{PROJECT_LAYER}/{PERSONAS}")):
        if os.path.lexists(path) and not path.is_dir():
            raise PersonaRefused(blocked_words(project, what))
    if not _places.is_inside(project, layer):   # a link leading out of the project
        if os.path.lexists(layer):
            raise PersonaRefused(blocked_words(project, PROJECT_LAYER))
    return layer / PERSONAS


def _copy_in(src: Path, dst: Path, words: str) -> None:
    """Copy *src* to *dst* through a hidden folder beside it, renamed only when whole."""
    tmp = dst.parent / f".keep-{_store._stamp()}-{dst.name}"
    try:
        shutil.copytree(src, tmp)
        _mstore.replace_with_retry(tmp, dst)
    except OSError:
        shutil.rmtree(tmp, ignore_errors=True)
        _log.warning("persona: could not copy %s to %s", src, dst, exc_info=True)
        raise PersonaRefused(words) from None


def _set_kept(relay_dir: Any, pid: str, rec: dict | None) -> None:
    def change(data: dict) -> None:
        kept = data.setdefault("kept", {})
        if rec is None:
            kept.pop(pid, None)
        else:
            kept[pid] = rec
    _places.update_settings(relay_dir, change)


def keep(relay_dir: Any, pid: Any, project_root: Any) -> dict:
    """Keep persona *pid* with the open project. Answers ``{persona, words, git, taken}``."""
    project = _project(project_root)
    folder = _store._existing(relay_dir, pid)
    doc, state = _store._read_doc(folder)
    name = doc["name"]
    if state in ("torn", "huge"):
        raise PersonaRefused((_store.torn_words if state == "torn" else _store.huge_words)(name))
    held = _places.kept_record(relay_dir, pid)
    if held is not None:
        same = os.path.normcase(os.path.realpath(held["project"])) == os.path.normcase(os.path.realpath(project))
        raise PersonaRefused(already_words(name, project) if same else kept_elsewhere_words(name, held["project"]))
    _check_shares(relay_dir, pid, name, doc)
    place = _place(project)
    target = place / pid
    if os.path.lexists(target):
        if not target.is_dir() or not _places.is_inside(project, target):
            raise PersonaRefused(blocked_words(project, f"{PROJECT_LAYER}/{PERSONAS}/{pid}"))
        _set_kept(relay_dir, pid, {"project": project, "moved": False})   # the project's own wins
        return {"persona": _store.get_persona(relay_dir, pid), "words": taken_words(name, project),
                "git": has_git(project), "taken": True}
    made = [p for p in (place.parent, place) if not p.exists()]
    try:
        place.mkdir(parents=True, exist_ok=True)
    except OSError:
        raise PersonaRefused(COPY_FAILED.format(name=name, project=_project_name(project))) from None
    try:
        _copy_in(folder, target, COPY_FAILED.format(name=name, project=_project_name(project)))
        _set_kept(relay_dir, pid, {"project": project, "moved": True})
    except PersonaRefused:
        if target.is_dir() and _places.kept_record(relay_dir, pid) is None:
            shutil.rmtree(target, ignore_errors=True)
        for p in reversed(made):   # folders this call made, left empty
            try:
                p.rmdir()
            except OSError:
                pass
        raise
    _to_trash(folder, pid)
    return {"persona": _store.get_persona(relay_dir, pid), "words": kept_words(name, project, has_git(project)),
            "git": has_git(project), "taken": False}


def _to_trash(folder: Path, pid: str) -> None:
    """The home's folder, now in the project, goes to the trash (kept, never erased)."""
    trash = folder.parent / TRASH
    try:
        trash.mkdir(exist_ok=True)
        _mstore.replace_with_retry(folder, trash / f"{_store._stamp()}-{pid}")
    except OSError:   # shadowed by the kept one; nothing is lost
        _log.warning("persona: could not move %s to the trash after keeping it", folder, exc_info=True)


def unkeep(relay_dir: Any, pid: Any) -> dict:
    """Undo Keep: move the persona back to the home (or, when the project's own one was
    used, stop using it). Answers ``{persona, words}``."""
    held = _places.kept_record(relay_dir, pid)
    if held is None:
        raise PersonaRefused(NOT_KEPT)
    project = held["project"]
    src = _places.kept_folder(project, pid)
    if not held["moved"]:
        _set_kept(relay_dir, pid, None)
        name = _store._read_doc(_store._existing(relay_dir, pid))[0]["name"]
        return {"persona": _store.get_persona(relay_dir, pid),
                "words": f"{name} is the one in your HyperRelay folder again. {_project_name(project)}'s own "
                         f"{name} was not touched."}
    if not src.is_dir():
        raise PersonaRefused(PROJECT_GONE)
    name = _store._read_doc(src)[0]["name"]
    home = _places.ensure_home(relay_dir)
    target = home / PERSONAS / pid
    if os.path.lexists(target):
        _to_trash(target, pid)   # cannot normally happen: the id is held while kept
    _copy_in(src, target, BACK_FAILED.format(name=name, project=_project_name(project)))
    _set_kept(relay_dir, pid, None)
    words = f"{name} is back in your HyperRelay folder."
    try:
        shutil.rmtree(src)
    except OSError:
        _log.warning("persona: could not remove %s after moving it back", src, exc_info=True)
        words += f" Some of its files are still in {_project_name(project)}; delete them there."
    return {"persona": _store.get_persona(relay_dir, pid), "words": words}
