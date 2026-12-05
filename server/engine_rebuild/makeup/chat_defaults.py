"""
Make these my defaults -- this chat's own settings become the profile's (persona d1)
====================================================================================
The panel's This chat scope keeps a chat's own picks in its ``model-choice.json``
(server/chat_model_choice.py). "Make these my defaults" copies the ones that differ from
the profile (resolve.py ``own_settings``: model settings, effort, the make-up layers it
changed, its persona and role) to the profile, and clears them from the chat so the chat
follows its profile again -- all or nothing: every step's before is held, and a step
that fails puts every earlier one back ("Nothing was changed").

The reply names what it replaced, read at write time (the profile may have changed on
another device since the panel read it), and carries an Undo token. Undo puts the profile
and the chat back only while both are as the copy left them; after a second change it is
refused with words, never applied over that change. Tokens live in memory, a bounded few.

The AI never calls this (the route refuses ``actor=ai``): the defaults are the person's.
"""

from __future__ import annotations

import copy
import itertools
import logging
import threading
from collections import OrderedDict
from typing import Any

from server import chat_model_choice as cmc
from server.engine_rebuild.makeup import resolve
from server.engine_rebuild.makeup.model import parse_partial

_log = logging.getLogger(__name__)

NOTHING_OWN = "This chat has nothing of its own to save as the defaults."
NO_SEAT = "There is no model with that id."
FAILED = ("These could not be saved as the defaults just now. Nothing was changed. "
          "Try again.")
UNDO_GONE = ("That could not be undone: the defaults or this chat changed since, so they "
             "stay as they are now.")
_UNDO_MAX = 32
_LABELS = {"temperature": "temperature", "top_p": "top-p", "effort": "effort",
           "extended_thinking_enabled": "extended thinking", "thinking_level": "thinking level",
           "makeup": "make-up", "persona": "persona", "role": "role"}

_undo: "OrderedDict[str, dict]" = OrderedDict()
_lock = threading.Lock()
_ids = itertools.count(1)


class DefaultsRefused(Exception):
    """A refused copy or Undo: ``status`` and the sentence (``str(exc)``)."""

    def __init__(self, status: int, words: str):
        super().__init__(words)
        self.status = status


def _snapshot(manager, relay_dir: str, chats_dir: str, chat: str, agent_id: str) -> dict:
    from server.engine_rebuild.persona import places
    record = manager.get_agent(agent_id) or {}
    return {"parameters": copy.deepcopy(record.get("parameters") or {}),
            "role": resolve._profile_role(record),
            "persona": places.bound_persona(relay_dir, agent_id),
            "choice": cmc._raw_text(cmc.choice_file_path(chats_dir, chat))}


def _restore(manager, relay_dir: str, chats_dir: str, chat: str, agent_id: str, held: dict) -> None:
    """Put the profile and the chat back as *held* (every step tried; a failure logged)."""
    from server.engine_rebuild.persona import places
    steps = (lambda: manager.update_agent(agent_id, {"parameters": held["parameters"]}),
             lambda: manager.update_agent_role(agent_id, held["role"]),
             lambda: places.bind(relay_dir, agent_id, held["persona"]),
             lambda: _write_text(cmc.choice_file_path(chats_dir, chat), held["choice"]))
    for step in steps:
        try:
            step()
        except Exception:
            _log.warning("defaults: a step could not be put back", exc_info=True)


def _write_text(path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".pd1.tmp")
    tmp.write_text(text, encoding="utf-8", newline="")
    tmp.replace(path)


def _profile_value(name: str, record: dict, relay_dir: str, agent_id: str) -> Any:
    params = record.get("parameters") or {}
    if name == "effort":
        return params.get("reasoning_effort")
    if name == "role":
        return resolve._profile_role(record)
    if name == "persona":
        from server.engine_rebuild.persona import places
        return places.bound_persona(relay_dir, agent_id)
    if name == "makeup":
        return None
    return params.get(name)


