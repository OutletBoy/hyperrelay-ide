"""
The AI's make-up -- the data model (aimakeup part a, A1)
=========================================================
A profile's make-up is one small object stored on the roster record as
``agent.parameters.makeup``: which layers are on (soul, dreams, personality,
role) and how the system prompt is used (ours, ours plus the person's text,
or the person's text instead of ours).

``parse_makeup`` is the ONE reader. It never raises: every field of every
shape gets exactly one reading, and a field that is missing, of the wrong
type or out of range reads as that field's default while the rest is kept.
An absent or unreadable make-up is ``DEFAULT_MAKEUP`` -- ours, every layer
off except the role -- which gives today's prompt byte for byte.

Pure module: no I/O, no imports outside the standard library.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

_log = logging.getLogger(__name__)

PROMPT_MODES: tuple[str, ...] = ("ours", "add", "replace")
# aimakeup e1-build: the five system-prompt presets, in the order the panel
# lists them. The words and the builder live in prompt_presets.py, which
# derives its table from the same names (a test pins the two equal); this
# module stays standard-library only, so the names are written here.
PROMPT_PRESET_NAMES: tuple[str, ...] = ("classic", "default", "safe", "pro", "minimum")
MAX_PROMPT_CHARS: int = 50_000
# The name of the .md file the person imported the text from; shown in the panel.
MAX_SOURCE_NAME_CHARS: int = 255
MAX_PERSONALITY_ID_CHARS: int = 64
MAX_PROMPT_ID_CHARS: int = 64
# The five layers, in the order the panel lists them. A chat's or a seat's own
# make-up keeps only the layers it changed (``parse_partial``).
LAYER_KEYS: tuple[str, ...] = ("prompt", "soul", "dreams", "personality", "role")


@dataclass(frozen=True)
class PromptLayer:
    """How the system prompt is used: ``ours``, ``add`` (ours plus ``text``)
    or ``replace`` (``text`` instead of ours).

    ``preset`` is the person's pick of our words (one of
    ``PROMPT_PRESET_NAMES``), or ``""`` for no pick: the build's
    ``prompt_presets.DEFAULT_PRESET`` then applies, so a make-up saved before
    the default changes follows the new default instead of being frozen on
    the old one. ``off`` marks "Off with no prompt of mine" as a deliberate
    pick: only with ``replace``, and only then may the text be empty.

    ``prompt_id`` (aimakeup b1) is the person's pick from their prompts library
    (prompts.py). Its text is read from the library at request time
    (resolve.py), so ``text`` is only the inline text of a make-up saved before
    the library; with an id, a replace without inline text stays replace here
    and resolve.py decides once the library has been read."""

    mode: str = "ours"
    text: str = ""
    source_name: str = ""
    preset: str = ""
    off: bool = False
    prompt_id: str = ""


@dataclass(frozen=True)
class Switch:
    """A layer that is only on or off (its words live in its own document)."""

    on: bool = False


@dataclass(frozen=True)
class PersonalityLayer:
    """The personality layer: on or off, and which library entry it uses."""

    on: bool = False
    id: str = ""


@dataclass(frozen=True)
class Makeup:
    """The five layers. The role itself stays ``current_role_id``; ``role.on``
    only switches its prompt block off without forgetting the pick."""

    prompt: PromptLayer = field(default_factory=PromptLayer)
    soul: Switch = field(default_factory=Switch)
    dreams: Switch = field(default_factory=Switch)
    personality: PersonalityLayer = field(default_factory=PersonalityLayer)
    role: Switch = field(default_factory=lambda: Switch(on=True))


DEFAULT_MAKEUP: Makeup = Makeup()


def _switch(raw: Any, default: bool) -> Switch:
    if isinstance(raw, dict) and isinstance(raw.get("on"), bool):
        return Switch(on=raw["on"])
    return Switch(on=default)


def _cut(text: str, limit: int, what: str) -> str:
    if len(text) <= limit:
        return text
    _log.warning("make-up: %s is %d characters, over the %s limit; cut at read",
                 what, len(text), f"{limit:,}")
    return text[:limit]


def _prompt(raw: Any) -> PromptLayer:
    if not isinstance(raw, dict):
        return PromptLayer()
    mode = raw.get("mode")
    if mode not in PROMPT_MODES:
        if mode is not None:
            _log.info("make-up: unknown system prompt mode %r read as 'ours'", mode)
        mode = "ours"
    text = raw.get("text")
    text = _cut(text, MAX_PROMPT_CHARS, "the system prompt text") if isinstance(text, str) else ""
    source = raw.get("source_name")
    source = source[:MAX_SOURCE_NAME_CHARS] if isinstance(source, str) else ""
    # Off is a deliberate pick only beside replace; anything but True is off.
    off = raw.get("off") is True and mode == "replace"
    prompt_id = raw.get("prompt_id")
    prompt_id = (prompt_id if isinstance(prompt_id, str)
                 and len(prompt_id) <= MAX_PROMPT_ID_CHARS else "")
    if mode == "replace" and not text.strip() and not off and not prompt_id:
        # Never an empty prompt by accident: a replace with nothing to replace
        # with is ours, unless the person picked Off on purpose (or picked a
        # prompt from the library, whose text resolve.py reads).
        mode = "ours"
    return PromptLayer(mode=mode, text=text, source_name=source,
                       preset=_preset(raw.get("preset")), off=off, prompt_id=prompt_id)


def _preset(value: Any) -> str:
    """A known preset name as itself; anything else is no pick (``""``).
    Compared exactly: "Default" or " pro" is unknown, never another preset."""
    if isinstance(value, str) and value in PROMPT_PRESET_NAMES:
        return value
    if value is not None and value != "":
        _log.info("make-up: unknown system prompt preset %s read as the default pick",
                  repr(value)[:80])
    return ""


def _personality(raw: Any) -> PersonalityLayer:
    if not isinstance(raw, dict):
        return PersonalityLayer()
    on = raw.get("on")
    pid = raw.get("id")
    pid = pid if isinstance(pid, str) and len(pid) <= MAX_PERSONALITY_ID_CHARS else ""
    return PersonalityLayer(on=on if isinstance(on, bool) else False, id=pid)


def parse_makeup(raw: Any, legacy_override: Any = None) -> Makeup:
    """Read a stored make-up. Never raises.

    ``legacy_override`` is the old ``system_prompt_override`` knob: when there
    is no make-up and it holds text, it reads as ``add`` with that text --
    never ``replace``, the safe reading of a value nobody could set from the UI.
    """
    try:
        if not isinstance(raw, dict):
            if isinstance(legacy_override, str) and legacy_override.strip():
                return Makeup(prompt=_prompt({"mode": "add", "text": legacy_override}))
            return DEFAULT_MAKEUP
        return Makeup(
            prompt=_prompt(raw.get("prompt")),
            soul=_switch(raw.get("soul"), False),
            dreams=_switch(raw.get("dreams"), False),
            personality=_personality(raw.get("personality")),
            role=_switch(raw.get("role"), True),
        )
    except Exception:  # a dict subclass with a hostile .get(): still a reading
        _log.warning("make-up: unreadable value read as the default", exc_info=True)
        return DEFAULT_MAKEUP


def makeup_to_dict(m: Makeup) -> dict:
    """The plain dict the save path writes back (the shape parse_makeup reads)."""
    return {
        "prompt": {"mode": m.prompt.mode, "text": m.prompt.text,
                   "source_name": m.prompt.source_name,
                   "preset": m.prompt.preset, "off": m.prompt.off,
                   "prompt_id": m.prompt.prompt_id},
        "soul": {"on": m.soul.on},
        "dreams": {"on": m.dreams.on},
        "personality": {"on": m.personality.on, "id": m.personality.id},
        "role": {"on": m.role.on},
    }


def parse_partial(raw: Any) -> dict:
    """A chat's or a seat's own make-up: only the layers it changed, each read by
    ``parse_makeup``'s own rules and written back as its plain dict. A key that is
    not a layer, or a layer that is not an object, is dropped. Never raises."""
    if not isinstance(raw, dict):
        return {}
    try:
        kept = {key: raw[key] for key in LAYER_KEYS
                if key in raw and isinstance(raw[key], dict)}
        if not kept:
            return {}
        whole = makeup_to_dict(parse_makeup(kept))
        return {key: whole[key] for key in kept}
    except Exception:  # a dict subclass with a hostile accessor: no make-up of its own
        _log.warning("make-up: unreadable chat make-up read as none", exc_info=True)
        return {}
