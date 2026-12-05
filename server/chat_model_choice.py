"""Per-chat model and reasoning-effort persistence (modeldefaults part b + b2).

Stores each chat's per-seat model and optional effort choices inside the chat's
own `.pinpals/<chat storage id>/model-choice.json`, so existing chat rename
migration (`server/routes/chat_helpers.py:migrate_chat_storage_on_rename`)
carries the file automatically with zero changes to `server/routes/chat.py`.

Records the chat file's `chat_uuid` alongside `choices` so a chat deleted and
re-made under the same filename starts fresh on Default, and choices for a
nonexistent chat are never served. An old entry carrying only `model` reads
effort as absent (Default); any non-string `effort` is dropped.

aimakeup b1: each seat's entry may also carry the chat's own make-up (`makeup`,
only the layers it changed) and the seat override (`seat`: `{"on", "makeup"}`);
server/engine_rebuild/makeup/resolve.py reads them in the order chat > seat
(while on) > profile > default.

persona c2a: an entry may also carry this chat's own `persona` and `role` picks (ids), and
the seat override its own (`seat.persona`, `seat.role`); resolve.py ``chat_picks`` reads
them in the same order. An id that is not the roles' pattern is dropped at read, never
used as a path. A torn file reads as no picks (``read_choices`` says ``torn``).

persona d1: an entry may also carry this chat's own model settings (``params``: temperature,
top-p, extended thinking, thinking level -- ``PARAMS``), picked in the panel's This chat
scope; the request parser lays them over the profile's (makeup/resolve.py
``with_chat_params``). A value of the wrong kind or out of range is dropped at read and
refused at write. ``chats_picking`` / ``repoint_picks`` find and follow a picked persona.
"""
from __future__ import annotations

import json
import math
import os
import re
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

from server.core.chat_io import load_chat_messages
from server.core.file_replace import replace_waiting_for_readers
from server.engine_rebuild.makeup.model import parse_partial
from server.engine_rebuild.makeup.store import valid_id
from server.routes.chat_helpers import (
    chat_storage_ids_for_filename,
    normalize_chat_filename,
)

_LOCK = threading.Lock()
CHOICE_FILENAME = "model-choice.json"
UNSET = object()


def safe_chat_filename(raw_name: Any) -> str:
    """Validate and normalize a chat filename, returning '' on traversal/empty."""
    if not isinstance(raw_name, str):
        return ""
    raw = raw_name.strip()
    if not raw or "/" in raw or "\\" in raw or ".." in raw:
        return ""
    return normalize_chat_filename(raw)


def clean_effort(raw_effort: Any) -> str:
    """Return normalized lowercase effort word for a string, else '' (dropped)."""
    if not isinstance(raw_effort, str) or isinstance(raw_effort, bool):
        return ""
    return raw_effort.strip().lower()


def choice_file_path(chats_dir: str, chat_name: str) -> Path:
    """Return `.pinpals/<storage_id>/model-choice.json` for *chat_name*."""
    chat_file = normalize_chat_filename(chat_name) or "default.json"
    storage_id = chat_storage_ids_for_filename(chat_file)[0]
    workspace_root = os.path.dirname(os.path.abspath(chats_dir))
    return Path(workspace_root) / ".pinpals" / storage_id / CHOICE_FILENAME


def _chat_identity(chats_dir: str, chat_file: str) -> tuple[bool, str | None]:
    chat_path = os.path.join(chats_dir, chat_file)
    if not os.path.isfile(chat_path):
        return False, None
    chat_uuid, _ = load_chat_messages(chat_path)
    return True, (str(chat_uuid) if chat_uuid else None)


PICKS = ("persona", "role")   # persona c2a: this chat's persona and role, by id


def _picks_of(raw: Any) -> dict[str, str]:
    """The persona and role picks *raw* keeps: each an id of the roles' pattern."""
    if not isinstance(raw, dict):
        return {}
    return {key: raw[key] for key in PICKS if valid_id(raw.get(key))}


# persona d1: this chat's own model settings, under the names the profile's parameters use
PARAMS = ("temperature", "top_p", "extended_thinking_enabled", "thinking_level")
_RANGES = {"temperature": (0.0, 2.0), "top_p": (0.0, 1.0)}
_LEVEL = re.compile(r"^[a-z][a-z0-9_-]{0,23}$")
PARAM_BAD = ("That setting could not be saved: temperature takes a number from 0 to 2, top-p "
             "a number from 0 to 1, extended thinking on or off, and the thinking level one "
             "of its words. Nothing was changed.")


