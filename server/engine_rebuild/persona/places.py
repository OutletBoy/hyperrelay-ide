"""
persona part b1 -- where every persona file lives (places)
==========================================================
* The persona home: the person's own folder, default ``~/HyperRelay/``, changeable
  (the ``home`` setting). Under it ``personas/<name>/`` (one persona each),
  ``personalities/<name>.md`` (the shared library), ``roles/<name>.md`` (the
  person's own roles) and ``prompts/``. Made on first use, never by a read.
* The home is refused inside the IDE's install folder or the relay folder, by path
  or by link (server.pathguard.may_be_within, the deny-side check the diary's folder
  check uses), so updating or reinstalling the IDE never touches the person's files.
* The settings live in the relay folder, ``<relay_dir>/persona/settings.json``:
  ``{"home": "<folder or empty for the default>", "profiles": {<profile key>: <persona
  id>}}`` -- which persona each profile (model) uses. Read on every call, never
  cached; saved through makeup/store.py's one library writer (its lock, its atomic
  write, a torn file moved aside, never wiped). b2 cont adds ``"kept": {<persona id>:
  {"project", "moved"}}`` -- a persona kept with a project (keep.py), present only once
  one is.
* The project's own folder is ``<project>/.hyperrelay-shared/`` (roles/,
  personalities/, personas/), for sharing through git. Not ``.hyperrelay``: that name
  is the workspace's marker FILE (server/workspace.py get_project_id writes it in
  every project it opens and adds it to the project's .gitignore), so a folder of that
  name could never be made beside it nor shared. A ``.hyperrelay/`` FOLDER someone
  made anyway is still read (LEGACY_PROJECT_LAYER, below the new one), never moved.

Refusals are ``PersonaRefused`` (a ``MakeupRefused``) carrying one plain sentence.
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any

from server.engine_rebuild.makeup import store as _mstore
from server.engine_rebuild.makeup.diary import install_root
from server.engine_rebuild.makeup.store import NO_RELAY_REFUSAL, MakeupRefused, valid_id
from server.pathguard import is_within, may_be_within

_log = logging.getLogger(__name__)

HOME_FOLDER_NAME = "HyperRelay"
PERSONAS = "personas"
PERSONALITIES = "personalities"
ROLES = "roles"
PROMPTS = "prompts"
TRASH = ".trash"
PROJECT_LAYER = ".hyperrelay-shared"
LEGACY_PROJECT_LAYER = ".hyperrelay"   # the workspace marker's name; read only when a folder
SETTINGS_DIR = "persona"
SETTINGS_FILE = "settings.json"
MAX_SETTINGS_BYTES = 256 * 1024
# Far above any real folder path (Windows long paths stop at 32,767): a guard on the
# size of the stored setting, never a rule a real folder meets.
MAX_PATH_CHARS = 4_096
BUILTIN_ROLES_DIR = Path(__file__).resolve().parent / "builtin_roles"

# The sentences, one place.
HOME_IN_IDE = "Your personas can't live inside the IDE's own folder."
HOME_NOT_FOLDER = "That is a file, not a folder; pick a folder for your personas."
HOME_NOT_TEXT = "The folder for your personas must be given as text."
HOME_EMPTY = "Pick a folder for your personas first."
HOME_TOO_LONG = "That folder path is too long; pick a shorter one."
HOME_RELATIVE = ("The folder for your personas must be a full path that starts at a drive or "
                 "the top folder.")
HOME_UNCHECKABLE = "That folder could not be checked; pick another one."
HOME_UNMAKEABLE = "HyperRelay could not make that folder, so nothing was changed. Pick another one."
SETTINGS_UNREADABLE = "The persona settings could not be read just now. Nothing was changed; try again."
SETTINGS_STUCK = "The persona settings file is damaged and could not be moved aside. Nothing was changed."
SETTINGS_FAILED = ("The persona settings could not be saved because the disk refused the write. "
                   "Nothing was changed.")


class PersonaRefused(MakeupRefused):
    """A persona read or write refused; ``str()`` is one plain sentence."""


# ---------------------------------------------------------------------------
# The settings (home + which persona each profile uses)
# ---------------------------------------------------------------------------

def _settings_path(relay_dir: Any) -> Path | None:
    if not isinstance(relay_dir, str) or not relay_dir:
        return None
    return Path(relay_dir) / SETTINGS_DIR / SETTINGS_FILE


def _blank() -> dict:
    return {"home": "", "profiles": {}}


def _parse(raw: bytes | None) -> tuple[dict, str]:
    """(settings, state): state 'missing', 'ok' or 'corrupt'. Bad fields read as blank."""
    if raw is None:
        return _blank(), "missing"
    if len(raw) > MAX_SETTINGS_BYTES:
        return _blank(), "corrupt"
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return _blank(), "corrupt"
    if not isinstance(data, dict):
        return _blank(), "corrupt"
    home = data.get("home")
    profiles = data.get("profiles")
    clean = {k: v for k, v in profiles.items()
             if isinstance(k, str) and valid_id(v)} if isinstance(profiles, dict) else {}
    out = {"home": home if isinstance(home, str) and len(home) <= MAX_PATH_CHARS else "",
           "profiles": clean}
    kept = _clean_kept(data.get("kept"))
    if kept:
        out["kept"] = kept
    seen = data.get("move_notice_seen")
    if isinstance(seen, str) and 0 < len(seen) <= 64:
        out["move_notice_seen"] = seen
    return out, "ok"


def move_notice_seen(relay_dir: Any) -> str:
    """fix1 F7: the time of the move whose one-time notice was dismissed or undone, kept
    with the person's settings so every device knows ("" when none)."""
    return read_settings(relay_dir).get("move_notice_seen", "")


