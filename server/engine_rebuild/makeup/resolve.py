"""
The make-up a request runs with -- the one read order (aimakeup part b1, needs 2, 3, 6)
=======================================================================================
Layer by layer, the first that set it wins:

  1. the chat's own make-up, for this chat and this seat only ("For this chat");
  2. the seat's own pick, only while its override is on ("Override for this seat");
  3. the profile's make-up in Settings (``agent.parameters.makeup``, or the old
     ``system_prompt_override`` knob read as "add");
  4. the default (``DEFAULT_MAKEUP``).

The chat's and the seat's picks live in the chat's own ``model-choice.json`` beside
its model and effort, under the seat's agent id (server/chat_model_choice.py); each
keeps only the layers it changed (model.parse_partial).

A picked personal prompt (``prompt.prompt_id``) is then read from the prompts
library: its text and file name fill the prompt layer. A pick whose entry is gone,
or a library that cannot be read just now, reads as no prompt of theirs -- ours,
with their preset pick kept -- never a crash and never another prompt; an Off they
picked on purpose stays Off. ``effective_makeup`` says so once, for the panel.

``resolve_makeup`` is what the request parser calls; it never raises.

persona c2a -- this chat's persona and role (``chat_picks``), in the same order: the
chat's own pick, then the seat override's (while on), then the profile's (the persona
it is bound to, its ``current_role_id``). A pick whose persona or role is gone falls to
the next layer with the words the panel shows; a torn ``model-choice.json`` reads as no
pick, logged once. The request parser hands the role to the prompt and the persona to
the soul, dreams and diary readers through ``makeup_owner`` (persona/places.py
``ChatOwner``). ``switch_pick`` is the AI's switch (makeup_write ``use_persona``,
role_write ``use_role``): THIS chat's pick only, never the seat's or the profile's, with
the turn's Undo.
"""

from __future__ import annotations

import dataclasses
import logging
from typing import Any

from server.engine_rebuild.makeup.model import (
    DEFAULT_MAKEUP,
    LAYER_KEYS,
    Makeup,
    makeup_to_dict,
    parse_makeup,
    parse_partial,
)

_log = logging.getLogger(__name__)

__all__ = ["resolve_makeup", "effective_makeup", "seat_entry", "chat_picks", "makeup_owner",
           "switch_pick", "PickRefused", "with_chat_params"]


def _params(agent_cfg: Any) -> dict:
    params = agent_cfg.get("parameters") if isinstance(agent_cfg, dict) else None
    return params if isinstance(params, dict) else {}


def seat_entry(chats_dir: Any, chat: Any, agent_id: Any) -> dict:
    """This seat's entry in the chat's choice file ({} when there is none, the chat
    does not exist, or the file is torn). Never raises."""
    if not (isinstance(chats_dir, str) and chats_dir and isinstance(chat, str) and chat
            and isinstance(agent_id, str) and agent_id):
        return {}
    try:
        from server import chat_model_choice as cmc
        entry = cmc.read_choices(chats_dir, chat).get("choices", {}).get(agent_id.strip())
    except Exception:
        _log.warning("make-up: the chat's own make-up could not be read; none used",
                     exc_info=True)
        return {}
    return entry if isinstance(entry, dict) else {}


def _layers(agent_cfg: Any, entry: dict) -> tuple[dict, dict, dict, dict, dict]:
    """(merged dict, where each layer came from, the profile's dict, the chat's
    partial, the seat's {"on", "makeup"})."""
    params = _params(agent_cfg)
    raw = params.get("makeup")
    profile = makeup_to_dict(parse_makeup(raw, legacy_override=params.get("system_prompt_override")))
    if isinstance(raw, dict):
        set_by_profile = {k for k in LAYER_KEYS if isinstance(raw.get(k), dict)}
    elif profile != makeup_to_dict(DEFAULT_MAKEUP):   # the old knob: its prompt layer
        set_by_profile = {"prompt"}
    else:
        set_by_profile = set()
    seat_raw = entry.get("seat") if isinstance(entry.get("seat"), dict) else {}
    seat = {"on": seat_raw.get("on") is True, "makeup": parse_partial(seat_raw.get("makeup"))}
    chat = parse_partial(entry.get("makeup"))
    merged = dict(profile)
    source = {k: ("profile" if k in set_by_profile else "default") for k in LAYER_KEYS}
    for name, layer in (("seat", seat["makeup"] if seat["on"] else {}), ("chat", chat)):
        for key, value in layer.items():
            merged[key] = value
            source[key] = name
    return merged, source, profile, chat, seat