def param_ok(key: Any, value: Any) -> bool:
    """Whether *value* is one this chat may keep for *key* (one of ``PARAMS``)."""
    if key in _RANGES:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return False
        low, high = _RANGES[key]
        return math.isfinite(float(value)) and low <= float(value) <= high
    if key == "extended_thinking_enabled":
        return isinstance(value, bool)
    if key == "thinking_level":
        return isinstance(value, str) and _LEVEL.fullmatch(value) is not None
    return False


def params_of(raw: Any) -> dict[str, Any]:
    """The model settings *raw* keeps (``PARAMS``, each of its kind and range)."""
    if not isinstance(raw, dict):
        return {}
    return {key: raw[key] for key in PARAMS if key in raw and param_ok(key, raw[key])}


def _clean_seat(raw: Any) -> dict[str, Any] | None:
    """The seat override as stored: ``{"on": bool, "makeup": <layers>}`` plus its
    persona and role picks (persona c2a); None when it is off and keeps no pick
    (nothing to remember)."""
    if not isinstance(raw, dict):
        return None
    seat = {"on": raw.get("on") is True, "makeup": parse_partial(raw.get("makeup")),
            **_picks_of(raw)}
    return seat if seat["on"] or seat["makeup"] or _picks_of(seat) else None


def _build_entry(model: str, effort: str, at_val: float, makeup: Any = None,
                 seat: Any = None, picks: Any = None, params: Any = None) -> dict[str, Any] | None:
    """One seat's entry. aimakeup b1: the chat's own make-up (only the layers it
    changed) and the seat override ride beside the model and effort; persona c2a:
    so do this chat's persona and role picks; persona d1: its own model settings.
    An entry with none of them is no entry."""
    makeup = parse_partial(makeup)
    seat = _clean_seat(seat)
    picks = _picks_of(picks)
    params = params_of(params)
    if not model and not effort and not makeup and seat is None and not picks and not params:
        return None
    entry: dict[str, Any] = {"at": at_val}
    if model:
        entry["model"] = model
    if effort:
        entry["effort"] = effort
    if makeup:
        entry["makeup"] = makeup
    if seat is not None:
        entry["seat"] = seat
    if params:
        entry["params"] = params
    entry.update(picks)
    return entry


def _normalize_choices(raw_choices: Any) -> dict[str, dict[str, Any]]:
    if not isinstance(raw_choices, dict):
        return {}
    clean: dict[str, dict[str, Any]] = {}
    for agent_id, entry in raw_choices.items():
        aid = str(agent_id or "").strip()
        if not aid:
            continue
        if isinstance(entry, dict):
            raw_model = entry.get("model")
            model = raw_model.strip() if isinstance(raw_model, str) else ""
            effort = clean_effort(entry.get("effort"))
            at_raw = entry.get("at")
            at_val = float(at_raw) if isinstance(at_raw, (int, float)) else 0.0
            makeup, seat, picks = entry.get("makeup"), entry.get("seat"), entry
            params = entry.get("params")
        elif isinstance(entry, str):
            model = entry.strip()
            effort = ""
            at_val = 0.0
            makeup = seat = picks = params = None
        else:
            continue
        built = _build_entry(model, effort, at_val, makeup, seat, picks, params)
        if built is not None:
            clean[aid] = built
    return clean


def _read_disk(path: Path, disk_uuid: str | None) -> tuple[dict[str, dict[str, Any]], bool]:
    """(the choices, whether the file is torn -- there but not a JSON object)."""
    if not path.is_file():
        return {}, False
    try:
        text = path.read_text(encoding="utf-8-sig")
        if not text.strip():
            return {}, False   # the empty file a first pick's Undo leaves: no picks, not torn
        raw = json.loads(text)
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return {}, True
    if not isinstance(raw, dict):
        return {}, True
    stored_uuid = raw.get("chat_uuid")
    if isinstance(stored_uuid, str) and stored_uuid:
        if disk_uuid != stored_uuid:
            return {}, False
    return _normalize_choices(raw.get("choices")), False


def _read_disk_choices(path: Path, disk_uuid: str | None) -> dict[str, dict[str, Any]]:
    return _read_disk(path, disk_uuid)[0]


def _raw_text(path: Path) -> str:
    """The file's text as it is ("" when there is none): the Undo record's before."""
    try:
        return path.read_bytes().decode("utf-8", errors="replace")
    except OSError:
        return ""