def see_move_notice(relay_dir: Any, at: Any) -> str:
    """Remember that the notice of the move made at *at* was seen."""
    if not isinstance(at, str) or not 0 < len(at) <= 64:
        raise PersonaRefused("Send the time of the move the notice was about.")

    def change(data: dict) -> None:
        data["move_notice_seen"] = at
    update_settings(relay_dir, change)
    return at


def _clean_kept(raw: Any) -> dict:
    """``{persona id: {"project": full path, "moved": bool}}``; anything else is dropped."""
    if not isinstance(raw, dict):
        return {}
    out = {}
    for pid, rec in raw.items():
        if not (valid_id(pid) and isinstance(rec, dict)):
            continue
        project = rec.get("project")
        if (isinstance(project, str) and project and len(project) <= MAX_PATH_CHARS
                and "\0" not in project and os.path.isabs(project)):
            out[pid] = {"project": project, "moved": rec.get("moved") is True}
    return out


def kept_record(relay_dir: Any, pid: Any) -> dict | None:
    """``{"project", "moved"}`` when persona *pid* is kept with a project, else None."""
    return read_settings(relay_dir).get("kept", {}).get(pid) if valid_id(pid) else None


def kept_folder(project_root: str, pid: str) -> Path:
    """Where a persona kept with *project_root* lives: ``.hyperrelay-shared/personas/<id>``."""
    return Path(project_root) / PROJECT_LAYER / PERSONAS / pid


def read_settings(relay_dir: Any) -> dict:
    """``{"home", "profiles"}``; blank when the file is missing, unreadable or torn.
    Never raises, never cached (a change in another window is read on the next call)."""
    path = _settings_path(relay_dir)
    if path is None:
        return _blank()
    try:
        raw = path.read_bytes()
    except OSError:
        return _blank()
    return _parse(raw)[0]


def update_settings(relay_dir: Any, change) -> Any:
    """Apply *change* (a function of the settings dict) and save, under the file's lock,
    through makeup/store.py's library writer. Returns *change*'s result."""
    path = _settings_path(relay_dir)
    if path is None:
        raise PersonaRefused(NO_RELAY_REFUSAL)
    try:
        result, _replaced, _written = _mstore.mutate_library(
            path, _parse, change,
            lambda data: json.dumps({"version": 1, **data}, indent=2, ensure_ascii=False) + "\n",
            unreadable=SETTINGS_UNREADABLE, stuck=SETTINGS_STUCK, failed=SETTINGS_FAILED)
    except MakeupRefused as refused:
        raise PersonaRefused(str(refused)) from None
    return result


# ---------------------------------------------------------------------------
# The home
# ---------------------------------------------------------------------------