def _apply(manager, relay_dir: str, chats_dir: str, chat: str, agent_id: str, own: dict,
           record: dict) -> None:
    """The copy, step by step; raises on the first step that fails."""
    from server.engine_rebuild.persona import places
    ok, msg = cmc.write_choice(chats_dir, chat, agent_id, effort="", makeup=None, params=None,
                               persona=None, role=None)
    if not ok:
        raise RuntimeError(msg)
    params = dict(record.get("parameters") or {})
    params.update({k: v for k, v in own.items() if k in cmc.PARAMS})
    if "effort" in own:
        params["reasoning_effort"] = own["effort"]
    if "makeup" in own:
        profile = resolve._layers(record, {})[2]
        params["makeup"] = dict(profile, **parse_partial(own["makeup"]))
    if "persona" in own:
        places.bind(relay_dir, agent_id, own["persona"])
    done, msg = manager.update_agent(agent_id, {"parameters": params})
    if not done:
        raise RuntimeError(msg)
    if "role" in own:
        done, msg = manager.update_agent_role(agent_id, own["role"])
        if not done:
            raise RuntimeError(msg)


def make_defaults(manager, relay_dir: str, chats_dir: str, chat: str, agent_id: str) -> dict:
    """Copy this chat's own settings to the profile (all or nothing). Returns the reply:
    ``words``, ``detail`` (what it replaced, said), ``replaced`` and ``undo``."""
    record = manager.get_agent(agent_id) if isinstance(agent_id, str) and agent_id else None
    if not record:
        raise DefaultsRefused(404, NO_SEAT)
    read = cmc.read_choices(chats_dir, chat)
    if not read.get("exists"):
        raise DefaultsRefused(404, "Chat not found")
    if read.get("torn"):
        raise DefaultsRefused(409, resolve.CHOICE_TORN)
    entry = read["choices"].get(agent_id) or {}
    own = resolve.own_settings(record, relay_dir, entry, agent_id)
    if not own:
        raise DefaultsRefused(400, NOTHING_OWN)
    replaced = [{"what": name, "was": _profile_value(name, record, relay_dir, agent_id),
                 "now": own[name]} for name in sorted(own) if name != "makeup"]
    held = _snapshot(manager, relay_dir, chats_dir, chat, agent_id)
    try:
        _apply(manager, relay_dir, chats_dir, chat, agent_id, own, record)
    except Exception:
        _log.warning("defaults: the copy failed part way; everything put back", exc_info=True)
        _restore(manager, relay_dir, chats_dir, chat, agent_id, held)
        raise DefaultsRefused(500, FAILED)
    after = _snapshot(manager, relay_dir, chats_dir, chat, agent_id)
    token = f"defaults-{next(_ids)}"
    with _lock:
        _undo[token] = {"chat": chat, "agent_id": agent_id, "before": held, "after": after}
        while len(_undo) > _UNDO_MAX:
            _undo.popitem(last=False)
    name = record.get("name") or "this model"
    said = [f"{_LABELS[r['what']]} {_said(r['was'])}" for r in replaced if r["was"] not in (None, "")]
    if "makeup" in own:
        said.append("the make-up layers it changed")
    detail = ("It replaced " + ", ".join(said) + ".") if said else ""
    return {"ok": True, "words": f"Saved as {name}'s defaults.", "detail": detail,
            "replaced": replaced, "undo": token}


def _said(value: Any) -> str:
    if value is True:
        return "on"
    if value is False:
        return "off"
    return str(value)


def undo_defaults(manager, relay_dir: str, chats_dir: str, token: Any) -> dict:
    """Put back what *token*'s copy changed, only while nothing changed since."""
    with _lock:
        rec = _undo.pop(token, None) if isinstance(token, str) else None
    if rec is None:
        raise DefaultsRefused(409, UNDO_GONE)
    now = _snapshot(manager, relay_dir, chats_dir, rec["chat"], rec["agent_id"])
    if now != rec["after"]:
        raise DefaultsRefused(409, UNDO_GONE)
    _restore(manager, relay_dir, chats_dir, rec["chat"], rec["agent_id"], rec["before"])
    return {"ok": True, "words": "The defaults and this chat are back as they were."}