def _atomic_write(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(payload, indent=2, sort_keys=True).encode("utf-8") + b"\n"
    fd, tmp_path = tempfile.mkstemp(dir=str(path.parent), prefix=".mc_", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(raw)
        replace_waiting_for_readers(tmp_path, str(path))
    except Exception:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


def read_choices(chats_dir: str, chat_name: str) -> dict[str, Any]:
    """Read saved per-seat model/effort choices for *chat_name*."""
    chat_file = safe_chat_filename(chat_name)
    if not chat_file:
        return {"chat": "", "exists": False, "choices": {}}
    with _LOCK:
        exists, disk_uuid = _chat_identity(chats_dir, chat_file)
        if not exists:
            return {"chat": chat_file, "exists": False, "choices": {}}
        path = choice_file_path(chats_dir, chat_file)
        choices, torn = _read_disk(path, disk_uuid)
        result = {"chat": chat_file, "exists": True, "choices": choices}
        if torn:
            result["torn"] = True   # persona c2a: the panel says so; the next save rewrites it
        return result


def write_choice(
    chats_dir: str,
    chat_name: str,
    agent_id: str,
    model: Any = UNSET,
    effort: Any = UNSET,
    makeup: Any = UNSET,
    seat_on: Any = UNSET,
    seat_makeup: Any = UNSET,
    persona: Any = UNSET,
    role: Any = UNSET,
    seat_persona: Any = UNSET,
    seat_role: Any = UNSET,
    params: Any = UNSET,
    seen: dict | None = None,
) -> tuple[bool, dict[str, Any]]:
    """Set or clear a single seat's model, effort, chat make-up and seat override for
    *chat_name*; whatever is not given keeps its saved value. ``makeup`` / ``seat_makeup``
    of None (or one that keeps no layer) clears it; ``seat_on`` False keeps the seat's
    picks for when it is turned back on. persona c2a: ``persona`` / ``role`` (this chat's
    picks) and ``seat_persona`` / ``seat_role`` (the seat override's) take an id, or None
    to clear; the caller checks the id names a real persona or role. persona d1: ``params``
    patches this chat's model settings (a key set to None clears it, ``params`` None clears
    them all; the caller checks each value with ``param_ok``). *seen*, when given,
    gets ``path``, ``before`` and ``after`` -- the file's text read and written under the
    same lock (the AI's switch records its Undo from them). A write the disk refuses
    raises ``OSError`` with the file as it was."""
    chat_file = safe_chat_filename(chat_name)
    aid = str(agent_id or "").strip()
    if not chat_file or not aid:
        return False, {"error": "chat and agent_id are required", "code": 400}
    with _LOCK:
        exists, disk_uuid = _chat_identity(chats_dir, chat_file)
        if not exists:
            return False, {"error": "Chat not found", "code": 404}
        path = choice_file_path(chats_dir, chat_file)
        choices = _read_disk_choices(path, disk_uuid)
        cur = choices.get(aid) or {}
        next_model = cur.get("model", "") if model is UNSET else (model.strip() if isinstance(model, str) else "")
        next_effort = cur.get("effort", "") if effort is UNSET else clean_effort(effort)
        next_makeup = cur.get("makeup") if makeup is UNSET else makeup
        seat = dict(cur.get("seat") or {"on": False, "makeup": {}})
        if seat_on is not UNSET:
            seat["on"] = seat_on is True
        if seat_makeup is not UNSET:
            seat["makeup"] = seat_makeup
        picks = _picks_of(cur)
        for key, value, held in (("persona", persona, picks), ("role", role, picks),
                                 ("persona", seat_persona, seat), ("role", seat_role, seat)):
            if value is not UNSET:
                held.pop(key, None)
                if value is not None:
                    held[key] = value
        next_params = {} if params is None else dict(cur.get("params") or {})
        for key, value in (params.items() if isinstance(params, dict) else ()):
            next_params.pop(key, None)
            if value is not None:
                next_params[key] = value
        built = _build_entry(next_model, next_effort, round(time.time(), 3), next_makeup, seat,
                             picks, next_params)
        if built is not None:
            choices[aid] = built
        else:
            choices.pop(aid, None)
        before = _raw_text(path) if seen is not None else ""
        payload = {"chat_uuid": disk_uuid, "choices": choices}
        _atomic_write(path, payload)
        if seen is not None:
            seen.update(path=str(path), before=before, after=_raw_text(path))
        return True, {"status": "ok", "chat": chat_file, "choices": choices}


def write_choices_bulk(
    chats_dir: str,
    chat_name: str,
    incoming: dict[str, Any],
    *,
    if_missing: bool = False,
) -> tuple[bool, dict[str, Any]]:
    """Write multiple seat choices for *chat_name* in one atomic update."""
    chat_file = safe_chat_filename(chat_name)
    if not chat_file:
        return False, {"error": "chat is required", "code": 400}
    with _LOCK:
        exists, disk_uuid = _chat_identity(chats_dir, chat_file)
        if not exists:
            if if_missing:
                return True, {
                    "status": "skipped",
                    "reason": "chat_not_found",
                    "chat": chat_file,
                    "choices": {},
                }
            return False, {"error": "Chat not found", "code": 404}
        path = choice_file_path(chats_dir, chat_file)
        choices = _read_disk_choices(path, disk_uuid)
        now = round(time.time(), 3)
        changed = False
        for raw_aid, raw_val in (incoming or {}).items():
            aid = str(raw_aid or "").strip()
            if not aid:
                continue
            if if_missing and aid in choices:
                continue
            if isinstance(raw_val, dict):
                raw_m = raw_val.get("model")
                model = raw_m.strip() if isinstance(raw_m, str) else ""
                effort = clean_effort(raw_val.get("effort"))
            elif isinstance(raw_val, str):
                model = raw_val.strip()
                effort = ""
            else:
                model = ""
                effort = ""
            # The page's model save never carries the make-up: the chat's own, the
            # seat's override, this chat's persona and role picks and its own model
            # settings stay as saved (aimakeup b1, persona c2a, persona d1).
            cur = choices.get(aid) or {}
            built = _build_entry(model, effort, now, cur.get("makeup"), cur.get("seat"), cur,
                                 cur.get("params"))
            if built is not None:
                choices[aid] = built
                changed = True
            elif not if_missing and aid in choices:
                choices.pop(aid, None)
                changed = True
        if changed or not path.is_file():
            _atomic_write(path, {"chat_uuid": disk_uuid, "choices": choices})
        return True, {"status": "ok", "chat": chat_file, "choices": choices}


# ---------------------------------------------------------------------------
# persona d1 -- the chats that picked a persona (a Delete names them; a Rename follows)
# ---------------------------------------------------------------------------

MAX_CHATS_READ = 5000   # the first this many chat files, as role_catalogue.chats_using


def _chat_names(chats_dir: Any) -> list[str]:
    if not isinstance(chats_dir, str) or not chats_dir:
        return []
    try:
        return sorted(p.name for p in Path(chats_dir).iterdir()
                      if p.suffix == ".json" and p.is_file())[:MAX_CHATS_READ]
    except OSError:
        return []


def _names_pick(chats_dir: str, name: str, pick: str) -> bool:
    try:
        raw = choice_file_path(chats_dir, name).read_text(encoding="utf-8-sig")
    except OSError:
        return False
    return f'"{pick}"' in raw   # a file naming no such id is skipped unparsed


def chats_picking(chats_dir: Any, kind: str, pick: Any, *, kept: bool = False) -> list[str]:
    """The chats (file names, sorted) where a seat picked *pick* as its *kind* ("persona"
    or "role"): the chat's own pick, or the seat override's while it is on (*kept*: also
    while it is off). Read as ``read_choices`` reads, so a deleted chat, or one made again
    under its name, never counts. Never raises."""
    if kind not in PICKS or not valid_id(pick):
        return []
    found = []
    for name in _chat_names(chats_dir):
        if not _names_pick(chats_dir, name, pick):
            continue
        for entry in read_choices(chats_dir, name)["choices"].values():
            seat = entry.get("seat") if isinstance(entry.get("seat"), dict) else {}
            if entry.get(kind) == pick or (seat.get(kind) == pick and (kept or seat.get("on") is True)):
                found.append(name)
                break
    return found


def repoint_picks(chats_dir: Any, kind: str, old: Any, new: Any) -> int:
    """After a rename: every chat that picked *old* as its *kind* (its own pick or the
    seat override's, on or off) picks *new*. Returns how many chats changed; a chat whose
    file the disk refuses keeps its old pick, logged (it then reads as gone, with words)."""
    if not valid_id(new):
        return 0
    changed = 0
    for name in chats_picking(chats_dir, kind, old, kept=True):
        with _LOCK:
            exists, disk_uuid = _chat_identity(chats_dir, name)
            if not exists:
                continue
            path = choice_file_path(chats_dir, name)
            choices = _read_disk_choices(path, disk_uuid)
            for entry in choices.values():
                for held in (entry, entry.get("seat") if isinstance(entry.get("seat"), dict) else {}):
                    if held.get(kind) == old:
                        held[kind] = new
            try:
                _atomic_write(path, {"chat_uuid": disk_uuid, "choices": choices})
                changed += 1
            except OSError:
                import logging
                logging.getLogger(__name__).warning("persona: %s kept its old %s pick", name, kind)
    return changed