# A test run (or any run that must not touch the person's own folder) names its own
# default home here; the IDE never sets it. tests/conftest.py sets it for every test
# process and every server a test starts (the env is inherited), after test servers
# moved sample roles into the person's real ~/HyperRelay on 2026-12-03.
HOME_ENV = "HYPERRELAY_PERSONA_HOME"


def default_home() -> Path:
    """``~/HyperRelay`` -- the person's own folder, outside every project. A full path in
    ``HYPERRELAY_PERSONA_HOME`` stands in for it (a portable install; every test process
    and test server, so a test never writes into the person's own home)."""
    chosen = os.environ.get(HOME_ENV, "").strip()
    if chosen and os.path.isabs(chosen):
        return Path(chosen)
    return Path.home() / HOME_FOLDER_NAME


def home(relay_dir: Any) -> Path:
    """The persona home as set (the default when none is). Never made here."""
    chosen = read_settings(relay_dir)["home"]
    return Path(chosen) if chosen else default_home()


def in_ide_walls(path: Any, relay_dir: Any) -> bool:
    """The DENY side: True unless *path* is surely outside both the IDE's install folder
    and the relay folder, judged by path and by file identity (a link, a junction, a
    ``..`` step, a case change, the ``\\\\?\\`` prefix, a loopback share cannot slip it
    out). A path that cannot be judged is inside."""
    try:
        if may_be_within(install_root(), path):
            return True
        return isinstance(relay_dir, str) and bool(relay_dir) and may_be_within(relay_dir, path)
    except Exception:   # never "outside" from an error
        return True


def check_home(folder: Any, relay_dir: Any) -> str | None:
    """None when *folder* may be the persona home, else one plain sentence. A folder not
    made yet is fine (made on first use); one that is a file is not."""
    if not isinstance(folder, (str, os.PathLike)):
        return HOME_NOT_TEXT
    folder = os.fspath(folder)
    if not folder.strip():
        return HOME_EMPTY
    if len(folder) > MAX_PATH_CHARS:
        return HOME_TOO_LONG
    if "\0" in folder:
        return HOME_UNCHECKABLE
    try:
        if not Path(folder).is_absolute():
            return HOME_RELATIVE
        if os.path.lexists(folder) and not os.path.isdir(folder):
            return HOME_NOT_FOLDER
    except (OSError, ValueError):
        return HOME_UNCHECKABLE
    if in_ide_walls(folder, relay_dir):
        return HOME_IN_IDE
    return None


def ensure_home(relay_dir: Any) -> Path:
    """The persona home, made (with its four folders) when missing. Checked before
    anything is made and again after, so a link planted on the way is caught.
    Raises ``PersonaRefused``."""
    where = home(relay_dir)
    problem = check_home(str(where), relay_dir)
    if problem:
        raise PersonaRefused(problem)
    try:
        where.mkdir(parents=True, exist_ok=True)
        for sub in (PERSONAS, PERSONALITIES, ROLES, PROMPTS):
            (where / sub).mkdir(exist_ok=True)
    except OSError:
        _log.warning("persona: could not make the home %s", where, exc_info=True)
        raise PersonaRefused(HOME_UNMAKEABLE) from None
    problem = check_home(str(where), relay_dir)
    if problem:
        raise PersonaRefused(problem)
    return where


def set_home(relay_dir: Any, folder: Any) -> str:
    """Save *folder* as the persona home (made when missing); returns it. The files in
    the old home stay where they are (nothing is moved or lost)."""
    problem = check_home(folder, relay_dir)
    if problem:
        raise PersonaRefused(problem)
    folder = os.fspath(folder)
    try:
        os.makedirs(folder, exist_ok=True)
    except OSError:
        raise PersonaRefused(HOME_UNMAKEABLE) from None
    problem = check_home(folder, relay_dir)   # after it exists: identity, links
    if problem:
        raise PersonaRefused(problem)

    def change(data: dict) -> None:
        data["home"] = folder

    update_settings(relay_dir, change)
    return folder