def _with_library_prompt(made: Makeup, relay_dir: Any) -> tuple[Makeup, str]:
    """Fill a picked prompt's text from the library; (make-up, the sentence when the
    pick is gone or "")."""
    prompt = made.prompt
    if not prompt.prompt_id:
        return made, ""
    from server.engine_rebuild.makeup.prompts import PROMPT_GONE, PROMPTS_DAMAGED, PromptStore
    store = PromptStore(relay_dir)
    entry = store.get(prompt.prompt_id)
    if entry is not None:
        filled = dataclasses.replace(prompt, text=entry["text"],
                                     source_name=entry["source_name"])
        return dataclasses.replace(made, prompt=filled), ""
    if store.unreadable or store.corrupt:
        _log.warning("make-up: the prompts library could not be read; ours is used this turn")
        missing = PROMPTS_DAMAGED if store.corrupt else ""   # damaged persists: say it; a lock is one turn
    else:
        missing = PROMPT_GONE
    if prompt.mode == "replace" and prompt.off:
        empty = dataclasses.replace(prompt, text="", source_name="")
    else:
        empty = dataclasses.replace(prompt, mode="ours", text="", source_name="", off=False)
    return dataclasses.replace(made, prompt=empty), missing


def effective_makeup(agent_cfg: Any, relay_dir: Any = "", chats_dir: Any = "", chat: Any = "",
                     agent_id: Any = "") -> dict:
    """The panel's view: the make-up in force, where each layer came from, the
    profile's, the chat's and the seat's own, whether this chat differs from its
    profile (the chip's dot), and the gone-prompt sentence ("" when none)."""
    entry = seat_entry(chats_dir, chat, agent_id)
    merged, source, profile, chat_own, seat = _layers(agent_cfg, entry)
    made, missing = _with_library_prompt(parse_makeup(merged), relay_dir)
    own = own_settings(agent_cfg, relay_dir, entry, agent_id)
    differs = bool(own)
    if seat["on"]:
        differs = differs or any(profile.get(k) != v for k, v in seat["makeup"].items())
    return {"makeup": makeup_to_dict(made), "from": source, "profile": profile,
            "chat": chat_own, "seat": seat, "differs": differs, "prompt_missing": missing,
            # persona d1: what this chat has of its own that differs from the profile
            # (the top line, Make these my defaults, Reset to defaults)
            "own": sorted(own), "own_values": own,
            # persona c2a: this chat's persona and role in force, where each came from,
            # and the words for a pick that is gone or a file that is torn
            "picks": chat_picks(agent_cfg, relay_dir, chats_dir, chat, agent_id)}


def own_settings(agent_cfg: Any, relay_dir: Any, entry: dict, agent_id: Any) -> dict:
    """persona d1: this chat's own settings that differ from the profile's, by name --
    its model settings (``params``), its effort (the profile's ``reasoning_effort``), the
    make-up layers it changed (``makeup``: only the differing ones) and its persona and
    role picks. The model pick is the chip's own and is not one of them."""
    params = _params(agent_cfg)
    own: dict = {}
    for key, value in (entry.get("params") or {}).items():
        if params.get(key) != value:
            own[key] = value
    effort = entry.get("effort")
    if effort and effort != params.get("reasoning_effort"):
        own["effort"] = effort
    profile = _layers(agent_cfg, {})[2]
    layers = {k: v for k, v in parse_partial(entry.get("makeup")).items() if profile.get(k) != v}
    if layers:
        own["makeup"] = layers
    if entry.get("persona"):
        from server.engine_rebuild.persona import places as _places
        if entry["persona"] != _places.bound_persona(relay_dir, str(agent_id or "")):
            own["persona"] = entry["persona"]
    if entry.get("role") and entry["role"] != _profile_role(agent_cfg):
        own["role"] = entry["role"]
    return own