def folder_paths(relay_dir: Any, project_root: Any = None) -> dict:
    """Every folder's path, for the settings page (each with Open, Show, Copy path)."""
    where = home(relay_dir)
    project = project_layer(project_root)
    return {
        "home": str(where),
        "home_problem": check_home(str(where), relay_dir) or "",
        "home_exists": where.is_dir(),
        "personas": str(where / PERSONAS),
        "personalities": str(where / PERSONALITIES),
        "roles": str(where / ROLES),
        "prompts": str(where / PROMPTS),
        "builtin_roles": str(BUILTIN_ROLES_DIR),
        "project": str(project) if project is not None else "",
        # b2 cont: what "Keep this persona with <project>" needs to say before it acts
        "project_name": os.path.basename(os.path.normpath(project_root)) if project is not None else "",
        "project_exists": bool(project is not None and project.is_dir()),
        "project_blocked": bool(project is not None and os.path.lexists(project) and not project.is_dir()),
        "project_git": bool(project is not None and os.path.lexists(os.path.join(project_root, ".git"))),
        "legacy_project": str(legacy_project_layer(project_root) or ""),
        # every kept persona's folder, from any project: the editor owns its files too
        "kept_folders": [str(kept_folder(rec["project"], pid))
                         for pid, rec in sorted(read_settings(relay_dir).get("kept", {}).items())],
    }


def project_layer(project_root: Any) -> Path | None:
    """``<project>/.hyperrelay-shared`` (optional, for sharing roles, personalities and
    kept personas through git), or None without a project."""
    if not isinstance(project_root, str) or not project_root:
        return None
    return Path(project_root) / PROJECT_LAYER


def legacy_project_layer(project_root: Any) -> Path | None:
    """``<project>/.hyperrelay`` when it is a FOLDER (made before b2 cont), else None: the
    workspace marker file of that name is never read as a layer."""
    if not isinstance(project_root, str) or not project_root:
        return None
    old = Path(project_root) / LEGACY_PROJECT_LAYER
    return old if old.is_dir() else None


# ---------------------------------------------------------------------------
# Which persona each profile uses
# ---------------------------------------------------------------------------

def profile_key(agent_id: Any) -> str | None:
    """The key a profile is stored under (makeup's folder name for it)."""
    return _mstore.doc_folder_name(agent_id)


class ChatOwner(str):
    """persona c2a: a profile id that also carries the persona THIS chat picked (the
    chat's or the seat's pick, makeup/resolve.py ``makeup_owner``). It is the profile id
    everywhere a string is (the old soul folder, the diary's writer, the Undo stamps);
    only ``bound_persona`` reads the pick, so the prompt's soul, dreams and diary and the
    AI's writes to them all follow this chat's persona -- one value from the request
    parser, never a per-thread setting a tool's thread could miss."""

    chat_persona: str

    def __new__(cls, agent_id: str, persona_id: str = ""):
        made = super().__new__(cls, agent_id)
        made.chat_persona = persona_id
        return made

    def __getnewargs__(self):   # a copy or a pickle keeps the pick
        return (str(self), self.chat_persona)


def bound_persona(relay_dir: Any, agent_id: Any) -> str | None:
    """The persona id the profile uses (in a chat that picked one, that chat's), or None."""
    picked = getattr(agent_id, "chat_persona", None)
    if valid_id(picked):
        return picked
    key = profile_key(agent_id)
    if key is None:
        return None
    return read_settings(relay_dir)["profiles"].get(key)


def bind(relay_dir: Any, agent_id: Any, persona_id: Any) -> None:
    """Set (or, with None, clear) the persona a profile uses."""
    key = profile_key(agent_id)
    if key is None:
        raise PersonaRefused(_mstore.NO_PROFILE_REFUSAL)
    if persona_id is not None and not valid_id(persona_id):
        raise PersonaRefused("There is no persona with that id.")

    def change(data: dict) -> None:
        if persona_id is None:
            data["profiles"].pop(key, None)
        else:
            data["profiles"][key] = persona_id

    update_settings(relay_dir, change)


def is_inside(parent: Any, path: Any) -> bool:
    """The ALLOW side: True only when *path*, links resolved, is surely *parent* or under it."""
    return is_within(str(parent), str(path))


# ---------------------------------------------------------------------------
# The folder picker and Show in folder
# ---------------------------------------------------------------------------

PICKER_CAP = 500
NOT_FULL_PATH = "Give a full path that starts at a drive or the top folder."
PICKER_START_GONE = "That folder is no longer there; pick another place to start."
PICKER_NOT_FOLDER = "That is a file, not a folder."
PICKER_OUTSIDE = "That folder is outside the one you started from."
PICKER_IN_IDE = "That folder belongs to HyperRelay itself; pick another one."
PICKER_UNREADABLE = "That folder could not be opened; pick another one."
REVEAL_OUTSIDE = "Only files in your personas, roles and personalities folders can be shown here."
REVEAL_GONE = "That file is no longer there."


def _absolute(path: Any, refusal: str) -> str:
    if not isinstance(path, str) or not path.strip() or len(path) > MAX_PATH_CHARS or "\0" in path:
        raise PersonaRefused(refusal)
    try:
        if not Path(path).is_absolute():
            raise PersonaRefused(NOT_FULL_PATH)
    except (OSError, ValueError):
        raise PersonaRefused(refusal) from None
    return path


def list_folders(start: Any, path: Any, relay_dir: Any) -> dict:
    """The folders inside *path*, which must be the person's *start* folder or under it
    (links resolved: a link out of it is neither listed nor opened), never the IDE's or
    the relay folder. The first 500 by name and the total."""
    start = _absolute(start, PICKER_START_GONE)
    path = start if path in (None, "") else _absolute(path, PICKER_OUTSIDE)
    if not os.path.isdir(start):
        raise PersonaRefused(PICKER_NOT_FOLDER if os.path.lexists(start) else PICKER_START_GONE)
    if not is_within(start, path):
        raise PersonaRefused(PICKER_OUTSIDE)
    if in_ide_walls(start, relay_dir) or in_ide_walls(path, relay_dir):
        raise PersonaRefused(PICKER_IN_IDE)
    if not os.path.isdir(path):
        raise PersonaRefused(PICKER_NOT_FOLDER if os.path.lexists(path) else PICKER_START_GONE)
    try:
        with os.scandir(path) as listing:
            names = sorted((e.name for e in listing if _is_dir(e)), key=lambda n: (n.casefold(), n))
    except OSError:
        raise PersonaRefused(PICKER_UNREADABLE) from None
    shown = []
    for name in names[:PICKER_CAP]:
        child = os.path.join(path, name)
        if is_within(start, child) and not in_ide_walls(child, relay_dir):
            shown.append({"name": name, "path": child})
    real = os.path.normcase(os.path.realpath(path))
    at_start = real == os.path.normcase(os.path.realpath(start))
    return {"start": start, "path": path, "parent": "" if at_start else os.path.dirname(path),
            "folders": shown, "total": len(names), "more": len(names) > PICKER_CAP}


def _is_dir(entry: os.DirEntry) -> bool:
    try:
        return entry.is_dir()
    except OSError:
        return False


def reveal_target(path: Any, relay_dir: Any, project_root: Any = None) -> str:
    """*path* when it belongs to the persona places (the home, the built-in roles, the
    project's ``.hyperrelay-shared`` and a legacy ``.hyperrelay`` folder, every kept
    persona's folder), links resolved; refused otherwise. Never opens anything."""
    path = _absolute(path, REVEAL_OUTSIDE)
    roots = [str(BUILTIN_ROLES_DIR)]
    where = home(relay_dir)
    if check_home(str(where), relay_dir) is None:
        roots.append(str(where))
    for project in (project_layer(project_root), legacy_project_layer(project_root)):
        if project is not None and is_within(project_root, project):
            roots.append(str(project))
    # a persona kept with a project is reached from any project (its own folder only)
    for pid, rec in read_settings(relay_dir).get("kept", {}).items():
        folder = kept_folder(rec["project"], pid)
        if is_within(rec["project"], folder):
            roots.append(str(folder))
    if not any(is_within(root, path) for root in roots):
        raise PersonaRefused(REVEAL_OUTSIDE)
    if not is_within(str(BUILTIN_ROLES_DIR), path) and in_ide_walls(path, relay_dir):
        raise PersonaRefused(REVEAL_OUTSIDE)
    if not os.path.exists(path):
        raise PersonaRefused(REVEAL_GONE)
    return os.path.realpath(path)