def with_chat_params(agent_cfg: Any, chats_dir: Any, data: Any) -> Any:
    """persona d1: the profile *agent_cfg* with this chat's own model settings laid over
    its parameters (temperature, top-p, extended thinking, thinking level -- picked in the
    panel's This chat scope), so every reader of the request's parameters reads the chat's
    value first. A new dict: the profile record is never changed. No chat, no entry, a
    torn file or anything unreadable gives the profile back as it is. Never raises."""
    if not isinstance(agent_cfg, dict) or not isinstance(data, dict):
        return agent_cfg
    owner = agent_cfg.get("id") if isinstance(agent_cfg.get("id"), str) else ""
    owner = owner or data.get("agent_id") or ""
    own = seat_entry(chats_dir, data.get("chat"), owner).get("params")
    if not isinstance(own, dict) or not own:
        return agent_cfg
    return dict(agent_cfg, parameters=dict(_params(agent_cfg), **own))


def resolve_makeup(agent_cfg: Any, relay_dir: Any = "", chats_dir: Any = "", chat: Any = "",
                   agent_id: Any = "") -> Makeup:
    """The make-up this request runs with (the order above). Never raises: anything
    unreadable falls back to the profile's own reading, then to the default."""
    try:
        merged = _layers(agent_cfg, seat_entry(chats_dir, chat, agent_id))[0]
        return _with_library_prompt(parse_makeup(merged), relay_dir)[0]
    except Exception:
        _log.warning("make-up: the read order failed; the profile's make-up is used",
                     exc_info=True)
        params = _params(agent_cfg)
        return parse_makeup(params.get("makeup"),
                            legacy_override=params.get("system_prompt_override"))


# ---------------------------------------------------------------------------
# persona c2a -- this chat's persona and role
# ---------------------------------------------------------------------------

CHOICE_TORN = "This chat's saved picks could not be read, so it uses the seat's own."
NO_CHAT = ("I can't tell which chat this is, so nothing was switched. The person can pick it "
           "in the Persona panel.")
SAVE_FAILED = ("This chat's pick could not be saved because the disk refused the write. "
               "Nothing was changed.")
_KINDS = ("persona", "role")
_said_torn: set[str] = set()


class PickRefused(Exception):
    """The AI's switch, refused: ``str(exc)`` is the sentence."""


def _project_root(project_root: Any) -> Any:
    """The project the role list is read for: the one given, else the open one."""
    if isinstance(project_root, str) and project_root:
        return project_root
    try:
        from server.routes.shared_state import state
        getter = getattr(state, "get_active_project_root", None)
        root = getter() if callable(getter) else getattr(state, "active_project_root", None)
        return root if isinstance(root, str) and root else None
    except Exception:
        return None


def persona_name(relay_dir: Any, pid: Any) -> str | None:
    """The display name of persona *pid*, or None when there is no such persona."""
    from server.engine_rebuild.persona import store as _pstore
    from server.engine_rebuild.persona.places import PersonaRefused
    try:
        if not _pstore.persona_folder(relay_dir, pid).is_dir():
            return None
        return _pstore.get_persona(relay_dir, pid)["name"]
    except (PersonaRefused, OSError, KeyError, TypeError):
        return None


def role_name(relay_dir: Any, rid: Any, project_root: Any = None) -> str | None:
    """The display name of role *rid* (``default`` is no role), or None when it is gone."""
    from server.agent_manager import LOCKED_ROLES
    from server.engine_rebuild.persona import role_catalogue
    if rid == role_catalogue.NO_ROLE:
        return "no role"
    if rid in LOCKED_ROLES:
        return "raw mode"
    found = role_catalogue.find(relay_dir, rid, _project_root(project_root))
    return found["name"] if found is not None else None


def _name(kind: str, relay_dir: Any, pick: Any, project_root: Any) -> str | None:
    return (persona_name(relay_dir, pick) if kind == "persona"
            else role_name(relay_dir, pick, project_root))


def _read_entry(chats_dir: Any, chat: Any, agent_id: Any) -> tuple[dict, bool]:
    """(this seat's entry, whether the file is torn). Never raises."""
    if not (isinstance(chats_dir, str) and chats_dir and isinstance(chat, str) and chat
            and isinstance(agent_id, str) and agent_id):
        return {}, False
    try:
        from server import chat_model_choice as cmc
        read = cmc.read_choices(chats_dir, chat)
        entry = read.get("choices", {}).get(agent_id.strip())
        if read.get("torn"):
            path = str(cmc.choice_file_path(chats_dir, chat))
            if path not in _said_torn:
                _said_torn.add(path)
                _log.warning("persona: this chat's model-choice file could not be read; "
                             "it uses the seat's own picks (%s)", path)
        return (entry if isinstance(entry, dict) else {}), bool(read.get("torn"))
    except Exception:
        _log.warning("persona: this chat's picks could not be read; none used", exc_info=True)
        return {}, False


def _gone_words(kind: str, layer: str, pick: str, now: str | None) -> str:
    where = "this chat" if layer == "chat" else "this seat"
    uses = now if now else f"no {kind}"
    return f"The {kind} picked for {where} ('{pick}') is gone, so it uses {uses}."


def chat_picks(agent_cfg: Any, relay_dir: Any, chats_dir: Any = "", chat: Any = "",
               agent_id: Any = "", project_root: Any = None) -> dict:
    """This chat's persona and role in force for the seat *agent_id*: chat, then seat
    (while its override is on), then profile. ``{"persona": id or None, "role": id,
    "from": {kind: "chat"|"seat"|"profile"}, "chat": {...}, "seat": {...}, "gone":
    {kind: words or ""}, "torn": words or ""}``. Never raises."""
    try:
        entry, torn = _read_entry(chats_dir, chat, agent_id)
        seat = entry.get("seat") if isinstance(entry.get("seat"), dict) else {}
        from server.engine_rebuild.persona import places as _places
        profile = {"persona": _places.bound_persona(relay_dir, str(agent_id or "")),
                   "role": _profile_role(agent_cfg)}
        out = {"from": {}, "gone": {}, "torn": CHOICE_TORN if torn else "",
               "chat": {k: entry.get(k) for k in _KINDS},
               "seat": {k: seat.get(k) for k in _KINDS}}
        for kind in _KINDS:
            out["gone"][kind] = ""
            gone = None
            layers = (("chat", entry.get(kind)),
                      ("seat", seat.get(kind) if seat.get("on") is True else None))
            for layer, pick in layers:
                if not pick:
                    continue
                if _name(kind, relay_dir, pick, project_root) is not None:
                    out[kind], out["from"][kind] = pick, layer
                    break
                gone = gone or (layer, pick)
            else:
                out[kind], out["from"][kind] = profile[kind], "profile"
            if gone is not None:
                now = _name(kind, relay_dir, out[kind], project_root) if out[kind] else None
                out["gone"][kind] = _gone_words(kind, gone[0], gone[1], now)
        return out
    except Exception:
        _log.warning("persona: this chat's picks could not be resolved; the profile's used",
                     exc_info=True)
        return {"persona": None, "role": "", "from": {"persona": "profile", "role": "profile"},
                "chat": {}, "seat": {}, "gone": {"persona": "", "role": ""}, "torn": ""}


def _profile_role(agent_cfg: Any) -> str:
    """The profile's own role, as the request parser reads it."""
    if not isinstance(agent_cfg, dict):
        return "default"
    rid = agent_cfg.get("current_role_id") or agent_cfg.get("role_id") or "default"
    return rid if isinstance(rid, str) else "default"


def makeup_owner(record_id: Any, owner: Any, picks: dict) -> str:
    """The prompt's ``makeup_agent_id``: the profile id as before, carrying this chat's
    persona when the chat or the seat picked one (persona/places.py ``ChatOwner``)."""
    plain = record_id if isinstance(record_id, str) else ""
    pid = picks.get("persona") if isinstance(picks, dict) else None
    if (isinstance(picks, dict) and picks.get("from", {}).get("persona") in ("chat", "seat")
            and pid and isinstance(owner, str) and owner):
        from server.engine_rebuild.persona.places import ChatOwner
        return ChatOwner(plain or owner, pid)
    return plain


# -- the AI's switch ---------------------------------------------------------

def _tool_owner(ctx: Any) -> str:
    owner = getattr(ctx, "makeup_agent_id", "")
    owner = owner if isinstance(owner, str) and owner else getattr(ctx, "agent_id", "")
    return str(owner or "")


def usual_button(ctx: Any) -> str:
    """The person's button for every chat, as the Persona panel labels it."""
    name = "the model"
    try:
        from server.routes.shared_state import state
        record = state.get_agent_manager(state.relay_dir).get_agent(_tool_owner(ctx))
        if isinstance(record, dict) and isinstance(record.get("name"), str) and record["name"].strip():
            name = record["name"].strip()
    except Exception:
        pass
    return f"Make it {name}'s usual"


def never_default_words(ctx: Any, label: str) -> str:
    return (f"I can only switch this chat. To use {label} in every chat, the person presses "
            f"\"{usual_button(ctx)}\" in the Persona panel.")


def _chat_of(ctx: Any) -> tuple[str, str]:
    """(the chats folder, this turn's chat file) from the turn's session id (the chat's
    uuid, which follows a rename). Raises ``PickRefused`` when there is none."""
    from server.engine_rebuild import chat_ref
    from server.routes.shared_state import state
    chats_dir = getattr(state, "chats_dir", "")
    sid = getattr(ctx, "session_id", "")
    chat = (chat_ref.current_name(chats_dir, sid)
            if isinstance(chats_dir, str) and chats_dir and isinstance(sid, str) and sid else None)
    if not chat:
        raise PickRefused(NO_CHAT)
    return chats_dir, chat


def switch_pick(ctx: Any, kind: str, pick: str, label: str,
                name: str = "") -> tuple[dict | None, str]:
    """Set THIS chat's *kind* (persona or role) pick for the turn's seat to *pick* (the
    caller checked it exists). Returns (the result card's event, or None when the chat
    already used it, and the model's summary). Records the turn's Undo of the
    model-choice file. Never writes the seat's or the profile's pick."""
    if kind not in _KINDS:
        raise PickRefused("Only a persona or a role can be switched.")
    from server import chat_model_choice as cmc
    from server.engine_rebuild.edit_log_store_record import record_store_edit
    chats_dir, chat = _chat_of(ctx)
    owner = _tool_owner(ctx)
    if not owner:
        raise PickRefused(NO_CHAT)
    if cmc.read_choices(chats_dir, chat).get("choices", {}).get(owner, {}).get(kind) == pick:
        return None, f"This chat already uses {label}; nothing changed."
    seen: dict = {}
    try:
        ok, result = cmc.write_choice(chats_dir, chat, owner, **{kind: pick}, seen=seen)
    except OSError:
        raise PickRefused(SAVE_FAILED) from None
    if not ok:
        raise PickRefused(NO_CHAT if result.get("code") == 404 else str(result.get("error")))
    record_store_edit(ctx, seen["path"], seen["before"], post_content=seen["after"])
    event = {"action": f"use_{kind}", "change": f"use_{kind}", "kind": kind, "id": pick,
             "name": name or label}
    return event, (f"Switched this chat to {label}. It takes effect from the next message; "
                   "the person can undo it, and other chats keep their own.")
